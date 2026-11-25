/*
 * F1 - flash_ring_store.c on the real nRF54L15 RRAM (DK A).
 *
 * Mirrors the key C1 cases on hardware so the host fake (fake_flash.c) is
 * validated against the real RRAM, especially that a slot is overwritten
 * without an erase (S22). Uses the beacon's contact_storage (production
 * contact configuration) and eco_log_storage (fixed-batch configuration)
 * partitions; their content is erased at the start of every test.
 */
#include <errno.h>
#include <string.h>

#include <zephyr/drivers/flash.h>
#include <zephyr/kernel.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/ztest.h>

#include "flash_ring_store.h"

/* device.h's fault hook: record instead of advertising. */
static uint32_t faults;

void device_set_storage_fault(uint32_t fault, bool active)
{
	if (active) {
		faults |= fault;
	} else {
		faults &= ~fault;
	}
}

/* device.h's storage-full hook (B2): record as well. */
static uint32_t full;

void device_set_storage_full(uint32_t domain, bool active)
{
	if (active) {
		full |= domain;
	} else {
		full &= ~domain;
	}
}

#define CONTACT_SIZE 5
#define CONTACT_CAPACITY 804
#define CONTACT_BLOCKS \
	FLASH_RING_STORE_SLOT_COUNT(FIXED_PARTITION_SIZE(contact_storage), CONTACT_CAPACITY, \
				    CONTACT_SIZE)

static const struct flash_ring_store_config contact_cfg = {
	.flash_device = FIXED_PARTITION_DEVICE(contact_storage),
	.offset = FIXED_PARTITION_OFFSET(contact_storage),
	.partition_size = FIXED_PARTITION_SIZE(contact_storage),
	.magic = 0x44534143U,
	.version = 6U,
	.entry_size = CONTACT_SIZE,
	.block_entry_capacity = CONTACT_CAPACITY,
	.block_count = CONTACT_BLOCKS,
	.flush_batch = 0,
	.storage_fault_init = BIT(3),
	.storage_fault_read = BIT(4),
	.storage_fault_write = BIT(5),
	.storage_fault_meta = BIT(7),
	.storage_fault_delete = BIT(6),
	.storage_full_bit = BIT(0),
	.domain_name = "contact",
};

static const struct flash_ring_store_config batch_cfg = {
	.flash_device = FIXED_PARTITION_DEVICE(eco_log_storage),
	.offset = FIXED_PARTITION_OFFSET(eco_log_storage),
	.partition_size = FIXED_PARTITION_SIZE(eco_log_storage),
	.magic = 0x44534145U,
	.version = 2U,
	.entry_size = 6,
	.block_entry_capacity = 16,
	.block_count = FLASH_RING_STORE_SLOT_COUNT(FIXED_PARTITION_SIZE(eco_log_storage), 16, 6),
	.flush_batch = 16,
	.storage_fault_init = BIT(13),
	.storage_fault_read = BIT(14),
	.storage_fault_write = BIT(15),
	.storage_fault_meta = BIT(17),
	.storage_fault_delete = BIT(16),
	.domain_name = "eco log",
};

static uint8_t cache[FLASH_RING_STORE_BLOCK_SIZE(CONTACT_CAPACITY, CONTACT_SIZE)] __aligned(4);
static K_MUTEX_DEFINE(lock);
static struct flash_ring_store store;
static uint8_t entries[CONTACT_CAPACITY * CONTACT_SIZE];

/* Simulated reboot: fresh RAM state, flash content kept. */
static struct flash_ring_store *boot(const struct flash_ring_store_config *cfg)
{
	memset(&store, 0, sizeof(store));
	store.cfg = cfg;
	store.lock = &lock;
	store.block_cache = cache;
	store.block_cache_size = FLASH_RING_STORE_BLOCK_SIZE(cfg->block_entry_capacity,
							     cfg->entry_size);
	return &store;
}

static void erase(const struct flash_ring_store_config *cfg)
{
	zassert_ok(flash_erase(cfg->flash_device, cfg->offset, cfg->partition_size));
}

static int append(struct flash_ring_store *s, uint32_t first, uint16_t count)
{
	for (uint16_t i = 0; i < count; i++) {
		for (uint16_t b = 0; b < s->cfg->entry_size; b++) {
			entries[i * s->cfg->entry_size + b] = (uint8_t)((first + i) >> (8 * (b % 3)));
		}
	}
	return flash_ring_store_append(s, entries, count);
}

