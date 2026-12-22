#include <errno.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "device.h"
#include "ram_log_ring.h"
#include "storage_work_queue.h"

static uint8_t *entry_at(struct ram_log_ring *ring, uint16_t index)
{
	return &ring->entries[(size_t)index * ring->cfg->entry_size];
}

/* Entries in RAM at which a flush is due (S20). Lock held. */
static uint16_t flush_level(const struct ram_log_ring *ring)
{
	const struct ram_log_ring_config *cfg = ring->cfg;

	if (ring->store_full) {
		return MAX(cfg->flush_threshold, cfg->flush_batch);
	}
	return cfg->flush_batch;
}

/* Refresh the cached store state. Not with the ring lock held. */
static void refresh_store_full(struct ram_log_ring *ring)
{
	bool full = false;

	if (ring->cfg->storage_is_full &&
	    ring->cfg->storage_is_full(&full) != 0) {
		full = true;
	}
	k_mutex_lock(ring->lock, K_FOREVER);
	ring->store_full = full;
	k_mutex_unlock(ring->lock);
}

/* S21: ring lock held. See oldest_push_uptime_s's doc comment for the
 * approximation this relies on.
 */
static bool age_due(const struct ram_log_ring *ring)
{
	uint16_t interval_s;

	if (!ring->cfg->get_flush_interval_s || ring->count == 0 ||
	    ring->oldest_push_uptime_s < 0) {
		return false;
	}
	interval_s = ring->cfg->get_flush_interval_s();
	return interval_s != 0U &&
	       (k_uptime_seconds() - ring->oldest_push_uptime_s) >= interval_s;
}

/* Ring lock held. */
static bool flush_due(struct ram_log_ring *ring)
{
	return ring->count >= flush_level(ring) || age_due(ring);
}

/* The entry that will be the new oldest once count_before_push (the ring's
 * count just before this push) is pushed. Ring lock held.
 */
static void note_push(struct ram_log_ring *ring, uint16_t count_before_push)
{
	if (count_before_push == 0) {
		ring->oldest_push_uptime_s = k_uptime_seconds();
	}
}

/* Entries consumed by a flush restart the age clock for whatever is left;
 * an empty ring unsets it. Ring lock held.
 */
static void note_flushed(struct ram_log_ring *ring)
{
	ring->oldest_push_uptime_s = ring->count == 0 ? -1 : k_uptime_seconds();
}

static void schedule_flush_if_needed(struct ram_log_ring *ring)
{
	bool needed;

	k_mutex_lock(ring->lock, K_FOREVER);
	needed = flush_due(ring) &&
		 !ring->flush_active && !ring->export_active &&
		 !ring->link_active;
	k_mutex_unlock(ring->lock);

	if (needed) {
		storage_work_reschedule(&ring->flush_work, K_NO_WAIT);
	}
}

static void flush_handler(struct k_work *work)
{
	struct ram_log_ring *ring = CONTAINER_OF(
		k_work_delayable_from_work(work), struct ram_log_ring, flush_work);
	const struct ram_log_ring_config *cfg = ring->cfg;
	uint16_t index;
	uint16_t entries_to_flush;
	bool schedule_again = false;
	int err;

	refresh_store_full(ring);
	k_mutex_lock(ring->lock, K_FOREVER);
	if (ring->flush_active || ring->export_active || ring->link_active ||
	    !flush_due(ring)) {
		k_mutex_unlock(ring->lock);
		return;
	}

	entries_to_flush = MIN(cfg->flush_batch, ring->count);
	index = ring->read_index;
	for (uint16_t i = 0; i < entries_to_flush; i++) {
		memcpy(&ring->flush_buffer[(size_t)i * cfg->entry_size],
		       entry_at(ring, index), cfg->entry_size);
		index = (index + 1) % cfg->ring_count;
	}
	ring->flush_active = true;
	ring->flush_read_index = ring->read_index;
	k_mutex_unlock(ring->lock);

	err = cfg->storage_append(ring->flush_buffer, entries_to_flush);

	k_mutex_lock(ring->lock, K_FOREVER);
	if (!err && ring->read_index == ring->flush_read_index &&
	    ring->count >= entries_to_flush) {
		ring->read_index = (ring->read_index + entries_to_flush) %
				   cfg->ring_count;
		ring->count -= entries_to_flush;
		note_flushed(ring);
		schedule_again = true; /* the handler re-checks the level */
	} else if (!err) {
		printk("%s RAM changed during reserved flash flush\n",
		       cfg->domain_name);
		err = -EIO;
	} else {
		printk("Failed to flush %s to NVM (err %d)\n", cfg->domain_name, err);
		schedule_again = true;
	}
	ring->flush_active = false;
	k_mutex_unlock(ring->lock);

	if (schedule_again) {
		storage_work_reschedule(
			&ring->flush_work,
			err ? K_MSEC(cfg->flush_retry_ms) : K_NO_WAIT);
	}
}

