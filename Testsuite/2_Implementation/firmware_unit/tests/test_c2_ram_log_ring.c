/*
 * C2 - ram_log_ring.c: RAM ring of fixed-size entries with block-wise flash
 * flushing (S20: a batch as soon as RAM holds one; while the flash is full
 * only at the threshold, replacing the oldest block) and flash-then-RAM export (self-reports and eco log use it).
 * The flash side is an in-test fake with error injection so every branch of
 * the ring logic can be reached. See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/kernel.h>

#include "device.h"
#include "fake_peers.h"
#include "minitest.h"
#include "ram_log_ring.h"

#define ENTRY 3
#define RING 8
#define THRESHOLD 6
#define BATCH 4
#define RETRY_MS 5000

/* ---- fake flash domain ------------------------------------------------- */
static uint8_t flash_entries[4096 * ENTRY];
static uint32_t flash_count;
static uint32_t flash_capacity = 4096;
static int append_err;
static int append_err_once;
static int init_err;
static int peek_err;
static int count_err;
static int appends;
static bool drop_retires = true;
/* Store behaviour when full: false = append fails with -ENOSPC, true =
 * the oldest batch is discarded as flash_ring_store does.
 */
static bool discard_when_full;
static int discards;
static int is_full_err;
static void (*during_append)(void);

static int fs_init(void)
{
	return init_err;
}

static int fs_append(const uint8_t *entries, uint16_t count)
{
	appends++;
	if (during_append) {
		during_append();
	}
	if (append_err_once) {
		int err = append_err_once;

		append_err_once = 0;
		return err;
	}
	if (append_err) {
		return append_err;
	}
	if (flash_count + count > flash_capacity) {
		if (!discard_when_full || count > flash_capacity) {
			return -ENOSPC;
		}
		memmove(flash_entries, &flash_entries[count * ENTRY],
			(flash_count - count) * ENTRY);
		flash_count -= count;
		discards++;
	}
	memcpy(&flash_entries[flash_count * ENTRY], entries, (size_t)count * ENTRY);
	flash_count += count;
	return 0;
}

static int fs_peek(uint8_t *buffer, uint16_t len, uint16_t *written)
{
	uint16_t n;

	if (peek_err) {
		return peek_err;
	}
	n = (uint16_t)MIN((uint32_t)(len / ENTRY), flash_count);
	memcpy(buffer, flash_entries, (size_t)n * ENTRY);
	*written = n * ENTRY;
	return 0;
}

static int fs_drop(uint16_t count, bool *retired)
{
	if (count > flash_count) {
		return -EINVAL;
	}
	memmove(flash_entries, &flash_entries[count * ENTRY],
		(flash_count - count) * ENTRY);
	flash_count -= count;
	*retired = drop_retires;
	return 0;
}

static int syncs;
static int fs_sync(void)
{
	syncs++;
	return 0;
}

static int fs_count(uint32_t *count)
{
	if (count_err) {
		return count_err;
	}
	*count = flash_count;
	return 0;
}

static int fs_is_full(bool *full)
{
	if (is_full_err) {
		return is_full_err;
	}
	*full = flash_count + BATCH > flash_capacity;
	return 0;
}

static const struct ram_log_ring_config cfg = {
	.ring_count = RING,
	.entry_size = ENTRY,
	.flush_threshold = THRESHOLD,
	.flush_batch = BATCH,
	.flush_retry_ms = RETRY_MS,
	.storage_init = fs_init,
	.storage_append = fs_append,
	.storage_peek = fs_peek,
	.storage_drop = fs_drop,
	.storage_sync = fs_sync,
	.storage_get_count = fs_count,
	.storage_is_full = fs_is_full,
	.domain_name = "test",
};

static uint8_t ring_entries[RING * ENTRY];
static uint8_t ring_flush[BATCH * ENTRY];
static K_MUTEX_DEFINE(ring_lock);
static struct ram_log_ring ring;

