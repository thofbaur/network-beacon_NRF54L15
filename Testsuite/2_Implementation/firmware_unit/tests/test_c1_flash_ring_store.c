/*
 * C1 - flash_ring_store.c: the generic flash-backed FIFO under contacts,
 * self-reports and eco sessions (S22: a ring of slots directly on the RRAM).
 * Uses the in-RAM RRAM fake, which persists across simulated reboots, counts
 * the writes per 16-byte line and can cut power at any write, leaving that
 * write torn.
 *
 * Three store configurations are exercised:
 *   - CONTACT: the production contact configuration (network_storage.c):
 *     variable-size blocks, flush_batch = 0, 242 slots of 804 contacts.
 *   - BATCH:   the production self-report configuration: fixed 64-entry
 *     blocks, flush_batch = 64.
 *   - SMALL:   a tiny variable-size ring (3 slots of 4 entries) to reach
 *     wrap-around quickly.
 * See 1_Specification/C_firmware_unit.md for the specification of every case.
 */
#include <zephyr/drivers/flash.h>
#include <zephyr/kernel.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/sys/crc.h>

#include "device.h"
#include "eco_log.h"
#include "eco_log_storage.h"
#include "fake_flash.h"
#include "fake_peers.h"
#include "flash_ring_store.h"
#include "minitest.h"
#include "network_storage.h"
#include "self_report.h"
#include "self_report_storage.h"

#define SMALL_OFFSET 0x170000 /* free in the fake (FLPR area on target) */
#define SMALL_ENTRY 5
#define SMALL_CAPACITY 4
#define SMALL_BLOCKS 3
#define SMALL_SLOT FLASH_RING_STORE_SLOT_SIZE(SMALL_CAPACITY, SMALL_ENTRY)
/* Bytes a power cut leaves of the interrupted write: less than a header or
 * a retired marker.
 */
#define TORN_BYTES 8

#define FAULTS(prefix)                                                        \
	.storage_fault_init = STORAGE_FAULT_##prefix##_INIT,                  \
	.storage_fault_read = STORAGE_FAULT_##prefix##_READ,                  \
	.storage_fault_write = STORAGE_FAULT_##prefix##_WRITE,                \
	.storage_fault_meta = STORAGE_FAULT_##prefix##_META,                  \
	.storage_fault_delete = STORAGE_FAULT_##prefix##_DELETE

static const struct flash_ring_store_config contact_cfg = {
	.flash_device = &shim_flash_device,
	.offset = SHIM_PARTITION_OFFSET_contact_storage,
	.partition_size = NETWORK_STORAGE_TOTAL_BYTES,
	.magic = 0x44534143U,
	.version = 6U,
	.entry_size = NETWORK_STORAGE_CONTACT_SIZE,
	.block_entry_capacity = NETWORK_STORAGE_BLOCK_CONTACTS,
	.block_count = NETWORK_STORAGE_BLOCK_COUNT,
	.flush_batch = 0,
	FAULTS(CONTACT),
	.storage_full_bit = STORAGE_FULL_CONTACT,
	.domain_name = "contact",
};

static const struct flash_ring_store_config batch_cfg = {
	.flash_device = &shim_flash_device,
	.offset = SHIM_PARTITION_OFFSET_self_report_storage,
	.partition_size = CONFIG_DSA_SELF_REPORT_FLASH_SIZE_BYTES,
	.magic = 0x44534152U,
	.version = 5U,
	.entry_size = SELF_REPORT_ENTRY_SIZE,
	.block_entry_capacity = SELF_REPORT_STORAGE_BLOCK_ENTRIES,
	.block_count = SELF_REPORT_STORAGE_BLOCK_COUNT,
	.flush_batch = CONFIG_DSA_SELF_REPORT_FLUSH_BATCH,
	FAULTS(SELF_REPORT),
	.domain_name = "self-report",
};

static const struct flash_ring_store_config small_cfg = {
	.flash_device = &shim_flash_device,
	.offset = SMALL_OFFSET,
	.partition_size = SMALL_BLOCKS * SMALL_SLOT,
	.magic = 0x54455354U,
	.version = 1U,
	.entry_size = SMALL_ENTRY,
	.block_entry_capacity = SMALL_CAPACITY,
	.block_count = SMALL_BLOCKS,
	.flush_batch = 0,
	FAULTS(ECO_LOG),
	.storage_full_bit = STORAGE_FULL_ECO_LOG,
	.domain_name = "small",
};

struct test_store {
	struct flash_ring_store store;
	struct k_mutex lock;
	uint8_t cache[FLASH_RING_STORE_BLOCK_SIZE(NETWORK_STORAGE_BLOCK_CONTACTS,
						  NETWORK_STORAGE_CONTACT_SIZE)]
		__aligned(4);
};

static struct test_store ts;

/* Simulated (re)boot: fresh RAM state, flash content kept. */
static struct flash_ring_store *boot(const struct flash_ring_store_config *cfg)
{
	memset(&ts, 0, sizeof(ts));
	ts.store.cfg = cfg;
	ts.store.lock = &ts.lock;
	ts.store.block_cache = ts.cache;
	ts.store.block_cache_size = FLASH_RING_STORE_BLOCK_SIZE(
		cfg->block_entry_capacity, cfg->entry_size);
	return &ts.store;
}

