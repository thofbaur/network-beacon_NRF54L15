#include <errno.h>
#include <stddef.h>
#include <string.h>

#include <zephyr/drivers/flash.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "device.h"
#include "flash_ring_store.h"

BUILD_ASSERT(sizeof(struct flash_ring_store_block_header) ==
		     FLASH_RING_STORE_HEADER_SIZE,
	     "Block header size must match FLASH_RING_STORE_HEADER_SIZE");

/* Bytes of the header covered by the CRC (everything before crc). */
#define HEADER_CRC_LEN offsetof(struct flash_ring_store_block_header, crc)

/* Retired marker: names the block it retires, so a marker of an earlier
 * block in the same slot does not count. It ends in a constant that is
 * neither erased nor zero, so a marker torn by a power cut (written only in
 * part) never reads as valid.
 */
#define MARKER_MAGIC_XOR 0x52455449U /* "RETI" */
#define MARKER_END 0x52454421U       /* "RED!" */

struct retired_marker {
	uint32_t magic;
	uint32_t sequence;
	uint32_t sequence_inv;
	uint32_t end;
} __packed;

BUILD_ASSERT(sizeof(struct retired_marker) == FLASH_RING_STORE_MARKER_SIZE,
	     "Retired marker must fill one write unit");

/* CRC-32 (IEEE 802.3, reflected, polynomial 0xEDB88320), half-byte table:
 * 64 bytes of flash, about four times faster than bit by bit.
 */
static const uint32_t crc32_nibble[16] = {
	0x00000000U, 0x1DB71064U, 0x3B6E20C8U, 0x26D930ACU,
	0x76DC4190U, 0x6B6B51F4U, 0x4DB26158U, 0x5005713CU,
	0xEDB88320U, 0xF00F9344U, 0xD6D6A3E8U, 0xCB61B38CU,
	0x9B64C2B0U, 0x86D3D2D4U, 0xA00AE278U, 0xBDBDF21CU,
};

uint32_t flash_ring_store_crc32(uint32_t crc, const uint8_t *data, size_t len)
{
	crc = ~crc;
	for (size_t i = 0; i < len; i++) {
		crc ^= data[i];
		crc = (crc >> 4) ^ crc32_nibble[crc & 0x0FU];
		crc = (crc >> 4) ^ crc32_nibble[crc & 0x0FU];
	}
	return ~crc;
}

static struct flash_ring_store_block_header *
block_header(struct flash_ring_store *store)
{
	return (struct flash_ring_store_block_header *)store->block_cache;
}

static uint8_t *block_entries(struct flash_ring_store *store)
{
	return store->block_cache + FLASH_RING_STORE_HEADER_SIZE;
}

static size_t block_bytes(const struct flash_ring_store *store)
{
	return FLASH_RING_STORE_BLOCK_SIZE(store->cfg->block_entry_capacity,
					   store->cfg->entry_size);
}

static size_t slot_bytes(const struct flash_ring_store *store)
{
	return block_bytes(store) + FLASH_RING_STORE_MARKER_SIZE;
}

static off_t slot_offset(const struct flash_ring_store *store,
			 uint32_t sequence)
{
	return store->cfg->offset +
	       (off_t)((sequence % store->cfg->block_count) * slot_bytes(store));
}

static off_t marker_offset(const struct flash_ring_store *store,
			   uint32_t sequence)
{
	return slot_offset(store, sequence) + (off_t)block_bytes(store);
}

static void set_storage_full(struct flash_ring_store *store, bool full)
{
	if (store->cfg->storage_full_bit != 0U) {
		device_set_storage_full(store->cfg->storage_full_bit, full);
	}
}

static uint32_t block_crc(struct flash_ring_store *store)
{
	uint32_t crc = flash_ring_store_crc32(0, store->block_cache,
					      HEADER_CRC_LEN);

	return flash_ring_store_crc32(
		crc, block_entries(store),
		(size_t)block_header(store)->entry_count *
			store->cfg->entry_size);
}

static bool header_plausible(const struct flash_ring_store *store,
			     const struct flash_ring_store_block_header *header,
			     uint16_t slot)
{
	return header->magic == store->cfg->magic &&
	       header->version == store->cfg->version &&
	       header->entry_count > 0 &&
	       header->entry_count <= store->cfg->block_entry_capacity &&
	       (header->sequence % store->cfg->block_count) == slot;
}

/* Loads and verifies block `sequence` into the block cache: 0, -EINVAL if
 * the slot holds no intact block of that sequence (empty, torn, another
 * block), or the read error (read fault set).
 */