/* S21: periodic recheck so a flush due only by age (no push to trigger
 * schedule_flush_if_needed()) still runs close to flush_interval_s.
 */
#define RAM_LOG_RING_AGE_POLL_S 300

static void age_poll_handler(struct k_work *work)
{
	struct ram_log_ring *ring = CONTAINER_OF(
		k_work_delayable_from_work(work), struct ram_log_ring, age_poll_work);

	schedule_flush_if_needed(ring);
	storage_work_reschedule(&ring->age_poll_work,
				K_SECONDS(RAM_LOG_RING_AGE_POLL_S));
}

void ram_log_ring_init(struct ram_log_ring *ring)
{
	ring->oldest_push_uptime_s = -1;
	k_work_init_delayable(&ring->flush_work, flush_handler);
	k_work_init_delayable(&ring->age_poll_work, age_poll_handler);
	if (ring->cfg->get_flush_interval_s) {
		storage_work_reschedule(&ring->age_poll_work,
					K_SECONDS(RAM_LOG_RING_AGE_POLL_S));
	}
}

bool ram_log_ring_push(struct ram_log_ring *ring, const uint8_t *entry)
{
	const struct ram_log_ring_config *cfg = ring->cfg;

	k_mutex_lock(ring->lock, K_FOREVER);

	if (ring->count == cfg->ring_count &&
	    (ring->export_active || ring->flush_active)) {
		k_mutex_unlock(ring->lock);
		schedule_flush_if_needed(ring);
		printk("%s RAM full; dropping newest entry while flushing\n",
		       cfg->domain_name);
		return false;
	}

	memcpy(entry_at(ring, ring->write_index), entry, cfg->entry_size);
	ring->write_index = (ring->write_index + 1) % cfg->ring_count;

	note_push(ring, ring->count);
	if (ring->count == cfg->ring_count) {
		ring->read_index = (ring->read_index + 1) % cfg->ring_count;
	} else {
		ring->count++;
	}

	k_mutex_unlock(ring->lock);
	schedule_flush_if_needed(ring);
	return true;
}

int ram_log_ring_export_begin(struct ram_log_ring *ring, uint8_t *buffer,
			      uint16_t buffer_len, uint16_t *bytes_written)
{
	const struct ram_log_ring_config *cfg = ring->cfg;
	uint16_t entries_available;
	uint16_t written = 0;
	uint16_t index;
	uint32_t flash_count;
	int err;

	if (!buffer || !bytes_written) {
		return -EINVAL;
	}

	*bytes_written = 0;
	buffer_len -= buffer_len % cfg->entry_size;
	if (buffer_len == 0) {
		return 0;
	}

	err = cfg->storage_init();
	if (err) {
		return err;
	}

	k_mutex_lock(ring->lock, K_FOREVER);
	if (ring->export_active || ring->flush_active) {
		k_mutex_unlock(ring->lock);
		return -EBUSY;
	}
	ring->export_active = true;
	ring->export_source = RAM_LOG_RING_EXPORT_FLASH;
	ring->export_entries = 0;
	k_mutex_unlock(ring->lock);

	err = cfg->storage_get_count(&flash_count);
	if (err) {
		ram_log_ring_export_abort(ring);
		return err;
	}
	if (flash_count > 0) {
		err = cfg->storage_peek(buffer, buffer_len, &written);
		if (err || written == 0) {
			ram_log_ring_export_abort(ring);
			return err ? err : -EIO;
		}

		k_mutex_lock(ring->lock, K_FOREVER);
		if (!ring->export_active ||
		    ring->export_source != RAM_LOG_RING_EXPORT_FLASH ||
		    ring->export_entries != 0) {
			ring->export_active = false;
			ring->export_entries = 0;
			ring->export_source = RAM_LOG_RING_EXPORT_NONE;
			k_mutex_unlock(ring->lock);
			schedule_flush_if_needed(ring);
			return -EIO;
		}
		ring->export_entries = written / cfg->entry_size;
		k_mutex_unlock(ring->lock);
		*bytes_written = written;
		return 0;
	}

	k_mutex_lock(ring->lock, K_FOREVER);
	if (!ring->export_active ||
	    ring->export_source != RAM_LOG_RING_EXPORT_FLASH ||
	    ring->export_entries != 0) {
		ring->export_active = false;
		ring->export_entries = 0;
		ring->export_source = RAM_LOG_RING_EXPORT_NONE;
		k_mutex_unlock(ring->lock);
		schedule_flush_if_needed(ring);
		return -EIO;
	}

	entries_available = ring->count;
	index = ring->read_index;

	while (entries_available > 0 &&
	       (buffer_len - written) >= cfg->entry_size) {
		memcpy(&buffer[written], entry_at(ring, index), cfg->entry_size);
		written += cfg->entry_size;
		index = (index + 1) % cfg->ring_count;
		entries_available--;
	}
	if (written > 0) {
		ring->export_source = RAM_LOG_RING_EXPORT_RAM;
		ring->export_entries = written / cfg->entry_size;
	} else {
		ring->export_active = false;
		ring->export_source = RAM_LOG_RING_EXPORT_NONE;
	}
	*bytes_written = written;
	k_mutex_unlock(ring->lock);

	return 0;
}