/* The RAM status bits are lost with the reboot as well. */
static struct flash_ring_store *reboot(const struct flash_ring_store_config *cfg)
{
	fake_flash_power_cycle();
	device_set_storage_fault(0xFFFFFFFFU, false);
	device_set_storage_full(0xFFFFFFFFU, false);
	return boot(cfg);
}

static off_t slot_off(const struct flash_ring_store_config *cfg, uint32_t seq)
{
	return cfg->offset +
	       (off_t)((seq % cfg->block_count) *
		       FLASH_RING_STORE_SLOT_SIZE(cfg->block_entry_capacity,
						  cfg->entry_size));
}

static const struct flash_ring_store_block_header *
slot_header(const struct flash_ring_store_config *cfg, uint32_t seq)
{
	return (const struct flash_ring_store_block_header *)fake_flash_mem(
		slot_off(cfg, seq));
}

/* Deterministic entry content for sequence index i. */
static void make_entry(uint8_t *out, uint16_t entry_size, uint32_t i)
{
	for (uint16_t b = 0; b < entry_size; b++) {
		out[b] = (uint8_t)((i >> (8 * (b % 3))) ^ (b * 0x5b));
	}
}

static uint32_t entry_index(const uint8_t *e, uint16_t entry_size)
{
	/* Bytes 0..2 hold i ^ pattern (entry_size >= 3). */
	return ((uint32_t)(e[0] ^ 0x00)) | ((uint32_t)(e[1] ^ 0x5b) << 8) |
	       ((uint32_t)(e[2] ^ (2 * 0x5b & 0xff)) << 16);
}

static bool entry_valid(const uint8_t *e, uint16_t entry_size)
{
	uint8_t expected[16];

	make_entry(expected, entry_size, entry_index(e, entry_size));
	return memcmp(expected, e, entry_size) == 0;
}

static int append_range(struct flash_ring_store *s, uint32_t first, uint16_t count)
{
	static uint8_t buf[NETWORK_STORAGE_BLOCK_DATA_LEN];
	uint16_t es = s->cfg->entry_size;

	for (uint16_t i = 0; i < count; i++) {
		make_entry(&buf[i * es], es, first + i);
	}
	return flash_ring_store_append(s, buf, count);
}

/* Drain everything via peek/drop, storing the sequence indices. */
static int drain(struct flash_ring_store *s, uint32_t *indices, size_t max,
		 size_t *n_out)
{
	static uint8_t buf[NETWORK_STORAGE_BLOCK_DATA_LEN];
	size_t n = 0;
	uint16_t es = s->cfg->entry_size;

	for (;;) {
		uint16_t written = 0;
		bool retired;
		int err = flash_ring_store_peek(s, buf, sizeof(buf) - sizeof(buf) % es,
						&written);
		if (err) {
			return err;
		}
		if (written == 0) {
			break;
		}
		for (uint16_t off = 0; off < written; off += es) {
			if (!entry_valid(&buf[off], es)) {
				return -EBADMSG;
			}
			if (n < max) {
				indices[n] = entry_index(&buf[off], es);
			}
			n++;
		}
		err = flash_ring_store_drop(s, written / es, &retired);
		if (err) {
			return err;
		}
	}
	*n_out = n;
	return 0;
}

static uint32_t count_of(struct flash_ring_store *s)
{
	uint32_t count = 0xdeadbeef;

	MT_ASSERT_EQ(0, flash_ring_store_get_count(s, &count));
	return count;
}

static bool is_full(struct flash_ring_store *s)
{
	bool full = false;

	MT_ASSERT_EQ(0, flash_ring_store_is_full(s, &full));
	return full;
}

static void setup(void)
{
	fake_flash_reset_all();
	fake_peers_reset();
	shim_flash_set_page_size(4096);
	shim_flash_set_page_info_error(0);
	shim_flash_device.ready = true;
	device_set_storage_fault(0xFFFFFFFFU, false);
	device_set_storage_full(0xFFFFFFFFU, false);
}

static bool small_full(void)
{
	return (device_get_storage_full() & STORAGE_FULL_ECO_LOG) != 0;
}

/* ---------------------------------------------------------------------- */

MT_TEST(c1_production_geometry)
{
	/* 804 contacts + 20 B header padded to 4048 B, 16 B marker: 242 slots
	 * of 4064 B in the 0xf1000 partition (239 blocks with NVS).
	 */
	MT_ASSERT_EQ(804, NETWORK_STORAGE_BLOCK_CONTACTS);
	MT_ASSERT_EQ(4048, FLASH_RING_STORE_BLOCK_SIZE(NETWORK_STORAGE_BLOCK_CONTACTS,
						       NETWORK_STORAGE_CONTACT_SIZE));
	MT_ASSERT_EQ(4064, FLASH_RING_STORE_SLOT_SIZE(NETWORK_STORAGE_BLOCK_CONTACTS,
						      NETWORK_STORAGE_CONTACT_SIZE));
	MT_ASSERT_EQ(242, NETWORK_STORAGE_BLOCK_COUNT);
	/* Self-reports (Q13): 64 entries of 4 B + header = 288 B, slot 304 B:
	 * 26 slots in 0x2000 (34 with 3-byte entries).
	 */
	MT_ASSERT_EQ(26, SELF_REPORT_STORAGE_BLOCK_COUNT);
	MT_ASSERT_EQ(56, ECO_LOG_STORAGE_BLOCK_COUNT);
	MT_ASSERT(NETWORK_STORAGE_BLOCK_COUNT *
			  FLASH_RING_STORE_SLOT_SIZE(NETWORK_STORAGE_BLOCK_CONTACTS,
						     NETWORK_STORAGE_CONTACT_SIZE) <=
		  NETWORK_STORAGE_TOTAL_BYTES);
}