static int load_block(struct flash_ring_store *store, uint32_t sequence)
{
	int err;

	if (store->cache_valid && store->cached_seq == sequence) {
		return 0;
	}
	store->cache_valid = false;

	err = flash_read(store->cfg->flash_device, slot_offset(store, sequence),
			 store->block_cache, block_bytes(store));
	if (err) {
		device_set_storage_fault(store->cfg->storage_fault_read, true);
		return err;
	}
	device_set_storage_fault(store->cfg->storage_fault_read, false);

	if (!header_plausible(store, block_header(store),
			      (uint16_t)(sequence % store->cfg->block_count)) ||
	    block_header(store)->sequence != sequence ||
	    block_header(store)->crc != block_crc(store)) {
		return -EINVAL;
	}

	store->cache_valid = true;
	store->cached_seq = sequence;
	return 0;
}

/* 1 = block `sequence` is retired, 0 = not, < 0 = read error. */
static int block_retired(struct flash_ring_store *store, uint32_t sequence)
{
	struct retired_marker marker;
	int err;

	err = flash_read(store->cfg->flash_device,
			 marker_offset(store, sequence), &marker, sizeof(marker));
	if (err) {
		device_set_storage_fault(store->cfg->storage_fault_read, true);
		return err;
	}
	return marker.magic == (store->cfg->magic ^ MARKER_MAGIC_XOR) &&
	       marker.sequence == sequence &&
	       marker.sequence_inv == ~sequence && marker.end == MARKER_END;
}

static int write_retired_marker(struct flash_ring_store *store,
				uint32_t sequence)
{
	const struct retired_marker marker = {
		.magic = store->cfg->magic ^ MARKER_MAGIC_XOR,
		.sequence = sequence,
		.sequence_inv = ~sequence,
		.end = MARKER_END,
	};

	return flash_write(store->cfg->flash_device,
			   marker_offset(store, sequence), &marker,
			   sizeof(marker));
}

/* Newest sequence whose slot header is plausible and its boot; false if
 * none.
 */
static int find_newest(struct flash_ring_store *store, uint32_t *newest,
		       uint16_t *newest_boot, bool *found)
{
	struct flash_ring_store_block_header header;
	int err;

	*found = false;
	for (uint16_t i = 0; i < store->cfg->block_count; i++) {
		err = flash_read(store->cfg->flash_device,
				 store->cfg->offset + (off_t)(i * slot_bytes(store)),
				 &header, sizeof(header));
		if (err) {
			device_set_storage_fault(store->cfg->storage_fault_read,
						 true);
			return err;
		}
		if (!header_plausible(store, &header, i)) {
			continue;
		}
		if (!*found || header.sequence > *newest) {
			*newest = header.sequence;
			*newest_boot = header.boot_id;
			*found = true;
		}
	}
	return 0;
}

/* Rebuild the ring from the slots. The newest block may be torn (power cut
 * while it was written): then its sequence is written again. Below the
 * newest intact block, every intact block down to the first retired,
 * missing or torn one is unread.
 */
static int recover_ring(struct flash_ring_store *store)
{
	struct flash_ring_store_meta *meta = &store->meta;
	uint32_t newest = 0;
	uint16_t newest_boot = 0;
	bool found;
	bool loss = false;
	int err;

	memset(meta, 0, sizeof(*meta));
	store->cache_valid = false;
	store->boot_id = 0;

	err = find_newest(store, &newest, &newest_boot, &found);
	if (err || !found) {
		return err;
	}
	store->boot_id = newest_boot + 1U;

	meta->next_seq = newest + 1U;
	for (uint32_t k = 0; k < store->cfg->block_count && k <= newest; k++) {
		uint32_t sequence = newest - k;
		int retired;

		err = load_block(store, sequence);
		if (err == -EINVAL) {
			if (k == 0) {
				meta->next_seq = newest; /* torn: write it again */
				continue;
			}
			break;
		}
		if (err) {
			return err;
		}
		retired = block_retired(store, sequence);
		if (retired < 0) {
			return retired;
		}
		if (retired) {
			break;
		}
		meta->pending_blocks++;
		meta->pending_entries += block_header(store)->entry_count;
		meta->oldest_seq = sequence;
		loss = loss ||
		       (block_header(store)->flags & FLASH_RING_STORE_FLAG_LOSS);
	}

	if (meta->pending_blocks == 0) {
		meta->oldest_seq = meta->next_seq;
	} else {
		printk("Recovered %u %s block(s), %u entrie(s) unread\n",
		       meta->pending_blocks, store->cfg->domain_name,
		       (unsigned int)meta->pending_entries);
	}
	store->loss = loss;
	return 0;
}