/* Drain everything; every entry must carry the next index. */
static uint32_t drain_check(struct flash_ring_store *s, uint32_t first)
{
	uint32_t n = 0;
	uint16_t es = s->cfg->entry_size;

	for (;;) {
		uint16_t written = 0;
		bool retired;

		zassert_ok(flash_ring_store_peek(s, entries, sizeof(entries), &written));
		if (written == 0) {
			return n;
		}
		for (uint16_t off = 0; off < written; off += es, n++) {
			uint32_t idx = entries[off] | ((uint32_t)entries[off + 1] << 8) |
				       ((uint32_t)entries[off + 2] << 16);

			zassert_equal(idx, (first + n) & 0xFFFFFFU, "entry %u: index %u", n, idx);
		}
		zassert_ok(flash_ring_store_drop(s, written / es, &retired));
	}
}

static uint32_t count_of(struct flash_ring_store *s)
{
	uint32_t count = 0;

	zassert_ok(flash_ring_store_get_count(s, &count));
	return count;
}

static void before(void *fixture)
{
	ARG_UNUSED(fixture);
	erase(&contact_cfg);
	erase(&batch_cfg);
	faults = 0;
	full = 0;
}

ZTEST(flash_ring_store_target, test_f1_fixed_batch_entries_survive_reboot)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	zassert_ok(append(s, 0, 16));
	zassert_ok(append(s, 16, 16));
	s = boot(&batch_cfg);
	zassert_ok(flash_ring_store_init(s));
	zassert_equal(count_of(s), 32);
}

ZTEST(flash_ring_store_target, test_f1_contacts_survive_reboot)
{
	struct flash_ring_store *s = boot(&contact_cfg);

	zassert_ok(append(s, 0, 10));
	zassert_ok(append(s, 10, 20));
	s = boot(&contact_cfg);
	zassert_ok(flash_ring_store_init(s), "init after reset failed (contacts wiped)");
	zassert_equal(count_of(s), 30, "contacts lost across reset");
}

ZTEST(flash_ring_store_target, test_f1_rram_slots_overwritten_without_erase)
{
	/* Validates the host fake's model of the RRAM: a slot that holds an
	 * older block is written over directly, three times round the ring.
	 */
	struct flash_ring_store *s = boot(&batch_cfg);
	uint32_t blocks = 3 * batch_cfg.block_count + 5;

	for (uint32_t b = 0; b < blocks; b++) {
		zassert_ok(append(s, b * 16, 16));
	}
	s = boot(&batch_cfg);
	zassert_ok(flash_ring_store_init(s));
	zassert_equal(count_of(s), batch_cfg.block_count * 16U);
	zassert_equal(drain_check(s, (blocks - batch_cfg.block_count) * 16),
		      batch_cfg.block_count * 16U);
	s = boot(&batch_cfg);
	zassert_ok(flash_ring_store_init(s));
	zassert_equal(count_of(s), 0, "retired markers not kept across reboot");
}

ZTEST(flash_ring_store_target, test_f1_format_change_clears_and_store_usable)
{
	struct flash_ring_store_config old_cfg = batch_cfg;
	struct flash_ring_store *s;

	old_cfg.version = batch_cfg.version - 1;
	s = boot(&old_cfg);
	zassert_ok(append(s, 0, 16));
	s = boot(&batch_cfg);
	zassert_ok(flash_ring_store_init(s), "init after format change failed");
	zassert_equal(count_of(s), 0);
	zassert_ok(append(s, 0, 16));
}

ZTEST(flash_ring_store_target, test_f1_full_store_discards_oldest_block)
{
	struct flash_ring_store *s = boot(&batch_cfg);

	for (uint32_t b = 0; b < batch_cfg.block_count + 2; b++) {
		zassert_ok(append(s, b * 16, 16));
	}
	zassert_equal(count_of(s), batch_cfg.block_count * 16U);
}

/* F5 (B18): every append of the production contact store is timed and
 * logged ("F5 append <n> <ms> ms", "F5 init <ms> ms"); the computer checks
 * the times (test_f_dk_a.py). The limit is not asserted here, so F1 stays
 * independent of finding 11.
 */
#define F5_DISCARDS 50

static void timed_append(struct flash_ring_store *s, uint32_t n)
{
	int64_t start = k_uptime_get();

	zassert_ok(append(s, n * CONTACT_CAPACITY, CONTACT_CAPACITY), "block %u", n);
	printk("F5 append %u %lld ms\n", n, k_uptime_get() - start);
}