static void setup(void)
{
	memset(&ring, 0, sizeof(ring));
	ring.cfg = &cfg;
	ring.lock = &ring_lock;
	ring.entries = ring_entries;
	ring.flush_buffer = ring_flush;
	ram_log_ring_init(&ring);
	flash_count = 0;
	flash_capacity = 4096;
	append_err = append_err_once = init_err = peek_err = count_err = 0;
	appends = 0;
	syncs = 0;
	drop_retires = true;
	discard_when_full = false;
	discards = 0;
	is_full_err = 0;
	during_append = NULL;
	shim_work_reset();
	shim_set_uptime_ms(0);
	fake_peers_reset();
	device_set_storage_full(0xFFFFFFFFU, false);
}

static bool push(uint32_t i)
{
	uint8_t e[ENTRY] = { (uint8_t)(i >> 16), (uint8_t)(i >> 8), (uint8_t)i };

	return ram_log_ring_push(&ring, e);
}

static uint32_t value_at(const uint8_t *buf, size_t k)
{
	return ((uint32_t)buf[k * ENTRY] << 16) | ((uint32_t)buf[k * ENTRY + 1] << 8) |
	       buf[k * ENTRY + 2];
}

static uint16_t total(void)
{
	uint16_t count = 0;

	MT_ASSERT_EQ(0, ram_log_ring_get_count(&ring, &count));
	return count;
}

/* S21: a second ring with the optional age rule wired in, kept separate
 * from `ring`/`cfg` above so the other 20+ tests here stay unaffected
 * (get_flush_interval_s left NULL there - no age rule, no poll timer).
 */
static uint16_t test_flush_interval_s;

static uint16_t get_test_interval(void)
{
	return test_flush_interval_s;
}

static const struct ram_log_ring_config cfg_aged = {
	.ring_count = RING,
	.entry_size = ENTRY,
	.flush_threshold = THRESHOLD,
	.flush_batch = BATCH,
	.flush_retry_ms = RETRY_MS,
	.storage_init = fs_init,
	.storage_append = fs_append,
	.storage_peek = fs_peek,
	.storage_drop = fs_drop,
	.storage_sync = fs_sync,
	.storage_get_count = fs_count,
	.storage_is_full = fs_is_full,
	.get_flush_interval_s = get_test_interval,
	.domain_name = "test-aged",
};

static uint8_t ring_aged_entries[RING * ENTRY];
static uint8_t ring_aged_flush_buf[BATCH * ENTRY];
static K_MUTEX_DEFINE(ring_aged_lock);
static struct ram_log_ring ring_aged;

static void setup_ring_aged(uint16_t interval_s)
{
	memset(&ring_aged, 0, sizeof(ring_aged));
	ring_aged.cfg = &cfg_aged;
	ring_aged.lock = &ring_aged_lock;
	ring_aged.entries = ring_aged_entries;
	ring_aged.flush_buffer = ring_aged_flush_buf;
	test_flush_interval_s = interval_s;
	ram_log_ring_init(&ring_aged);
}

static bool push_aged(uint32_t i)
{
	uint8_t e[ENTRY] = { (uint8_t)(i >> 16), (uint8_t)(i >> 8), (uint8_t)i };

	return ram_log_ring_push(&ring_aged, e);
}

/* ---------------------------------------------------------------------- */

MT_TEST(c2_push_then_export_from_ram_in_order)
{
	uint8_t buf[64];
	uint16_t written;

	MT_ASSERT(push(10) && push(11) && push(12));
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(3 * ENTRY, written);
	MT_ASSERT_EQ(10, value_at(buf, 0));
	MT_ASSERT_EQ(12, value_at(buf, 2));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT_EQ(0, total());
}

MT_TEST(c2_export_abort_keeps_entries)
{
	uint8_t buf[64];
	uint16_t written;

	push(1);
	push(2);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	ram_log_ring_export_abort(&ring);
	MT_ASSERT_EQ(2, total());
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(1, value_at(buf, 0));
}