MT_TEST(c1_crc_is_crc32_ieee)
{
	static const uint8_t data[] = "123456789";

	MT_ASSERT_EQ(0xCBF43926U, flash_ring_store_crc32(0, data, 9));
	MT_ASSERT_EQ(crc32_ieee(data, 9), flash_ring_store_crc32(0, data, 9));
	MT_ASSERT_EQ(flash_ring_store_crc32(0, data, 9),
		     flash_ring_store_crc32(flash_ring_store_crc32(0, data, 4),
					    &data[4], 5));
}

MT_TEST(c1_init_empty_partition_has_no_entries)
{
	struct flash_ring_store *s = boot(&contact_cfg);

	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT_EQ(0, count_of(s));
	MT_ASSERT(!is_full(s));
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_CONTACT_INIT));
	MT_ASSERT_EQ(0, fake_flash_write_count());
}

MT_TEST(c1_append_then_peek_returns_entries_in_order)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	uint32_t idx[16];
	size_t n;

	MT_ASSERT_EQ(0, append_range(s, 0, 10));
	MT_ASSERT_EQ(10, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 16, &n));
	MT_ASSERT_EQ(10, n);
	for (size_t i = 0; i < n; i++) {
		MT_ASSERT_EQ(i, idx[i]);
	}
	MT_ASSERT_EQ(0, count_of(s));
}

MT_TEST(c1_append_rejects_invalid_entry_counts)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	uint8_t one[5] = { 0 };

	MT_ASSERT_EQ(-EINVAL, flash_ring_store_append(s, NULL, 1));
	MT_ASSERT_EQ(-EINVAL, flash_ring_store_append(s, one, 0));
	MT_ASSERT_EQ(-EINVAL, append_range(s, 0, NETWORK_STORAGE_BLOCK_CONTACTS + 1));
	MT_ASSERT_EQ(0, append_range(s, 0, NETWORK_STORAGE_BLOCK_CONTACTS));
	MT_ASSERT_EQ(NETWORK_STORAGE_BLOCK_CONTACTS, count_of(s));
}

MT_TEST(c1_fixed_batch_store_rejects_other_batch_sizes)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	MT_ASSERT_EQ(-EINVAL, append_range(s, 0, CONFIG_DSA_SELF_REPORT_FLUSH_BATCH - 1));
	MT_ASSERT_EQ(0, append_range(s, 0, CONFIG_DSA_SELF_REPORT_FLUSH_BATCH));
	MT_ASSERT_EQ(CONFIG_DSA_SELF_REPORT_FLUSH_BATCH, count_of(s));
}

MT_TEST(c1_peek_returns_whole_entries_only)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	uint8_t buf[16];
	uint16_t written = 0xffff;

	MT_ASSERT_EQ(0, append_range(s, 0, 3));
	MT_ASSERT_EQ(0, flash_ring_store_peek(s, buf, 4, &written));
	MT_ASSERT_EQ(0, written);
	MT_ASSERT_EQ(0, flash_ring_store_peek(s, buf, 12, &written));
	MT_ASSERT_EQ(10, written);
	MT_ASSERT_EQ(-EINVAL, flash_ring_store_peek(s, NULL, 12, &written));
}

MT_TEST(c1_append_is_one_write_of_one_slot)
{
	struct flash_ring_store *s = boot(&contact_cfg);

	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT_EQ(0, append_range(s, 0, NETWORK_STORAGE_BLOCK_CONTACTS));
	MT_ASSERT_EQ(1, fake_flash_write_count());
	MT_ASSERT_EQ(4048, fake_flash_bytes_written());
	MT_ASSERT_EQ(0, append_range(s, 1000, 5));
	MT_ASSERT_EQ(2, fake_flash_write_count());
	MT_ASSERT_EQ(1U, slot_header(&contact_cfg, 1)->sequence);
	MT_ASSERT_EQ(5, slot_header(&contact_cfg, 1)->entry_count);
}

MT_TEST(c1_partial_drop_advances_within_block_without_writing)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint8_t buf[SMALL_CAPACITY * SMALL_ENTRY];
	uint16_t written;
	bool retired = true;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 2, &retired));
	MT_ASSERT(!retired);
	MT_ASSERT_EQ(1, fake_flash_write_count()); /* the append only */
	MT_ASSERT_EQ(0, flash_ring_store_sync(s));
	MT_ASSERT_EQ(1, fake_flash_write_count()); /* sync writes nothing */
	MT_ASSERT_EQ(2, count_of(s));
	MT_ASSERT_EQ(0, flash_ring_store_peek(s, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(2 * SMALL_ENTRY, written);
	MT_ASSERT_EQ(2, entry_index(buf, SMALL_ENTRY));
}

MT_TEST(c1_drop_more_than_remaining_in_oldest_block_is_rejected)
{
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	MT_ASSERT_EQ(-EINVAL, flash_ring_store_drop(s, 5, &retired));
	MT_ASSERT_EQ(8, count_of(s));
}

MT_TEST(c1_drop_on_empty_store_returns_enoent)
{
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired;

	MT_ASSERT_EQ(-ENOENT, flash_ring_store_drop(s, 1, &retired));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 0, &retired));
	MT_ASSERT_EQ(-EINVAL, flash_ring_store_drop(s, 1, NULL));
}