ZTEST(flash_ring_store_target, test_f1_full_production_contact_capacity)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	bool retired;
	int64_t start;

	for (uint32_t b = 0; b < CONTACT_BLOCKS; b++) {
		timed_append(s, b);
	}
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	zassert_equal(full, 0, "storage-full set before anything was discarded");
	for (uint32_t b = CONTACT_BLOCKS; b < CONTACT_BLOCKS + F5_DISCARDS; b++) {
		timed_append(s, b); /* each discards the oldest block */
	}
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	zassert_equal(full, BIT(0), "oldest block discarded, storage-full not set");

	/* Reboot with the store at capacity: init reports it full again. */
	full = 0;
	s = boot(&contact_cfg);
	start = k_uptime_get();
	zassert_ok(flash_ring_store_init(s));
	printk("F5 init %lld ms\n", k_uptime_get() - start);
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	zassert_equal(full, BIT(0), "store at capacity, storage-full not set at init");

	/* An export of the full store retires its first block (delete, then
	 * the metadata write).
	 */
	start = k_uptime_get();
	zassert_ok(flash_ring_store_drop(s, CONTACT_CAPACITY, &retired));
	printk("F5 drop %lld ms\n", k_uptime_get() - start);
	zassert_true(retired);
	zassert_equal(count_of(s), (CONTACT_BLOCKS - 1) * CONTACT_CAPACITY);
	zassert_ok(append(s, 0, 1)); /* full again, nothing discarded */
	zassert_equal(count_of(s), (CONTACT_BLOCKS - 1) * CONTACT_CAPACITY + 1);
	zassert_ok(append(s, 0, 1)); /* a partial block discards as well */
	zassert_equal(count_of(s), (CONTACT_BLOCKS - 2) * CONTACT_CAPACITY + 2);
	/* Oldest now: block F5_DISCARDS + 2, written over without an erase. */
	{
		uint16_t written;

		zassert_ok(flash_ring_store_peek(s, entries, sizeof(entries), &written));
		zassert_equal(written, CONTACT_CAPACITY * CONTACT_SIZE);
		zassert_equal(entries[0] | ((uint32_t)entries[1] << 8) |
				      ((uint32_t)entries[2] << 16),
			      (F5_DISCARDS + 2) * CONTACT_CAPACITY);
	}
}

/* F5 (B18) as in the field: reboots between fills (G11: 53 blocks per boot,
 * no readout), then an export that stops after 100 blocks and a refill.
 * Every append is logged as "F5 cycle <n> <ms> ms".
 */
#define F5_BOOTS 5
#define F5_BLOCKS_PER_BOOT 53
#define F5_EXPORTED 100
#define F5_REFILL 150

static void timed_cycle_append(struct flash_ring_store *s, uint32_t *n)
{
	int64_t start = k_uptime_get();

	zassert_ok(append(s, *n * CONTACT_CAPACITY, CONTACT_CAPACITY), "cycle block %u", *n);
	printk("F5 cycle %u %lld ms\n", *n, k_uptime_get() - start);
	(*n)++;
}

ZTEST(flash_ring_store_target, test_f1_contact_reboots_and_partial_export)
{
	struct flash_ring_store *s = boot(&contact_cfg);
	uint32_t n = 0;
	bool retired;

	for (int b = 0; b < F5_BOOTS; b++) {
		for (int i = 0; i < F5_BLOCKS_PER_BOOT; i++) {
			timed_cycle_append(s, &n);
		}
		s = boot(&contact_cfg);
		zassert_ok(flash_ring_store_init(s));
	}
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	zassert_equal(full, BIT(0), "265 blocks written, storage-full not set");

	for (int i = 0; i < F5_EXPORTED; i++) {
		zassert_ok(flash_ring_store_drop(s, CONTACT_CAPACITY, &retired));
		zassert_true(retired);
	}
	zassert_ok(flash_ring_store_sync(s));
	zassert_equal(count_of(s), (CONTACT_BLOCKS - F5_EXPORTED) * CONTACT_CAPACITY);
	for (int i = 0; i < F5_REFILL; i++) {
		timed_cycle_append(s, &n);
	}
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	s = boot(&contact_cfg);
	zassert_ok(flash_ring_store_init(s));
	zassert_equal(count_of(s), CONTACT_BLOCKS * CONTACT_CAPACITY);
	zassert_equal(drain_check(s, (n - CONTACT_BLOCKS) * CONTACT_CAPACITY),
		      CONTACT_BLOCKS * CONTACT_CAPACITY);
}

ZTEST_SUITE(flash_ring_store_target, NULL, NULL, before, NULL, NULL);