int flash_ring_store_init(struct flash_ring_store *store)
{
	struct flash_pages_info info;
	int err = 0;

	k_mutex_lock(store->lock, K_FOREVER);
	if (store->initialized) {
		k_mutex_unlock(store->lock);
		return 0;
	}

	if (!device_is_ready(store->cfg->flash_device)) {
		err = -ENODEV;
		goto out;
	}

	err = flash_get_page_info_by_offs(store->cfg->flash_device,
					  store->cfg->offset, &info);
	if (err) {
		goto out;
	}
	if (info.size != FLASH_RING_STORE_PAGE_SIZE) {
		err = -ENOTSUP;
		goto out;
	}

	if (store->cfg->block_count == 0 ||
	    store->block_cache_size < block_bytes(store) ||
	    (size_t)store->cfg->block_count * slot_bytes(store) >
		    store->cfg->partition_size) {
		err = -EINVAL;
		goto out;
	}

	err = recover_ring(store);
	if (!err) {
		store->initialized = true;
		device_set_storage_fault(store->cfg->storage_fault_read, false);
		device_set_storage_fault(store->cfg->storage_fault_meta, false);
		if (store->loss) {
			set_storage_full(store, true);
		}
	}
out:
	device_set_storage_fault(store->cfg->storage_fault_init, err != 0);
	if (err) {
		printk("%s flash initialization failed (err %d)\n",
		       store->cfg->domain_name, err);
	}
	k_mutex_unlock(store->lock);
	return err;
}

/* Store at capacity: the next block goes to the oldest block's slot. The
 * overwrite itself discards it; here only the bookkeeping and the report.
 */
static void discard_oldest_block(struct flash_ring_store *store)
{
	uint32_t discarded_entries;

	if (load_block(store, store->meta.oldest_seq) == 0) {
		discarded_entries = block_header(store)->entry_count -
				    store->meta.oldest_offset;
	} else {
		discarded_entries = MIN(store->meta.pending_entries,
					(uint32_t)store->cfg->block_entry_capacity);
	}
	discarded_entries = MIN(discarded_entries, store->meta.pending_entries);

	store->meta.oldest_seq++;
	store->meta.pending_blocks--;
	store->meta.oldest_offset = 0;
	store->meta.pending_entries -= discarded_entries;
	if (store->meta.pending_blocks == 0) {
		store->meta.oldest_seq = store->meta.next_seq;
	}

	/* The entries are gone from here on: report the loss (B2). */
	printk("Discarded %u %s entries (storage full)\n",
	       (unsigned int)discarded_entries, store->cfg->domain_name);
	store->loss = true;
	store->discarded += discarded_entries;
	set_storage_full(store, true);
}

uint32_t flash_ring_store_take_discarded(struct flash_ring_store *store)
{
	uint32_t discarded;

	k_mutex_lock(store->lock, K_FOREVER);
	discarded = store->discarded;
	store->discarded = 0U;
	k_mutex_unlock(store->lock);
	return discarded;
}

/* One write per append: the block into its slot. */
int flash_ring_store_append(struct flash_ring_store *store,
			    const uint8_t *entries, uint16_t entry_count)
{
	struct flash_ring_store_block_header *header;
	uint32_t sequence;
	int err;

	if (!entries || entry_count == 0 ||
	    entry_count > store->cfg->block_entry_capacity ||
	    (store->cfg->flush_batch != 0 &&
	     entry_count != store->cfg->flush_batch)) {
		return -EINVAL;
	}

	err = flash_ring_store_init(store);
	if (err) {
		return err;
	}

	k_mutex_lock(store->lock, K_FOREVER);
	if (store->meta.pending_blocks >= store->cfg->block_count) {
		discard_oldest_block(store);
	}

	sequence = store->meta.next_seq;
	store->cache_valid = false;
	memset(store->block_cache, 0xFF, block_bytes(store));
	header = block_header(store);
	header->magic = store->cfg->magic;
	header->version = store->cfg->version;
	header->entry_count = entry_count;
	header->sequence = sequence;
	header->flags = store->loss ? FLASH_RING_STORE_FLAG_LOSS : 0U;
	header->boot_id = store->boot_id;
	memcpy(block_entries(store), entries,
	       (size_t)entry_count * store->cfg->entry_size);
	header->crc = block_crc(store);

	err = flash_write(store->cfg->flash_device, slot_offset(store, sequence),
			  store->block_cache, block_bytes(store));
	if (err) {
		goto out;
	}

	store->cache_valid = true;
	store->cached_seq = sequence;
	if (store->meta.pending_blocks == 0) {
		store->meta.oldest_seq = sequence;
		store->meta.oldest_offset = 0;
	}
	store->meta.next_seq++;
	store->meta.pending_blocks++;
	store->meta.pending_entries += entry_count;
out:
	device_set_storage_fault(store->cfg->storage_fault_write, err != 0);
	k_mutex_unlock(store->lock);
	return err;
}