MT_TEST(c1_full_block_drop_writes_one_retired_marker)
{
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired = false;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 3, &retired));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 1, &retired));
	MT_ASSERT(retired);
	MT_ASSERT_EQ(2, fake_flash_write_count());
	MT_ASSERT_EQ(48 + 16, fake_flash_bytes_written()); /* block + marker */
	/* The marker sits behind the block in the same slot. */
	MT_ASSERT_EQ(1, fake_flash_max_line_writes(SMALL_OFFSET + 48, 16));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, count_of(s));
}

MT_TEST(c1_fifo_order_across_blocks)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[16];
	size_t n;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 3));
	MT_ASSERT_EQ(0, append_range(s, 7, 2));
	MT_ASSERT_EQ(9, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 16, &n));
	MT_ASSERT_EQ(9, n);
	for (size_t i = 0; i < n; i++) {
		MT_ASSERT_EQ(i, idx[i]);
	}
}

MT_TEST(c1_full_store_discards_oldest_block_on_append)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[32];
	size_t n;

	for (uint32_t b = 0; b < 5; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	MT_ASSERT_EQ(5, fake_flash_write_count()); /* a discard writes nothing */
	MT_ASSERT_EQ(SMALL_BLOCKS * 4, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 32, &n));
	MT_ASSERT_EQ(12, n);
	MT_ASSERT_EQ(8, idx[0]); /* blocks 0 and 1 were discarded */
	MT_ASSERT_EQ(19, idx[11]);
}

MT_TEST(c1_discarded_entries_are_counted_until_taken)
{
	/* S6: the readout header reports how many entries were lost. */
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired;

	MT_ASSERT_EQ(0, flash_ring_store_take_discarded(s));
	for (uint32_t b = 0; b < SMALL_BLOCKS; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	MT_ASSERT_EQ(0, flash_ring_store_take_discarded(s));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 1, &retired)); /* 3 left in the oldest */
	MT_ASSERT_EQ(0, append_range(s, 12, 4)); /* discards those 3 */
	MT_ASSERT_EQ(0, append_range(s, 16, 4)); /* discards a whole block */
	MT_ASSERT_EQ(7, flash_ring_store_take_discarded(s));
	MT_ASSERT_EQ(0, flash_ring_store_take_discarded(s));
}

MT_TEST(c1_is_full_when_every_block_holds_data)
{
	/* S20: the RAM keeps new entries while no block is free. */
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired = false;

	MT_ASSERT_EQ(-EINVAL, flash_ring_store_is_full(s, NULL));
	MT_ASSERT(!is_full(s));
	for (uint32_t b = 0; b < SMALL_BLOCKS - 1; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
		MT_ASSERT(!is_full(s));
	}
	MT_ASSERT_EQ(0, append_range(s, 8, 1)); /* a partial block counts too */
	MT_ASSERT(is_full(s));
	s = reboot(&small_cfg);
	MT_ASSERT(is_full(s));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 2, &retired));
	MT_ASSERT(!retired);
	MT_ASSERT(is_full(s)); /* a partly read block is not free */
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 2, &retired));
	MT_ASSERT(retired);
	MT_ASSERT(!is_full(s));
}

MT_TEST(c1_is_full_reports_an_unusable_store)
{
	struct flash_ring_store *s = boot(&small_cfg);
	bool full = true;

	shim_flash_device.ready = false;
	MT_ASSERT(flash_ring_store_is_full(s, &full) != 0);
	MT_ASSERT(!full);
}

MT_TEST(c1_discard_sets_storage_full_until_store_is_drained)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[32];
	size_t n;
	bool retired;

	for (uint32_t b = 0; b < SMALL_BLOCKS; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	MT_ASSERT_MSG(!small_full(), "store at capacity but nothing discarded yet");
	MT_ASSERT_EQ(0, append_range(s, 12, 4));
	MT_ASSERT_MSG(small_full(), "oldest block discarded, storage-full not set");
	MT_ASSERT(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL);
	/* A partial export (one block) keeps the loss visible. */
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 4, &retired));
	MT_ASSERT(retired);
	MT_ASSERT_MSG(small_full(), "cleared after a partial export");
	/* The complete export clears it. */
	MT_ASSERT_EQ(0, drain(s, idx, 32, &n));
	MT_ASSERT_EQ(8, n);
	MT_ASSERT_MSG(!small_full(), "store drained, storage-full still set");
	MT_ASSERT(!(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL));
}

MT_TEST(c1_storage_full_survives_reboot_until_drained)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[32];
	size_t n;
	bool retired;

	for (uint32_t b = 0; b < SMALL_BLOCKS + 1; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	MT_ASSERT(small_full());
	/* Blocks written after the loss carry it as well. */
	MT_ASSERT_EQ(0, append_range(s, 16, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT_MSG(small_full(), "loss not reported after a reboot");
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 4, &retired));
	MT_ASSERT(retired);
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT_MSG(small_full(), "loss forgotten after a partial export and a reboot");
	MT_ASSERT_EQ(0, drain(s, idx, 32, &n));
	MT_ASSERT_EQ(8, n);
	MT_ASSERT(!small_full());
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT(!small_full());
}

