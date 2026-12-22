#ifndef RAM_LOG_RING_H
#define RAM_LOG_RING_H

#include <stdbool.h>
#include <stdint.h>

#include <zephyr/kernel.h>

/*
 * Generic RAM ring buffer of fixed-size entries, flushed in fixed-size
 * batches to a flash-backed domain, with single-owner export
 * (flash-then-RAM) begin/commit/abort semantics. Flush rule (S20): a
 * batch goes to flash as soon as RAM holds one, while the store has a
 * free block; while it is full, RAM keeps the entries until
 * flush_threshold and the flush then replaces the oldest flash block.
 *
 * One struct ram_log_ring instance per domain (self-report, eco log, ...).
 * Each domain owns its own entries/flush_buffer storage, sized to its own
 * ring_count/entry_size/flush_batch, and supplies its flash storage calls,
 * Kconfig-derived thresholds, and log text via a const ram_log_ring_config.
 * All the ring-management, flush-scheduling, and export logic lives once in
 * ram_log_ring.c.
 */

struct ram_log_ring_config {
	uint16_t ring_count;
	uint16_t entry_size;
	uint16_t flush_threshold;
	uint16_t flush_batch;
	uint32_t flush_retry_ms;
	int (*storage_init)(void);
	int (*storage_append)(const uint8_t *entries, uint16_t entry_count);
	int (*storage_peek)(uint8_t *buffer, uint16_t buffer_len,
			    uint16_t *bytes_written);
	int (*storage_drop)(uint16_t entry_count, bool *block_retired);
	int (*storage_sync)(void);
	int (*storage_get_count)(uint32_t *count);
	/* *full = no free flash block. NULL = never full. An error counts
	 * as full (flush only at flush_threshold).
	 */
	int (*storage_is_full)(bool *full);
	/* Optional (NULL = no age rule): current flush_interval_s (S21),
	 * shared with network.c's contact flush via
	 * network_get_flush_interval_s(). When set, a flush is also due
	 * once the oldest entry in RAM has sat this many seconds, even
	 * below flush_batch - these domains are small and infrequent, so
	 * leaving a handful of entries in RAM for days would otherwise be
	 * common.
	 */
	uint16_t (*get_flush_interval_s)(void);
	/* Used only in printk() text, e.g. "eco log", "self-report". */
	const char *domain_name;
};

enum ram_log_ring_export_source {
	RAM_LOG_RING_EXPORT_NONE,
	RAM_LOG_RING_EXPORT_FLASH,
	RAM_LOG_RING_EXPORT_RAM,
};

struct ram_log_ring {
	const struct ram_log_ring_config *cfg;
	struct k_mutex *lock;
	/* Domain-owned buffers: ring_count * entry_size and
	 * flush_batch * entry_size bytes respectively.
	 */
	uint8_t *entries;
	uint8_t *flush_buffer;
	uint16_t read_index;
	uint16_t write_index;
	uint16_t count;
	uint16_t export_entries;
	uint16_t flush_read_index;
	bool export_active;
	bool flush_active;
	/* Cached storage_is_full(), refreshed on the storage work queue and
	 * after an export: push() runs in other contexts and must not touch
	 * the store.
	 */
	bool store_full;
	/* A central is connected: no flush until the link ends (S20). */
	bool link_active;
	enum ram_log_ring_export_source export_source;
	struct k_work_delayable flush_work;
	/* S21: uptime (seconds) at which the current oldest RAM entry was
	 * pushed, -1 while the ring is empty. Exact only while the ring
	 * empties completely between pushes (the normal case at these
	 * domains' field volumes); a flush that leaves entries behind
	 * restarts the clock from that flush's time rather than tracking
	 * each entry's own age, which this generic ring has no visibility
	 * into (entries are opaque domain-specific blobs).
	 */
	int64_t oldest_push_uptime_s;
	struct k_work_delayable age_poll_work;
};

void ram_log_ring_init(struct ram_log_ring *ring);
/* Returns true if the entry was stored, false if it was dropped because the
 * ring is full and its oldest entry is pinned by an in-progress export or
 * flush (the caller should skip any "stored" side effect, e.g. an LED
 * flash, in that case).
 */
bool ram_log_ring_push(struct ram_log_ring *ring, const uint8_t *entry);
int ram_log_ring_export_begin(struct ram_log_ring *ring, uint8_t *buffer,
			      uint16_t buffer_len, uint16_t *bytes_written);
int ram_log_ring_export_commit(struct ram_log_ring *ring);
void ram_log_ring_export_abort(struct ram_log_ring *ring);
int ram_log_ring_sync(struct ram_log_ring *ring);
/* S20: no flush while a central is connected (keeps the export and
 * the flush apart, B7); a block that became due follows when the link
 * ends. Called from nus.c on connect and disconnect.
 */
void ram_log_ring_set_link_active(struct ram_log_ring *ring, bool active);
int ram_log_ring_get_count(struct ram_log_ring *ring, uint16_t *count);

#endif /* RAM_LOG_RING_H */
