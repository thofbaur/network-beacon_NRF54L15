#ifndef FLASH_RING_STORE_H
#define FLASH_RING_STORE_H

#include <stdbool.h>
#include <stdint.h>
#include <sys/types.h>

#include <zephyr/device.h>
#include <zephyr/kernel.h>

/*
 * Generic ring of fixed-size entries, flushed in blocks to a dedicated flash
 * partition (S22: a ring of slots directly on the RRAM, no NVS).
 *
 * The partition is an array of equal slots. Slot i holds the block with
 * sequence s where s % block_count == i:
 *
 *   [header | entries | 0xFF padding to 16 B] [retired marker, 16 B]
 *
 * The header carries magic, version, entry count, sequence, flags, the boot
 * the entries were recorded in and a CRC-32 over header and entries, so a block torn by a power cut is
 * recognised and ignored. The retired marker is written once, when an
 * export has delivered the whole block; it names the block's sequence, so a
 * marker left over from an earlier block in the slot does not count.
 *
 * Nothing else is stored: init rebuilds the ring from the slots (newest
 * sequence = write position; the unbroken run of unretired blocks below it
 * = unread data). Progress within the oldest block is kept in RAM only: a
 * reboot during an export resends at most the rest of that block. RRAM
 * needs no erase, so every append is exactly one write of one slot and a
 * discard (store full) is the overwrite itself.
 *
 * One struct flash_ring_store instance per domain (contacts, self-reports,
 * eco sessions). Each domain owns its own partition, magic/version, entry
 * size and status bits, supplied via a const flash_ring_store_config, and a
 * block cache buffer of FLASH_RING_STORE_BLOCK_SIZE() bytes.
 */

#define FLASH_RING_STORE_PAGE_SIZE 4096U
/* RRAM write unit (nRF54L write-block-size). */
#define FLASH_RING_STORE_WRITE_SIZE 16U
#define FLASH_RING_STORE_MARKER_SIZE FLASH_RING_STORE_WRITE_SIZE

/* Header flag: this block, or one written before it since the store was
 * last drained, replaced a block that had not been read out (B2). A store
 * with such a block unread reports the storage-full bit, also after a
 * reboot.
 */
#define FLASH_RING_STORE_FLAG_LOSS 0x0001U

/* On-flash block header, followed by entry_count * entry_size bytes of
 * entry data. crc covers the header up to crc and the entries. boot_id
 * numbers the boots (the newest block's + 1 at init, no write of its own):
 * the entry times are uptimes of that boot. Not exported yet (Q14).
 */
struct flash_ring_store_block_header {
	uint32_t magic;
	uint16_t version;
	uint16_t entry_count;
	uint32_t sequence;
	uint16_t flags;
	uint16_t boot_id;
	uint32_t crc;
} __packed;

#define FLASH_RING_STORE_HEADER_SIZE 20U

#define FLASH_RING_STORE_ROUND_UP(x, n) ((((x) + (n) - 1U) / (n)) * (n))

/* Bytes of one block as written: header and entries, padded to the write
 * unit. Domains declare their block cache with this size, `__aligned(4)`.
 */
#define FLASH_RING_STORE_BLOCK_SIZE(entry_capacity, entry_size)              \
	FLASH_RING_STORE_ROUND_UP(FLASH_RING_STORE_HEADER_SIZE +             \
					  ((size_t)(entry_capacity) * (entry_size)), \
				  FLASH_RING_STORE_WRITE_SIZE)

/* One slot: the block and its retired marker. */
#define FLASH_RING_STORE_SLOT_SIZE(entry_capacity, entry_size)          \
	(FLASH_RING_STORE_BLOCK_SIZE(entry_capacity, entry_size) +      \
	 FLASH_RING_STORE_MARKER_SIZE)

/* Slots in a partition of `total_size` bytes. */
#define FLASH_RING_STORE_SLOT_COUNT(total_size, entry_capacity, entry_size) \
	((total_size) / FLASH_RING_STORE_SLOT_SIZE(entry_capacity, entry_size))