MT_TEST(c1_store_at_capacity_without_loss_is_not_reported_full)
{
	struct flash_ring_store *s = boot(&small_cfg);

	for (uint32_t b = 0; b < SMALL_BLOCKS; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT(is_full(s));
	MT_ASSERT_MSG(!small_full(), "nothing was lost, storage-full set");
}

MT_TEST(c1_long_run_wraps_slots_and_stays_fifo)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[8];
	uint32_t next = 0;
	size_t n;

	for (int round = 0; round < 50; round++) {
		MT_ASSERT_EQ(0, append_range(s, next, 4));
		MT_ASSERT_EQ(0, append_range(s, next + 4, 3));
		if (round % 7 == 3) {
			s = reboot(&small_cfg);
		}
		MT_ASSERT_EQ(0, drain(s, idx, 8, &n));
		MT_ASSERT_EQ(7, n);
		for (size_t i = 0; i < n; i++) {
			MT_ASSERT_EQ(next + i, idx[i]);
		}
		next += 7;
	}
	MT_ASSERT_EQ(100U, slot_header(&small_cfg, 99)->sequence + 1U);
}

MT_TEST(c1_fixed_batch_entries_survive_reboot)
{
	struct flash_ring_store *s = boot(&batch_cfg);
	uint32_t idx[256];
	size_t n;

	for (uint32_t b = 0; b < 3; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 64, 64));
	}
	s = reboot(&batch_cfg);
	MT_ASSERT_EQ(192, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 256, &n));
	MT_ASSERT_EQ(192, n);
	for (size_t i = 0; i < n; i++) {
		MT_ASSERT_EQ(i, idx[i]);
	}
}

MT_TEST(c1_full_contact_store_survives_reboot)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	static uint32_t idx[NETWORK_STORAGE_BLOCK_COUNT * NETWORK_STORAGE_BLOCK_CONTACTS];
	uint32_t blocks = NETWORK_STORAGE_BLOCK_COUNT + 3;
	size_t n;

	for (uint32_t b = 0; b < blocks; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * NETWORK_STORAGE_BLOCK_CONTACTS,
					     NETWORK_STORAGE_BLOCK_CONTACTS));
	}
	s = reboot(&contact_cfg);
	MT_ASSERT_EQ(NETWORK_STORAGE_BLOCK_COUNT * NETWORK_STORAGE_BLOCK_CONTACTS,
		     count_of(s));
	MT_ASSERT(device_get_storage_full() & STORAGE_FULL_CONTACT);
	MT_ASSERT_EQ(0, drain(s, idx, sizeof(idx) / sizeof(idx[0]), &n));
	MT_ASSERT_EQ(NETWORK_STORAGE_BLOCK_COUNT * NETWORK_STORAGE_BLOCK_CONTACTS, n);
	for (size_t i = 0; i < n; i++) {
		MT_ASSERT_EQ(3 * NETWORK_STORAGE_BLOCK_CONTACTS + i, idx[i]);
	}
}

MT_TEST(c1_retired_blocks_stay_retired_after_reboot)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[8];
	size_t n;
	bool retired;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 4, &retired));
	MT_ASSERT(retired);
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(4, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 8, &n));
	MT_ASSERT_EQ(4, n);
	MT_ASSERT_EQ(4, idx[0]);
	/* Everything read: a reboot finds nothing, the next block goes on. */
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, count_of(s));
	MT_ASSERT_EQ(0, append_range(s, 8, 2));
	MT_ASSERT_EQ(2U, slot_header(&small_cfg, 2)->sequence);
}

MT_TEST(c1_partial_export_is_resent_after_reboot)
{
	/* S22: progress within a block is RAM only; duplicates <= one block. */
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[8];
	size_t n;
	bool retired;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 3, &retired));
	MT_ASSERT_EQ(0, flash_ring_store_sync(s));
	MT_ASSERT_EQ(5, count_of(s));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(8, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 8, &n));
	MT_ASSERT_EQ(8, n);
	MT_ASSERT_EQ(0, idx[0]);
}

MT_TEST(c1_boot_writes_nothing)
{
	struct flash_ring_store *s = boot(&small_cfg);

	for (uint32_t b = 0; b < SMALL_BLOCKS + 2; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	int writes = fake_flash_write_count();

	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT_EQ(0, flash_ring_store_sync(s));
	MT_ASSERT_EQ(writes, fake_flash_write_count());
}

MT_TEST(c1_blocks_carry_the_boot_they_were_recorded_in)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[16];
	size_t n;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, append_range(s, 8, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, drain(s, idx, 16, &n)); /* retired blocks keep it */
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, append_range(s, 12, 4));
	/* Sequence 3 took block 0's slot (3 slots). */
	MT_ASSERT_EQ(3U, slot_header(&small_cfg, 3)->sequence);
	MT_ASSERT_EQ(0, slot_header(&small_cfg, 1)->boot_id);
	MT_ASSERT_EQ(1, slot_header(&small_cfg, 2)->boot_id);
	/* Boot 2 wrote nothing: its number is taken again. */
	MT_ASSERT_EQ(2, slot_header(&small_cfg, 3)->boot_id);
}