int flash_ring_store_peek(struct flash_ring_store *store, uint8_t *buffer,
			  uint16_t buffer_len, uint16_t *bytes_written)
{
	uint16_t available;
	uint16_t entry_count;
	int err;

	if (!buffer || !bytes_written) {
		return -EINVAL;
	}
	*bytes_written = 0;
	if (buffer_len < store->cfg->entry_size) {
		return 0;
	}

	err = flash_ring_store_init(store);
	if (err) {
		return err;
	}

	k_mutex_lock(store->lock, K_FOREVER);
	if (store->meta.pending_blocks == 0) {
		k_mutex_unlock(store->lock);
		return 0;
	}

	err = load_block(store, store->meta.oldest_seq);
	if (err) {
		device_set_storage_fault(store->cfg->storage_fault_read, true);
		k_mutex_unlock(store->lock);
		return err;
	}

	available = block_header(store)->entry_count - store->meta.oldest_offset;
	entry_count = MIN(available,
			  (uint16_t)(buffer_len / store->cfg->entry_size));
	memcpy(buffer,
	       block_entries(store) +
		       ((size_t)store->meta.oldest_offset * store->cfg->entry_size),
	       (size_t)entry_count * store->cfg->entry_size);
	*bytes_written = entry_count * store->cfg->entry_size;
	k_mutex_unlock(store->lock);
	return 0;
}

/* Progress within the oldest block stays in RAM; a whole block is retired
 * by its marker (one write unit). A reboot before that resends the rest of
 * the block.
 */
int flash_ring_store_drop(struct flash_ring_store *store,
			  uint16_t entry_count, bool *block_retired_out)
{
	uint16_t remaining;
	uint32_t sequence;
	int err;

	if (!block_retired_out) {
		return -EINVAL;
	}
	*block_retired_out = false;
	if (entry_count == 0) {
		return 0;
	}

	err = flash_ring_store_init(store);
	if (err) {
		return err;
	}

	k_mutex_lock(store->lock, K_FOREVER);
	if (store->meta.pending_blocks == 0) {
		err = -ENOENT;
		goto out;
	}

	err = load_block(store, store->meta.oldest_seq);
	if (err) {
		device_set_storage_fault(store->cfg->storage_fault_read, true);
		goto out;
	}

	remaining = block_header(store)->entry_count - store->meta.oldest_offset;
	if (entry_count > remaining) {
		err = -EINVAL;
		goto out;
	}

	store->meta.pending_entries -= entry_count;
	if (entry_count < remaining) {
		store->meta.oldest_offset += entry_count;
		goto out;
	}

	sequence = store->meta.oldest_seq;
	err = write_retired_marker(store, sequence);
	if (err) {
		/* The block is delivered: retire it in RAM anyway. A reboot
		 * before the next marker resends it.
		 */
		printk("Failed to retire %s block %u (err %d)\n",
		       store->cfg->domain_name, (unsigned int)sequence, err);
	}
	device_set_storage_fault(store->cfg->storage_fault_delete, err != 0);
	err = 0;

	store->meta.oldest_seq++;
	store->meta.pending_blocks--;
	store->meta.oldest_offset = 0;
	*block_retired_out = true;
	if (store->meta.pending_blocks == 0) {
		store->meta.oldest_seq = store->meta.next_seq;
		/* Complete export: the loss has been reported. */
		store->loss = false;
		set_storage_full(store, false);
	}
out:
	k_mutex_unlock(store->lock);
	return err;
}

int flash_ring_store_sync(struct flash_ring_store *store)
{
	return flash_ring_store_init(store);
}

int flash_ring_store_is_full(struct flash_ring_store *store, bool *full)
{
	int err;

	if (!full) {
		return -EINVAL;
	}
	*full = false;

	err = flash_ring_store_init(store);
	if (err) {
		return err;
	}

	k_mutex_lock(store->lock, K_FOREVER);
	*full = store->meta.pending_blocks >= store->cfg->block_count;
	k_mutex_unlock(store->lock);
	return 0;
}

int flash_ring_store_get_count(struct flash_ring_store *store,
			       uint32_t *count)
{
	int err;

	if (!count) {
		return -EINVAL;
	}
	*count = 0;

	err = flash_ring_store_init(store);
	if (err) {
		return err;
	}

	k_mutex_lock(store->lock, K_FOREVER);
	*count = store->meta.pending_entries;
	k_mutex_unlock(store->lock);
	return 0;
}