MT_TEST(c2_export_limited_by_buffer_size)
{
	uint8_t buf[8]; /* room for two entries (8 % 3 dropped) */
	uint16_t written;

	push(1);
	push(2);
	push(3);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(2 * ENTRY, written);
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT_EQ(1, total());
}

MT_TEST(c2_overflow_without_flush_overwrites_oldest)
{
	uint8_t buf[64];
	uint16_t written;

	for (uint32_t i = 0; i < 10; i++) {
		MT_ASSERT(push(i));
	}
	MT_ASSERT_EQ(RING, total());
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(RING * ENTRY, written);
	MT_ASSERT_EQ(2, value_at(buf, 0));
	MT_ASSERT_EQ(9, value_at(buf, RING - 1));
}

MT_TEST(c2_push_dropped_while_full_and_export_active)
{
	uint8_t buf[64];
	uint16_t written;

	for (uint32_t i = 0; i < RING; i++) {
		push(i);
	}
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT(!push(100));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT(push(101));
	MT_ASSERT_EQ(1, total());
}

MT_TEST(c2_flush_moves_one_batch_as_soon_as_ram_holds_one)
{
	for (uint32_t i = 0; i < BATCH - 1; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends);
	push(BATCH - 1);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(BATCH, flash_count);
	MT_ASSERT_EQ(0, value_at(flash_entries, 0));
	MT_ASSERT_EQ(BATCH, total());
}