MT_TEST(c1_torn_newest_block_is_ignored_and_rewritten)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[8];
	size_t n;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	fake_flash_cut_power_after(0, TORN_BYTES);
	MT_ASSERT_EQ(-EIO, append_range(s, 4, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(4, count_of(s));
	MT_ASSERT_EQ(0, append_range(s, 100, 2)); /* same slot, same sequence */
	MT_ASSERT_EQ(1U, slot_header(&small_cfg, 1)->sequence);
	MT_ASSERT_EQ(0, drain(s, idx, 8, &n));
	MT_ASSERT_EQ(6, n);
	MT_ASSERT_EQ(3, idx[3]);
	MT_ASSERT_EQ(100, idx[4]);
}

MT_TEST(c1_torn_overwrite_of_the_oldest_block_when_full)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[16];
	size_t n;

	for (uint32_t b = 0; b < SMALL_BLOCKS; b++) {
		MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
	}
	fake_flash_cut_power_after(0, TORN_BYTES);
	MT_ASSERT_EQ(-EIO, append_range(s, 12, 3)); /* other count: CRC breaks */
	s = reboot(&small_cfg);
	/* Block 0 is gone (torn), blocks 1 and 2 are intact. */
	MT_ASSERT_EQ(8, count_of(s));
	MT_ASSERT_EQ(0, drain(s, idx, 16, &n));
	MT_ASSERT_EQ(8, n);
	MT_ASSERT_EQ(4, idx[0]);
	MT_ASSERT_EQ(11, idx[7]);
}

MT_TEST(c1_wear_each_line_once_per_cycle)
{
	struct flash_ring_store *s = boot(&small_cfg);
	uint32_t idx[16];
	size_t n;

	for (int cycle = 0; cycle < 10; cycle++) {
		for (uint32_t b = 0; b < SMALL_BLOCKS; b++) {
			MT_ASSERT_EQ(0, append_range(s, b * 4, 4));
		}
		MT_ASSERT_EQ(0, drain(s, idx, 16, &n));
		MT_ASSERT_EQ(12, n);
	}
	MT_ASSERT_EQ(10, fake_flash_max_line_writes(SMALL_OFFSET, small_cfg.partition_size));
}

MT_TEST(c1_contact_wear_one_write_per_line_per_cycle)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	static uint32_t idx[NETWORK_STORAGE_BLOCK_CONTACTS];
	size_t n;

	for (int cycle = 0; cycle < 2; cycle++) {
		for (uint32_t b = 0; b < NETWORK_STORAGE_BLOCK_COUNT; b++) {
			MT_ASSERT_EQ(0, append_range(s, b, NETWORK_STORAGE_BLOCK_CONTACTS));
		}
		for (uint32_t b = 0; b < NETWORK_STORAGE_BLOCK_COUNT; b++) {
			bool retired;
			uint16_t written;
			static uint8_t buf[NETWORK_STORAGE_BLOCK_DATA_LEN];

			MT_ASSERT_EQ(0, flash_ring_store_peek(s, buf, sizeof(buf), &written));
			MT_ASSERT_EQ(0, flash_ring_store_drop(s, written / 5, &retired));
			MT_ASSERT(retired);
		}
	}
	(void)idx;
	(void)n;
	MT_ASSERT_EQ(2, fake_flash_max_line_writes(contact_cfg.offset,
						   contact_cfg.partition_size));
	MT_ASSERT(!(device_get_storage_full() & STORAGE_FULL_CONTACT));
}

MT_TEST(c1_incompatible_format_is_ignored_and_overwritten)
{
	struct flash_ring_store_config old_cfg = small_cfg;
	struct flash_ring_store *s;
	uint32_t idx[8];
	size_t n;

	old_cfg.version = small_cfg.version + 1U;
	s = boot(&old_cfg);
	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(0, count_of(s));
	MT_ASSERT_EQ(0, append_range(s, 50, 2));
	MT_ASSERT_EQ(0, drain(s, idx, 8, &n));
	MT_ASSERT_EQ(2, n);
	MT_ASSERT_EQ(50, idx[0]);
}

MT_TEST(c1_garbage_in_the_partition_is_ignored)
{
	struct flash_ring_store *s;

	memset(fake_flash_mem(SMALL_OFFSET), 0x00, small_cfg.partition_size);
	s = boot(&small_cfg);
	MT_ASSERT_EQ(0, count_of(s));
	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(4, count_of(s));
}

MT_TEST(c1_init_failure_sets_and_recovery_clears_init_fault)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	shim_flash_set_page_size(2048);
	MT_ASSERT_EQ(-ENOTSUP, flash_ring_store_init(s));
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_INIT);
	MT_ASSERT(device_get_radio_status() & STORAGE_STATUS_STORAGE_ERROR);
	shim_flash_set_page_size(4096);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_INIT));
}

MT_TEST(c1_slots_larger_than_the_partition_fail_init)
{
	struct flash_ring_store_config bad = small_cfg;
	struct flash_ring_store *s;

	bad.partition_size = SMALL_BLOCKS * SMALL_SLOT - 16;
	s = boot(&bad);
	MT_ASSERT_EQ(-EINVAL, flash_ring_store_init(s));
}

MT_TEST(c1_flash_device_not_ready_fails_init)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	shim_flash_device.ready = false;
	MT_ASSERT_EQ(-ENODEV, flash_ring_store_init(s));
	shim_flash_device.ready = true;
}

MT_TEST(c1_write_error_sets_write_fault_and_keeps_count)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	fake_flash_set_write_error(-EIO);
	MT_ASSERT_EQ(-EIO, append_range(s, 0, 64));
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_WRITE);
	MT_ASSERT_EQ(0, count_of(s));
	fake_flash_set_write_error(0);
	MT_ASSERT_EQ(0, append_range(s, 0, 64));
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_WRITE));
}