int ram_log_ring_export_commit(struct ram_log_ring *ring)
{
	const struct ram_log_ring_config *cfg = ring->cfg;
	enum ram_log_ring_export_source source;
	uint16_t exported_entries;
	bool block_retired = false;
	int err = 0;

	k_mutex_lock(ring->lock, K_FOREVER);

	if (!ring->export_active) {
		err = -EINVAL;
		goto out;
	}

	source = ring->export_source;
	exported_entries = ring->export_entries;
	if (source == RAM_LOG_RING_EXPORT_FLASH) {
		k_mutex_unlock(ring->lock);
		err = cfg->storage_drop(exported_entries, &block_retired);
		k_mutex_lock(ring->lock, K_FOREVER);
		if (!ring->export_active || ring->export_source != source ||
		    ring->export_entries != exported_entries) {
			err = -EIO;
		}
	} else if (source == RAM_LOG_RING_EXPORT_RAM &&
		   exported_entries <= ring->count) {
		ring->read_index = (ring->read_index + exported_entries) %
				   cfg->ring_count;
		ring->count -= exported_entries;
	} else {
		err = -EINVAL;
	}

out:
	ring->export_active = false;
	ring->export_entries = 0;
	ring->export_source = RAM_LOG_RING_EXPORT_NONE;
	k_mutex_unlock(ring->lock);

	if (!err) {
		if (source == RAM_LOG_RING_EXPORT_FLASH) {
			/* A flash export frees blocks: RAM blocks may follow. */
			refresh_store_full(ring);
		}
		schedule_flush_if_needed(ring);
	}
	return err;
}

void ram_log_ring_export_abort(struct ram_log_ring *ring)
{
	k_mutex_lock(ring->lock, K_FOREVER);
	ring->export_active = false;
	ring->export_entries = 0;
	ring->export_source = RAM_LOG_RING_EXPORT_NONE;
	k_mutex_unlock(ring->lock);

	schedule_flush_if_needed(ring);
}

void ram_log_ring_set_link_active(struct ram_log_ring *ring, bool active)
{
	k_mutex_lock(ring->lock, K_FOREVER);
	ring->link_active = active;
	k_mutex_unlock(ring->lock);

	if (!active) {
		schedule_flush_if_needed(ring);
	}
}

int ram_log_ring_sync(struct ram_log_ring *ring)
{
	return ring->cfg->storage_sync();
}

int ram_log_ring_get_count(struct ram_log_ring *ring, uint16_t *count)
{
	uint32_t total;
	int err;

	if (!count) {
		return -EINVAL;
	}

	err = ring->cfg->storage_get_count(&total);
	if (err) {
		return err;
	}

	k_mutex_lock(ring->lock, K_FOREVER);
	total += ring->count;
	k_mutex_unlock(ring->lock);

	*count = (uint16_t)MIN(total, UINT16_MAX);
	return 0;
}