/* Ring state, in RAM only (rebuilt from the slots at init). */
struct flash_ring_store_meta {
	uint16_t pending_blocks;
	uint32_t pending_entries;
	uint32_t oldest_seq;
	uint32_t next_seq;
	uint16_t oldest_offset;
};

struct flash_ring_store_config {
	const struct device *flash_device;
	off_t offset;
	size_t partition_size;
	uint32_t magic;
	uint16_t version;
	uint16_t entry_size;
	uint16_t block_entry_capacity;
	/* Number of slots, FLASH_RING_STORE_SLOT_COUNT() of the partition. */
	uint16_t block_count;
	/* If nonzero, flash_ring_store_append() rejects any entry_count other
	 * than this exact value, matching a domain's "always flush a full,
	 * fixed-size batch" caller contract (self-report, eco log). Must be
	 * <= block_entry_capacity.
	 *
	 * If zero, any entry_count in 1..block_entry_capacity is accepted,
	 * for domains whose caller flushes a variable amount up to capacity
	 * (contacts).
	 */
	uint16_t flush_batch;
	uint32_t storage_fault_init;
	uint32_t storage_fault_read;
	uint32_t storage_fault_write;
	/* No metadata record since S22: the bit is only ever cleared. */
	uint32_t storage_fault_meta;
	/* Writing the retired marker failed. */
	uint32_t storage_fault_delete;
	/* STORAGE_FULL_* bit (device.h), owned by the store: set when a block
	 * that was not read out is overwritten (and at init while such a loss
	 * is still unread, FLASH_RING_STORE_FLAG_LOSS), cleared when an export
	 * drains the store completely. 0 = not reported.
	 */
	uint32_t storage_full_bit;
	/* Used only in printk() text, e.g. "eco log", "self-report". */
	const char *domain_name;
};

struct flash_ring_store {
	const struct flash_ring_store_config *cfg;
	struct k_mutex *lock;
	struct flash_ring_store_meta meta;
	uint8_t *block_cache;
	size_t block_cache_size;
	bool initialized;
	/* A loss is unread: new blocks carry FLASH_RING_STORE_FLAG_LOSS. */
	bool loss;
	/* Entries discarded since the last flash_ring_store_take_discarded()
	 * (S6; RAM only, a reset in between shows in the boot count). */
	uint32_t discarded;
	/* block_cache holds the verified block cached_seq. */
	bool cache_valid;
	uint32_t cached_seq;
	/* This boot's number, written into every new block. */
	uint16_t boot_id;
};

int flash_ring_store_init(struct flash_ring_store *store);
/* Entries discarded (store full) since the last call; resets the count. */
uint32_t flash_ring_store_take_discarded(struct flash_ring_store *store);
int flash_ring_store_append(struct flash_ring_store *store,
			    const uint8_t *entries, uint16_t entry_count);
int flash_ring_store_peek(struct flash_ring_store *store, uint8_t *buffer,
			  uint16_t buffer_len, uint16_t *bytes_written);
int flash_ring_store_drop(struct flash_ring_store *store,
			  uint16_t entry_count, bool *block_retired);
/* Nothing to write since S22 (progress within a block stays in RAM); kept
 * for the callers, returns the init result.
 */
int flash_ring_store_sync(struct flash_ring_store *store);
/* *full = every slot holds an unread block, so the next append overwrites
 * the oldest (S20: RAM keeps new entries until its flush threshold).
 */
int flash_ring_store_is_full(struct flash_ring_store *store, bool *full);
int flash_ring_store_get_count(struct flash_ring_store *store,
			       uint32_t *count);

/* CRC-32 (IEEE, reflected) as used for the block records. */
uint32_t flash_ring_store_crc32(uint32_t crc, const uint8_t *data, size_t len);

#endif /* FLASH_RING_STORE_H */