MT_TEST(c1_read_error_sets_read_fault)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	fake_flash_set_read_error(-EIO);
	MT_ASSERT_EQ(-EIO, flash_ring_store_init(s));
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_READ);
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_INIT);
	fake_flash_set_read_error(0);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_READ));
}

MT_TEST(c1_marker_write_error_sets_delete_fault_and_block_is_resent)
{
	struct flash_ring_store *s = boot(&small_cfg);
	bool retired = false;

	MT_ASSERT_EQ(0, append_range(s, 0, 4));
	MT_ASSERT_EQ(0, append_range(s, 4, 4));
	fake_flash_set_write_error(-EIO);
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 4, &retired));
	MT_ASSERT(retired); /* delivered: retired in RAM */
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_ECO_LOG_DELETE);
	MT_ASSERT_EQ(4, count_of(s));
	fake_flash_set_write_error(0);
	s = reboot(&small_cfg);
	MT_ASSERT_EQ(8, count_of(s)); /* resent after a reboot */
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, 4, &retired));
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_ECO_LOG_DELETE));
}

MT_TEST(c1_network_storage_wrapper_validates_byte_lengths)
{
	uint8_t buf[10] = { 0 };

	MT_ASSERT_EQ(-EINVAL, network_storage_append_block(buf, 0));
	MT_ASSERT_EQ(-EINVAL, network_storage_append_block(buf, 7));
	MT_ASSERT_EQ(0, network_storage_append_block(buf, 10));
	MT_ASSERT_EQ(0, network_storage_drop(4)); /* < one contact: no-op */
	{
		uint32_t count;

		MT_ASSERT_EQ(0, network_storage_get_contact_count(&count));
		MT_ASSERT_EQ(2, count);
	}
	MT_ASSERT_EQ(0, network_storage_drop(7)); /* rounds down to 1 contact */
	{
		uint32_t count;

		MT_ASSERT_EQ(0, network_storage_get_contact_count(&count));
		MT_ASSERT_EQ(1, count);
	}
}

/* ---- power cut at every write -------------------------------------------
 * A fixed script of appends (A), whole-block exports in two drops (E) and
 * single-entry drops (P) runs with power cut at write k (that write torn to
 * TORN_BYTES), for every k. A model tracks the blocks that are unread on
 * flash. After the reboot the drain must return every unread block in
 * order, nothing else - except the block that the interrupted append was
 * replacing (store full): its slot may still hold it intact.
 */
#define MODEL_MAX 64

struct model_block {
	uint32_t first;
	uint16_t count;
};

struct model {
	struct model_block blocks[MODEL_MAX];
	size_t head;
	size_t len;
	struct model_block maybe; /* may survive the cut */
	bool has_maybe;
};

static uint16_t script_count(const struct flash_ring_store_config *cfg, int step)
{
	if (cfg->flush_batch) {
		return cfg->flush_batch;
	}
	return (uint16_t)((step % cfg->block_entry_capacity) + 1);
}

/* Returns false once power was cut. */
static bool run_step(struct flash_ring_store *s, struct model *m, char op,
		     int step, uint32_t *next)
{
	const struct flash_ring_store_config *cfg = s->cfg;
	bool retired;
	uint8_t buf[NETWORK_STORAGE_BLOCK_DATA_LEN];
	uint16_t written;

	if (op == 'A') {
		uint16_t count = script_count(cfg, step);
		bool discard = m->len == cfg->block_count;
		int err = append_range(s, *next, count);

		if (err) {
			MT_ASSERT(fake_flash_power_is_cut());
			if (discard) {
				m->maybe = m->blocks[m->head % MODEL_MAX];
				m->has_maybe = true;
				m->head++;
				m->len--;
			}
			return false;
		}
		if (discard) {
			m->head++;
			m->len--;
		}
		m->blocks[(m->head + m->len) % MODEL_MAX] =
			(struct model_block){ .first = *next, .count = count };
		m->len++;
		*next += count;
		return true;
	}
	if (m->len == 0) {
		return true;
	}
	MT_ASSERT_EQ(0, flash_ring_store_peek(s, buf, sizeof(buf), &written));
	if (op == 'P') {
		if (written / cfg->entry_size > 1) {
			MT_ASSERT_EQ(0, flash_ring_store_drop(s, 1, &retired));
			MT_ASSERT(!retired);
		}
		return true;
	}
	MT_ASSERT_EQ(0, flash_ring_store_drop(s, written / cfg->entry_size, &retired));
	MT_ASSERT(retired);
	if (fake_flash_power_is_cut()) {
		return false; /* the marker is torn: the block stays unread */
	}
	m->head++;
	m->len--;
	return true;
}