MT_TEST(c2_full_flash_keeps_entries_in_ram_until_threshold)
{
	uint8_t buf[64];
	uint16_t written;

	/* Flash holds one batch: full after the first flush. */
	flash_capacity = BATCH;
	discard_when_full = true;
	for (uint32_t i = 0; i < BATCH; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	for (uint32_t i = BATCH; i < BATCH + THRESHOLD - 1; i++) {
		push(i);
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(1, appends); /* flash full, RAM below the threshold */
	MT_ASSERT_EQ(0, discards);
	push(BATCH + THRESHOLD - 1);
	shim_run_ready_work();
	MT_ASSERT_EQ(2, appends); /* at the threshold: replaces the oldest */
	MT_ASSERT_EQ(1, discards);
	MT_ASSERT_EQ(BATCH, value_at(flash_entries, 0));
	MT_ASSERT_EQ(THRESHOLD - BATCH, total() - BATCH);
	/* Readout order: flash (entries BATCH..), then RAM. */
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(BATCH, value_at(buf, 0));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(2 * BATCH, value_at(buf, 0));
}

MT_TEST(c2_flash_export_lets_ram_batches_follow)
{
	uint8_t buf[64];
	uint16_t written;

	flash_capacity = BATCH;
	for (uint32_t i = 0; i < BATCH + THRESHOLD - 1; i++) {
		push(i);
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(THRESHOLD - 1, total() - BATCH);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(BATCH * ENTRY, written);
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	shim_run_ready_work();
	MT_ASSERT_EQ(2, appends); /* the freed block takes the next RAM batch */
	MT_ASSERT_EQ(BATCH, value_at(flash_entries, 0));
	MT_ASSERT_EQ(THRESHOLD - 1, total());
}

MT_TEST(c2_store_state_error_counts_as_full)
{
	is_full_err = -EIO;
	for (uint32_t i = 0; i < THRESHOLD - 1; i++) {
		push(i);
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(0, appends); /* only at the threshold, as before S20 */
	push(THRESHOLD - 1);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
}

MT_TEST(c2_no_flush_while_link_active_then_follows)
{
	ram_log_ring_set_link_active(&ring, true);
	for (uint32_t i = 0; i < THRESHOLD; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends);
	ram_log_ring_set_link_active(&ring, false);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(BATCH, flash_count);
}

MT_TEST(c2_export_drains_flash_before_ram)
{
	uint8_t buf[64];
	uint16_t written;

	for (uint32_t i = 0; i < THRESHOLD; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(BATCH * ENTRY, written);
	MT_ASSERT_EQ(0, value_at(buf, 0));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT_EQ(0, flash_count);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ((THRESHOLD - BATCH) * ENTRY, written);
	MT_ASSERT_EQ(BATCH, value_at(buf, 0));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT_EQ(0, total());
}

MT_TEST(c2_flush_error_retries_after_retry_delay)
{
	append_err_once = -EIO;
	for (uint32_t i = 0; i < THRESHOLD; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(0, flash_count);
	MT_ASSERT_EQ(THRESHOLD, total());
	shim_advance_ms(RETRY_MS - 1);
	MT_ASSERT_EQ(1, appends);
	shim_advance_ms(1);
	MT_ASSERT_EQ(2, appends);
	MT_ASSERT_EQ(BATCH, flash_count);
}

MT_TEST(c2_storage_full_is_left_to_the_flash_store)
{
	uint8_t buf[64];
	uint16_t written;

	/* -ENOSPC is an ordinary append error: RAM kept, retried later, and
	 * the ring does not touch the storage-full bit (flash_ring_store
	 * owns it, B2).
	 */
	flash_capacity = 0;
	for (uint32_t i = 0; i < THRESHOLD; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(THRESHOLD, total());
	MT_ASSERT(!(device_get_storage_full() & STORAGE_FULL_SELF_REPORT));
	shim_advance_ms(RETRY_MS);
	MT_ASSERT_EQ(2, appends);
	/* A flash export that retires a block does not clear it either. */
	device_set_storage_full(STORAGE_FULL_SELF_REPORT, true);
	flash_capacity = 4096;
	flash_count = 1;
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	MT_ASSERT(device_get_storage_full() & STORAGE_FULL_SELF_REPORT);
}

MT_TEST(c2_count_sums_flash_and_ram_and_saturates)
{
	push(1);
	push(2);
	flash_count = 10;
	MT_ASSERT_EQ(12, total());
	flash_count = 70000;
	MT_ASSERT_EQ(UINT16_MAX, total());
	flash_count = 0;
}

MT_TEST(c2_second_export_begin_is_busy)
{
	uint8_t buf[64];
	uint16_t written;

	push(1);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(-EBUSY, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
}

MT_TEST(c2_commit_without_export_is_rejected)
{
	MT_ASSERT_EQ(-EINVAL, ram_log_ring_export_commit(&ring));
}

MT_TEST(c2_empty_export_leaves_no_active_reservation)
{
	uint8_t buf[64];
	uint16_t written = 99;

	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(0, written);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, 2, &written));
	MT_ASSERT_EQ(0, written);
}

MT_TEST(c2_flush_deferred_while_export_active_then_resumes)
{
	uint8_t buf[3];
	uint16_t written;

	push(0);
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	for (uint32_t i = 1; i < THRESHOLD + 1; i++) {
		push(i);
	}
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends);
	MT_ASSERT_EQ(0, ram_log_ring_export_commit(&ring));
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends);
	MT_ASSERT_EQ(1, value_at(flash_entries, 0));
}

static void fill_ring_during_append(void)
{
	during_append = NULL;
	while (total() < RING) {
		MT_ASSERT(push(900));
	}
	MT_ASSERT(!push(901)); /* full while flush in progress: dropped */
}

MT_TEST(c2_push_dropped_when_full_during_flush)
{
	for (uint32_t i = 0; i < THRESHOLD; i++) {
		push(i);
	}
	during_append = fill_ring_during_append;
	shim_run_ready_work();
	/* The ring filled during the first flush; the next batch follows. */
	MT_ASSERT_EQ(2 * BATCH, flash_count);
	MT_ASSERT(shim_log_contains("dropping newest entry"));
}

MT_TEST(c2_storage_init_error_fails_export)
{
	uint8_t buf[64];
	uint16_t written;

	push(1);
	init_err = -EIO;
	MT_ASSERT_EQ(-EIO, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	init_err = 0;
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
}

MT_TEST(c2_flash_peek_error_aborts_export)
{
	uint8_t buf[64];
	uint16_t written;

	flash_count = 2;
	peek_err = -EIO;
	MT_ASSERT_EQ(-EIO, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	peek_err = 0;
	MT_ASSERT_EQ(0, ram_log_ring_export_begin(&ring, buf, sizeof(buf), &written));
	MT_ASSERT_EQ(2 * ENTRY, written);
}

MT_TEST(c2_sync_delegates_to_storage)
{
	MT_ASSERT_EQ(0, ram_log_ring_sync(&ring));
	MT_ASSERT_EQ(1, syncs);
}

/* S21: below flush_batch, a ring with the age rule wired in still flushes
 * once its oldest entry has sat longer than get_flush_interval_s - and
 * flushes only what's actually there (below flush_batch), not a full
 * padded batch.
 */
MT_TEST(c2_age_rule_flushes_below_batch_once_due)
{
	setup_ring_aged(100);

	shim_set_uptime_ms(0);
	MT_ASSERT(push_aged(1));
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends); /* below BATCH, age not due yet */

	shim_set_uptime_ms(99LL * 1000);
	MT_ASSERT(push_aged(2));
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends); /* oldest entry is 99 s old, not due */

	shim_set_uptime_ms(100LL * 1000);
	MT_ASSERT(push_aged(3));
	shim_run_ready_work();
	MT_ASSERT_EQ(1, appends); /* oldest entry now 100 s old: due */
	MT_ASSERT_EQ(3, flash_count); /* all 3, not a padded BATCH of 4 */
	MT_ASSERT_EQ(1, value_at(flash_entries, 0));
}

/* A ring with no get_flush_interval_s (the shared `cfg` above) never gets
 * an age-triggered flush, however long entries sit in RAM.
 */
MT_TEST(c2_no_age_rule_without_get_flush_interval_s)
{
	MT_ASSERT(push(1));
	shim_run_ready_work();
	shim_advance_ms(1000LL * 60 * 60 * 24);
	shim_run_ready_work();
	MT_ASSERT_EQ(0, appends);
	MT_ASSERT_EQ(1, total());
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c2_push_then_export_from_ram_in_order),
	MT_CASE(c2_export_abort_keeps_entries),
	MT_CASE(c2_export_limited_by_buffer_size),
	MT_CASE(c2_overflow_without_flush_overwrites_oldest),
	MT_CASE(c2_push_dropped_while_full_and_export_active),
	MT_CASE(c2_flush_moves_one_batch_as_soon_as_ram_holds_one),
	MT_CASE(c2_full_flash_keeps_entries_in_ram_until_threshold),
	MT_CASE(c2_flash_export_lets_ram_batches_follow),
	MT_CASE(c2_store_state_error_counts_as_full),
	MT_CASE(c2_no_flush_while_link_active_then_follows),
	MT_CASE(c2_export_drains_flash_before_ram),
	MT_CASE(c2_flush_error_retries_after_retry_delay),
	MT_CASE(c2_storage_full_is_left_to_the_flash_store),
	MT_CASE(c2_count_sums_flash_and_ram_and_saturates),
	MT_CASE(c2_second_export_begin_is_busy),
	MT_CASE(c2_commit_without_export_is_rejected),
	MT_CASE(c2_empty_export_leaves_no_active_reservation),
	MT_CASE(c2_flush_deferred_while_export_active_then_resumes),
	MT_CASE(c2_push_dropped_when_full_during_flush),
	MT_CASE(c2_storage_init_error_fails_export),
	MT_CASE(c2_flash_peek_error_aborts_export),
	MT_CASE(c2_sync_delegates_to_storage),
	MT_CASE(c2_age_rule_flushes_below_batch_once_due),
	MT_CASE(c2_no_age_rule_without_get_flush_interval_s))