static void power_cut_run(const struct flash_ring_store_config *cfg,
			  const char *script, int cut, int *writes_out)
{
	struct flash_ring_store *s;
	struct model m = { 0 };
	static uint32_t idx[4096];
	uint32_t next = 0;
	size_t n;
	size_t k = 0;

	fake_flash_reset_all();
	device_set_storage_full(0xFFFFFFFFU, false);
	s = boot(cfg);
	MT_ASSERT_EQ(0, flash_ring_store_init(s));
	if (cut >= 0) {
		fake_flash_cut_power_after(cut, TORN_BYTES);
	}
	for (int step = 0; script[step]; step++) {
		if (!run_step(s, &m, script[step], step, &next)) {
			break;
		}
	}
	if (writes_out) {
		*writes_out = fake_flash_write_count();
	}

	s = reboot(cfg);
	MT_ASSERT_EQ(0, drain(s, idx, sizeof(idx) / sizeof(idx[0]), &n));
	if (m.has_maybe && n > 0 && idx[0] == m.maybe.first) {
		for (uint16_t i = 0; i < m.maybe.count; i++, k++) {
			MT_ASSERT_EQ(m.maybe.first + i, idx[k]);
		}
	}
	for (size_t b = 0; b < m.len; b++) {
		const struct model_block *blk = &m.blocks[(m.head + b) % MODEL_MAX];

		for (uint16_t i = 0; i < blk->count; i++, k++) {
			MT_ASSERT_MSG(k < n, "cut at write %d: entry %u lost", cut,
				      (unsigned int)(blk->first + i));
			MT_ASSERT_MSG(blk->first + i == idx[k],
				      "cut at write %d: entry %u expected, got %u", cut,
				      (unsigned int)(blk->first + i), (unsigned int)idx[k]);
		}
	}
	MT_ASSERT_MSG(k == n, "cut at write %d: %u extra entries", cut,
		      (unsigned int)(n - k));
}

static void power_cut_at_every_write(const struct flash_ring_store_config *cfg,
				     const char *script)
{
	int writes = 0;

	power_cut_run(cfg, script, -1, &writes);
	MT_ASSERT(writes > 0);
	for (int cut = 0; cut <= writes; cut++) {
		power_cut_run(cfg, script, cut, NULL);
	}
}

MT_TEST(c1_power_cut_at_every_write_small)
{
	power_cut_at_every_write(&small_cfg, "AAEAAAAPEAEAAAAPAEEAAAEAE");
}

MT_TEST(c1_power_cut_at_every_write_fixed_batch)
{
	power_cut_at_every_write(&batch_cfg, "AAPEAAEAPEE");
}

MT_TEST(c1_power_cut_at_every_write_contacts)
{
	power_cut_at_every_write(&contact_cfg, "AAPEAAEAPEE");
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c1_production_geometry),
	MT_CASE(c1_crc_is_crc32_ieee),
	MT_CASE(c1_init_empty_partition_has_no_entries),
	MT_CASE(c1_append_then_peek_returns_entries_in_order),
	MT_CASE(c1_append_rejects_invalid_entry_counts),
	MT_CASE(c1_fixed_batch_store_rejects_other_batch_sizes),
	MT_CASE(c1_peek_returns_whole_entries_only),
	MT_CASE(c1_append_is_one_write_of_one_slot),
	MT_CASE(c1_partial_drop_advances_within_block_without_writing),
	MT_CASE(c1_drop_more_than_remaining_in_oldest_block_is_rejected),
	MT_CASE(c1_drop_on_empty_store_returns_enoent),
	MT_CASE(c1_full_block_drop_writes_one_retired_marker),
	MT_CASE(c1_fifo_order_across_blocks),
	MT_CASE(c1_full_store_discards_oldest_block_on_append),
	MT_CASE(c1_discarded_entries_are_counted_until_taken),
	MT_CASE(c1_is_full_when_every_block_holds_data),
	MT_CASE(c1_is_full_reports_an_unusable_store),
	MT_CASE(c1_discard_sets_storage_full_until_store_is_drained),
	MT_CASE(c1_storage_full_survives_reboot_until_drained),
	MT_CASE(c1_store_at_capacity_without_loss_is_not_reported_full),
	MT_CASE(c1_long_run_wraps_slots_and_stays_fifo),
	MT_CASE(c1_fixed_batch_entries_survive_reboot),
	MT_CASE(c1_full_contact_store_survives_reboot),
	MT_CASE(c1_retired_blocks_stay_retired_after_reboot),
	MT_CASE(c1_partial_export_is_resent_after_reboot),
	MT_CASE(c1_boot_writes_nothing),
	MT_CASE(c1_blocks_carry_the_boot_they_were_recorded_in),
	MT_CASE(c1_torn_newest_block_is_ignored_and_rewritten),
	MT_CASE(c1_torn_overwrite_of_the_oldest_block_when_full),
	MT_CASE(c1_wear_each_line_once_per_cycle),
	MT_CASE(c1_contact_wear_one_write_per_line_per_cycle),
	MT_CASE(c1_incompatible_format_is_ignored_and_overwritten),
	MT_CASE(c1_garbage_in_the_partition_is_ignored),
	MT_CASE(c1_init_failure_sets_and_recovery_clears_init_fault),
	MT_CASE(c1_slots_larger_than_the_partition_fail_init),
	MT_CASE(c1_flash_device_not_ready_fails_init),
	MT_CASE(c1_write_error_sets_write_fault_and_keeps_count),
	MT_CASE(c1_read_error_sets_read_fault),
	MT_CASE(c1_marker_write_error_sets_delete_fault_and_block_is_resent),
	MT_CASE(c1_network_storage_wrapper_validates_byte_lengths),
	MT_CASE(c1_power_cut_at_every_write_small),
	MT_CASE(c1_power_cut_at_every_write_fixed_batch),
	MT_CASE(c1_power_cut_at_every_write_contacts))
