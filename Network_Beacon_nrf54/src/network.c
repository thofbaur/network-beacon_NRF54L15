#include <errno.h>
#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "common_include.h"
#include "device.h"
#include "network.h"
#include "network_storage.h"
#include "param_storage.h"
#include "radio.h"
#include "storage_work_queue.h"

#define NETWORK_PARAMS_STORAGE_KEY "dsa/network"
#define NETWORK_PARAMS_STORED_SIZE 5U
#define NETWORK_PARAMS_STORED_SIZE_V3 3U
#define NETWORK_PARAMS_STORED_SIZE_V2 2U

struct network_params {
	uint8_t rssi_threshold;
	uint8_t tracking_active;
	uint8_t rssi_threshold_location;
	/* S21: periodic partial-block flush interval, shared with the
	 * self-report and eco-log RAM buffers.
	 */
	uint16_t flush_interval_s;
};

static struct network_params params_network;
static struct network_params command_old_params_network;
static bool command_batch_active;
static atomic_t tracking_active;

typedef struct {
	uint8_t     id;
	uint8_t     time[3];
	uint8_t     rssi;  // negative value, e.g., -80 dBm is stored as 80
} contact_entry;
BUILD_ASSERT(sizeof(contact_entry) == NETWORK_CONTACT_ENTRY_SIZE,
	     "Contact entry size must match exported contact format");





BUILD_ASSERT(CONFIG_DSA_NETWORK_FLUSH_THRESHOLD <=
	     CONFIG_DSA_NETWORK_RING_COUNT,
	     "Contact RAM flush threshold exceeds contact ring");

static contact_entry data_array[CONFIG_DSA_NETWORK_RING_COUNT];
static uint16_t idx_read = 0;
static uint16_t idx_write = 0;
static uint16_t contact_count = 0;
/* Contacts lost (RAM full, flash store full) and not yet reported in a
 * readout header (S6); under contact_lock. */
static uint32_t contacts_discarded;
enum contact_export_source {
	CONTACT_EXPORT_NONE,
	CONTACT_EXPORT_NVM,
	CONTACT_EXPORT_RAM,
};
static enum contact_export_source contact_export_source;
static uint16_t contact_export_bytes;
static bool contact_flush_active;
/* Cached network_storage_is_full(), refreshed on the storage work queue
 * and after a flash export: contacts are recorded from the radio
 * context, which must not touch the store.
 */
static bool contact_flash_full;
/* A central is connected: no flush until the link ends (S20). */
static bool contact_link_active;
static uint16_t contact_flush_entries;
static uint16_t contact_flush_read_index;
static uint8_t contact_flush_block[NETWORK_STORAGE_BLOCK_DATA_LEN];
static K_MUTEX_DEFINE(contact_lock);

static void network_status_update_handler(struct k_work *work);
static void network_flush_handler(struct k_work *work);
static void network_flush_age_poll_handler(struct k_work *work);
static void network_schedule_flush_if_needed(void);
static bool network_params_equal(const struct network_params *a,
				 const struct network_params *b);
static uint8_t contact_status_from_count(uint32_t number_dataset);

static K_WORK_DELAYABLE_DEFINE(network_status_update_work,
			       network_status_update_handler);
static K_WORK_DEFINE(network_flush_work, network_flush_handler);
/* S21: periodic recheck so a quiet beacon's age-based flush (no new
 * contact to trigger network_schedule_flush_if_needed()) still runs
 * close to flush_interval_s. Cheap relative to that interval (default
 * 12 h): a no-op check unless a flush is actually due.
 */
#define NETWORK_FLUSH_AGE_POLL_S 300
static K_WORK_DELAYABLE_DEFINE(network_flush_age_poll_work,
			       network_flush_age_poll_handler);

static void contact_time_put(uint8_t time[3], uint32_t uptime_s)
{
	time[0] = (uptime_s >> 16) & 0xff;
	time[1] = (uptime_s >> 8) & 0xff;
	time[2] = uptime_s & 0xff;
}

static void contact_entry_write(uint8_t *buffer, const contact_entry *entry)
{
	buffer[0] = entry->id;
	buffer[1] = entry->time[0];
	buffer[2] = entry->time[1];
	buffer[3] = entry->time[2];
	buffer[4] = entry->rssi;
}

static void reset_parameters(void)
{
	params_network.rssi_threshold =
		CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD;
	params_network.rssi_threshold_location =
		CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD_LOCATION;
	params_network.tracking_active =
		IS_ENABLED(CONFIG_DSA_NETWORK_DEFAULT_TRACKING_ACTIVE);
	params_network.flush_interval_s =
		CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S;
	atomic_set(&tracking_active, params_network.tracking_active);
}


int network_init(void)
{
	int err;
	int storage_err;
	uint32_t contact_total;

	reset_parameters();
	storage_work_queue_init();
	k_work_reschedule(&network_flush_age_poll_work,
			  K_SECONDS(NETWORK_FLUSH_AGE_POLL_S));

	/* The settings do not depend on the contact store: load them first. */
	err = network_params_load();
	if (err == -ENOENT) {
		printk("No stored network parameters, using defaults\n");
	} else if (err) {
		printk("Failed to load network parameters (err %d), using defaults\n", err);
	}

	storage_err = network_storage_init();
	if (storage_err) {
		printk("Failed to initialize network contact NVM storage (err %d)\n",
		       storage_err);
		/* Contacts in RAM only, until a later access mounts the store. */
		k_mutex_lock(&contact_lock, K_FOREVER);
		contact_total = contact_count;
		k_mutex_unlock(&contact_lock);
		device_set_network_status_bits(
			DATA_LEVEL_MASK,
			contact_status_from_count(contact_total));
		return storage_err;
	}

	err = network_get_contact_count(&contact_total);
	if (err) {
		printk("Failed to initialize network status (err %d)\n", err);
		return err;
	}
	device_set_network_status_bits(
		DATA_LEVEL_MASK,
		contact_status_from_count(contact_total));

	return 0;
}

void network_command_begin(void)
{
	command_old_params_network = params_network;
	command_batch_active = true;
}

int network_command_check(uint8_t parameter, uint16_t value)
{
	switch (parameter) {
	case P_RSSI_NETWORK:
	case P_RSSI_LOCATION:
		return value > UINT8_MAX ? -EINVAL : 0;
	case P_TRACKING_ACTIVE:
		return value > 1U ? -EINVAL : 0;
	case P_NETWORK_FLUSH_INTERVAL_S:
		return value == 0U ? -EINVAL : 0;
	default:
		return -ENOENT;
	}
}

void network_apply_command(uint8_t parameter, uint16_t value)
{
	switch (parameter) {
	case P_RSSI_NETWORK:
		if (value > UINT8_MAX) {
			printk("Rejecting invalid RSSI threshold value %u\n", value);
			return;
		}
		params_network.rssi_threshold = (uint8_t)value;
		printk("Network RSSI threshold set to -%u dBm\n", params_network.rssi_threshold);
		break;
	case P_RSSI_LOCATION:
		if (value > UINT8_MAX) {
			printk("Rejecting invalid location RSSI threshold value %u\n", value);
			return;
		}
		params_network.rssi_threshold_location = (uint8_t)value;
		printk("Location RSSI threshold set to -%u dBm\n",
		       params_network.rssi_threshold_location);
		break;
	case P_NETWORK_FLUSH_INTERVAL_S:
		if (value == 0U) {
			printk("Rejecting invalid flush interval value %u\n", value);
			return;
		}
		params_network.flush_interval_s = (uint16_t)value;
		printk("Network partial-block flush interval set to %u s\n",
		       params_network.flush_interval_s);
		break;
	case P_NETWORK_RESET_PARAMS:
		reset_parameters();
		printk("Network parameters reset\n");
		break;
	case P_TRACKING_ACTIVE:
		if (value > 1U) {
			printk("Rejecting invalid tracking-active value %u\n", value);
			return;
		}
		params_network.tracking_active = (uint8_t)value;
		atomic_set(&tracking_active, value != 0U);
		printk("Network contact tracking %s\n",
		       value ? "enabled" : "disabled");
		break;
	default:
		printk("Unknown network parameter 0x%02x value %u\n", parameter, value);
		break;
	}
}

void network_command_commit(void)
{
	if (!command_batch_active) {
		return;
	}
	command_batch_active = false;

	if (!network_params_equal(&command_old_params_network, &params_network)) {
		int err = network_params_save();

		if (err) {
			printk("Failed to save network parameters (err %d)\n", err);
		}
	}
}

int network_params_load(void)
{
	uint8_t stored[NETWORK_PARAMS_STORED_SIZE];
	uint8_t stored_v3[NETWORK_PARAMS_STORED_SIZE_V3];
	uint8_t stored_v2[NETWORK_PARAMS_STORED_SIZE_V2];
	uint8_t legacy_rssi;
	int err;

	err = param_storage_load(NETWORK_PARAMS_STORAGE_KEY, &stored,
				 sizeof(stored));
	if (!err) {
		if (stored[1] > 1U || sys_get_be16(&stored[3]) == 0U) {
			device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, true);
			return -EBADMSG;
		}
		params_network.rssi_threshold = stored[0];
		params_network.tracking_active = stored[1];
		params_network.rssi_threshold_location = stored[2];
		params_network.flush_interval_s = sys_get_be16(&stored[3]);
		atomic_set(&tracking_active, stored[1] != 0U);
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, false);
		return 0;
	}
	if (err == -ENOENT) {
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, false);
		return err;
	}

	/* Migrate the previous versioned record (no flush interval yet). */
	err = param_storage_load(NETWORK_PARAMS_STORAGE_KEY, &stored_v3,
				 sizeof(stored_v3));
	if (!err) {
		if (stored_v3[1] > 1U) {
			device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, true);
			return -EBADMSG;
		}
		params_network.rssi_threshold = stored_v3[0];
		params_network.tracking_active = stored_v3[1];
		params_network.rssi_threshold_location = stored_v3[2];
		params_network.flush_interval_s =
			CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S;
		atomic_set(&tracking_active, stored_v3[1] != 0U);
		err = network_params_save();
		if (!err) {
			printk("Migrated network parameters with default flush interval\n");
		}
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, err != 0);
		return err;
	}

	/* Migrate the record before that (RSSI + tracking only, no
	 * location threshold).
	 */
	err = param_storage_load(NETWORK_PARAMS_STORAGE_KEY, &stored_v2,
				 sizeof(stored_v2));
	if (!err) {
		if (stored_v2[1] > 1U) {
			device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, true);
			return -EBADMSG;
		}
		params_network.rssi_threshold = stored_v2[0];
		params_network.tracking_active = stored_v2[1];
		params_network.rssi_threshold_location =
			CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD_LOCATION;
		params_network.flush_interval_s =
			CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S;
		atomic_set(&tracking_active, stored_v2[1] != 0U);
		err = network_params_save();
		if (!err) {
			printk("Migrated network parameters with default location RSSI threshold and flush interval\n");
		}
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, err != 0);
		return err;
	}

	/* Migrate the original versioned record, which only contained RSSI. */
	err = param_storage_load(NETWORK_PARAMS_STORAGE_KEY, &legacy_rssi,
				 sizeof(legacy_rssi));
	if (!err) {
		params_network.rssi_threshold = legacy_rssi;
		params_network.tracking_active = 1U;
		params_network.rssi_threshold_location =
			CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD_LOCATION;
		params_network.flush_interval_s =
			CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S;
		atomic_set(&tracking_active, 1);
		err = network_params_save();
		if (!err) {
			printk("Migrated network parameters with tracking enabled\n");
		}
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, err != 0);
		return err;
	}

	err = param_storage_load_legacy(NETWORK_PARAMS_STORAGE_KEY,
					&legacy_rssi, sizeof(legacy_rssi));
	if (err == -ENOENT) {
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, false);
		return err;
	}
	if (err) {
		device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, true);
		return err;
	}

	params_network.rssi_threshold = legacy_rssi;
	params_network.tracking_active = 1U;
	params_network.rssi_threshold_location =
		CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD_LOCATION;
	params_network.flush_interval_s =
		CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S;
	atomic_set(&tracking_active, 1);
	err = network_params_save();
	if (!err) {
		printk("Migrated network parameters to versioned storage\n");
	}
	device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, err != 0);
	return err;
}

int network_params_save(void)
{
	uint8_t stored[NETWORK_PARAMS_STORED_SIZE] = {
		params_network.rssi_threshold,
		params_network.tracking_active,
		params_network.rssi_threshold_location,
	};

	sys_put_be16(params_network.flush_interval_s, &stored[3]);

	int err = param_storage_save(NETWORK_PARAMS_STORAGE_KEY,
				    &stored, sizeof(stored));

	device_set_storage_fault(STORAGE_FAULT_NETWORK_PARAMS, err != 0);
	return err;
}

static bool network_params_equal(const struct network_params *a,
				 const struct network_params *b)
{
	return a->rssi_threshold == b->rssi_threshold &&
	       a->tracking_active == b->tracking_active &&
	       a->rssi_threshold_location == b->rssi_threshold_location &&
	       a->flush_interval_s == b->flush_interval_s;
}

uint16_t network_get_flush_interval_s(void)
{
	return params_network.flush_interval_s;
}

/* The count is up to the flash + RAM capacity (216 156), above UINT16_MAX:
 * levels 5-7 need the full 32-bit count (B4).
 */
static uint8_t contact_status_from_count(uint32_t number_dataset)
{
	if (number_dataset > DATA_LEVEL_7) {
		return 7 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_6) {
		return 6 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_5) {
		return 5 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_4) {
		return 4 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_3) {
		return 3 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_2) {
		return 2 << P_SHIFT_STATUS_DATA;
	}
	if (number_dataset > DATA_LEVEL_1) {
		return 1 << P_SHIFT_STATUS_DATA;
	}

	return 0;
}

static void network_schedule_tag_update_once(k_timeout_t delay)
{
	if (k_work_delayable_is_pending(&network_status_update_work)) {
		return;
	}

	k_work_reschedule(&network_status_update_work, delay);
}

static void network_update_tag(void)
{
	k_work_reschedule(&network_status_update_work, K_NO_WAIT);
}

/* Contacts in RAM at which a flush is due (S20): one block while the
 * flash has a free block; while it is full RAM keeps the contacts up to
 * CONFIG_DSA_NETWORK_FLUSH_THRESHOLD, and that flush replaces the
 * oldest flash block. contact_lock held.
 */
static uint16_t contact_flush_level(void)
{
	if (contact_flash_full) {
		return CONFIG_DSA_NETWORK_FLUSH_THRESHOLD;
	}
	return MIN((uint16_t)NETWORK_STORAGE_BLOCK_CONTACTS,
		   (uint16_t)CONFIG_DSA_NETWORK_FLUSH_THRESHOLD);
}

static uint32_t contact_time_get(const uint8_t time[3])
{
	return ((uint32_t)time[0] << 16) | ((uint32_t)time[1] << 8) | time[2];
}

/* S21: a quiet beacon that never reaches contact_flush_level() still
 * reaches flash once its oldest RAM contact has sat longer than
 * params_network.flush_interval_s, instead of risking it to the next
 * reboot or waiting for a readout. Both times are the low 24 bits of
 * k_uptime_seconds() (contact_time_put()'s format), so the subtraction is
 * done mod 2^24; correct as long as the true elapsed time (bounded by
 * flush_interval_s, at most 65535 s) stays well under half that range.
 * A delta of half the range or more is therefore never a genuine age (real
 * wraparound only produces small deltas) - treated as not due rather than
 * as a huge one, which also keeps this sane against
 * network_development_validation_append_contact()'s synthetic uptimes
 * (chosen for export/ordering tests, unrelated to the simulated clock).
 * contact_lock held.
 */
static bool contact_flush_age_due(void)
{
	uint32_t now;
	uint32_t oldest;
	uint32_t elapsed;

	if (contact_count == 0) {
		return false;
	}
	now = (uint32_t)k_uptime_seconds() & 0xFFFFFFU;
	oldest = contact_time_get(data_array[idx_read].time);
	elapsed = (now - oldest) & 0xFFFFFFU;
	return elapsed < 0x800000U && elapsed >= params_network.flush_interval_s;
}

/* contact_lock held. */
static bool contact_flush_due(void)
{
	return contact_count >= contact_flush_level() || contact_flush_age_due();
}

/* Not with contact_lock held. */
static void contact_flash_full_refresh(void)
{
	bool full = network_storage_is_full();

	k_mutex_lock(&contact_lock, K_FOREVER);
	contact_flash_full = full;
	k_mutex_unlock(&contact_lock);
}

static void network_schedule_flush_if_needed(void)
{
	bool flush_needed;

	k_mutex_lock(&contact_lock, K_FOREVER);
	flush_needed = !contact_flush_active && !contact_link_active &&
		       contact_export_source == CONTACT_EXPORT_NONE &&
		       contact_flush_due();
	k_mutex_unlock(&contact_lock);

	if (flush_needed) {
		storage_work_submit(&network_flush_work);
	}
}

static void network_flush_handler(struct k_work *work)
{
	uint16_t entries_to_flush;
	uint16_t bytes_to_flush;
	uint16_t read_index;
	int err;

	ARG_UNUSED(work);

	contact_flash_full_refresh();
	k_mutex_lock(&contact_lock, K_FOREVER);

	if (contact_flush_active || contact_link_active ||
	    contact_export_source != CONTACT_EXPORT_NONE ||
	    !contact_flush_due()) {
		k_mutex_unlock(&contact_lock);
		return;
	}

	entries_to_flush = MIN((uint16_t)NETWORK_STORAGE_BLOCK_CONTACTS,
			       contact_count);
	bytes_to_flush = entries_to_flush * NETWORK_CONTACT_ENTRY_SIZE;
	read_index = idx_read;

	for (uint16_t i = 0; i < entries_to_flush; i++) {
		contact_entry_write(&contact_flush_block[i * NETWORK_CONTACT_ENTRY_SIZE],
				    &data_array[read_index]);
		read_index = (read_index + 1) %
			     CONFIG_DSA_NETWORK_RING_COUNT;
	}

	contact_flush_active = true;
	contact_flush_entries = entries_to_flush;
	contact_flush_read_index = idx_read;
	k_mutex_unlock(&contact_lock);

	err = network_storage_append_block(contact_flush_block, bytes_to_flush);

	k_mutex_lock(&contact_lock, K_FOREVER);
	if (err) {
		contact_flush_active = false;
		contact_flush_entries = 0;
		k_mutex_unlock(&contact_lock);
		printk("Failed to flush contacts to NVM (err %d)\n", err);
		return;
	}

	if (idx_read != contact_flush_read_index ||
	    contact_count < contact_flush_entries) {
		contact_flush_active = false;
		contact_flush_entries = 0;
		k_mutex_unlock(&contact_lock);
		printk("Contact RAM changed during reserved flash flush\n");
		return;
	}

	idx_read = (idx_read + contact_flush_entries) %
		   CONFIG_DSA_NETWORK_RING_COUNT;
	contact_count -= contact_flush_entries;
	printk("Flushed %u contact(s) from RAM to flash, %u remain in RAM\n",
	       contact_flush_entries, contact_count);
	contact_flush_active = false;
	contact_flush_entries = 0;

	k_mutex_unlock(&contact_lock);
	network_update_tag();
	network_schedule_flush_if_needed();
}

static void network_flush_age_poll_handler(struct k_work *work)
{
	ARG_UNUSED(work);

	network_schedule_flush_if_needed();
	k_work_reschedule(&network_flush_age_poll_work,
			  K_SECONDS(NETWORK_FLUSH_AGE_POLL_S));
}

static void network_status_update_handler(struct k_work *work)
{
	int err;
	uint32_t number_dataset;

	ARG_UNUSED(work);

	err = network_get_contact_count(&number_dataset);
	if (err) {
		printk("Failed to count stored contacts (err %d)\n", err);
		return;
	}
	device_set_network_status_bits(
		DATA_LEVEL_MASK,
		contact_status_from_count(number_dataset));
	err = adv_update();
	if (err) {
		printk("Failed to update network status advertising data (err %d)\n", err);
	}
}

void network_evaluate_contact(uint8_t id, int8_t rssi, bool is_location_tag)
{
    uint8_t rssi_magnitude = (uint8_t)(-(int16_t)rssi);
    uint8_t threshold = is_location_tag ? params_network.rssi_threshold_location
					 : params_network.rssi_threshold;

    if (!atomic_get(&tracking_active)) {
	    return;
    }

    if (rssi_magnitude <= threshold)
    {
		k_mutex_lock(&contact_lock, K_FOREVER);
		if (contact_count == CONFIG_DSA_NETWORK_RING_COUNT &&
		    (contact_export_source != CONTACT_EXPORT_NONE ||
		     contact_flush_active)) {
			contacts_discarded++;
			k_mutex_unlock(&contact_lock);
			printk("Contact RAM full during export; dropping newest contact\n");
			return;
		}

		data_array[idx_write].id = id;
		contact_time_put(data_array[idx_write].time, (uint32_t)k_uptime_seconds());
		data_array[idx_write].rssi = rssi_magnitude;
		idx_write = (idx_write + 1) %
			    CONFIG_DSA_NETWORK_RING_COUNT;

		if (contact_count == CONFIG_DSA_NETWORK_RING_COUNT) {
			idx_read = (idx_read + 1) %
				   CONFIG_DSA_NETWORK_RING_COUNT;
			contacts_discarded++; /* the oldest RAM contact */
		} else {
			contact_count++;
		}
		k_mutex_unlock(&contact_lock);
		network_schedule_flush_if_needed();

		network_schedule_tag_update_once(
			K_MSEC(CONFIG_DSA_NETWORK_STATUS_UPDATE_DELAY_MS));
    }
}

#if defined(CONFIG_DSA_DEV_SYNTHETIC_CONTACTS)
void network_development_validation_append_contact(uint8_t id,
						   uint32_t uptime_s,
						   uint8_t rssi)
{
	if (!atomic_get(&tracking_active)) {
		return;
	}

	k_mutex_lock(&contact_lock, K_FOREVER);
	if (contact_count == CONFIG_DSA_NETWORK_RING_COUNT &&
	    (contact_export_source != CONTACT_EXPORT_NONE ||
	     contact_flush_active)) {
		k_mutex_unlock(&contact_lock);
		return;
	}

	data_array[idx_write].id = id;
	contact_time_put(data_array[idx_write].time, uptime_s);
	data_array[idx_write].rssi = rssi;
	idx_write = (idx_write + 1) %
		    CONFIG_DSA_NETWORK_RING_COUNT;

	if (contact_count == CONFIG_DSA_NETWORK_RING_COUNT) {
		idx_read = (idx_read + 1) %
			   CONFIG_DSA_NETWORK_RING_COUNT;
	} else {
		contact_count++;
	}
	k_mutex_unlock(&contact_lock);
	network_schedule_flush_if_needed();

	network_schedule_tag_update_once(
		K_MSEC(CONFIG_DSA_NETWORK_STATUS_UPDATE_DELAY_MS));
}

/* True while RAM holds at least the flush level (one block, or the flush
 * threshold while the flash is full; S20), i.e. a flush to flash is due or
 * running.
 */
bool network_development_validation_flush_due(void)
{
	bool due;

	k_mutex_lock(&contact_lock, K_FOREVER);
	due = contact_count >= contact_flush_level();
	k_mutex_unlock(&contact_lock);
	return due;
}
#endif

int network_contact_export_begin(uint8_t *buffer, uint16_t buffer_len,
				 uint16_t *bytes_written)
{
	uint16_t written = 0;
	uint16_t read_index;
	uint16_t entries_available;
	uint32_t nvm_contacts;
	int err;

	if (!buffer || !bytes_written) {
		return -EINVAL;
	}

	buffer_len -= buffer_len % NETWORK_CONTACT_ENTRY_SIZE;
	*bytes_written = 0;
	if (buffer_len == 0) {
		return 0;
	}

	k_mutex_lock(&contact_lock, K_FOREVER);

	if (contact_export_source != CONTACT_EXPORT_NONE ||
	    contact_flush_active) {
		k_mutex_unlock(&contact_lock);
		return -EBUSY;
	}

	contact_export_source = CONTACT_EXPORT_NVM;
	contact_export_bytes = 0;
	k_mutex_unlock(&contact_lock);

	err = network_storage_get_contact_count(&nvm_contacts);
	if (err) {
		network_contact_export_abort();
		return err;
	}
	if (nvm_contacts > 0) {
		err = network_storage_peek(buffer, buffer_len, &written);
		if (err || written == 0) {
			network_contact_export_abort();
			return err ? err : -EIO;
		}

		k_mutex_lock(&contact_lock, K_FOREVER);
		if (contact_export_source != CONTACT_EXPORT_NVM ||
		    contact_export_bytes != 0) {
			contact_export_source = CONTACT_EXPORT_NONE;
			contact_export_bytes = 0;
			k_mutex_unlock(&contact_lock);
			network_schedule_flush_if_needed();
			return -EIO;
		}
		contact_export_bytes = written;
		k_mutex_unlock(&contact_lock);
		*bytes_written = written;
		return 0;
	}

	k_mutex_lock(&contact_lock, K_FOREVER);
	if (contact_export_source != CONTACT_EXPORT_NVM ||
	    contact_export_bytes != 0) {
		contact_export_source = CONTACT_EXPORT_NONE;
		contact_export_bytes = 0;
		k_mutex_unlock(&contact_lock);
		network_schedule_flush_if_needed();
		return -EIO;
	}

	read_index = idx_read;
	entries_available = contact_count;

	while (entries_available > 0 &&
	       (buffer_len - written) >= NETWORK_CONTACT_ENTRY_SIZE) {
		contact_entry_write(&buffer[written], &data_array[read_index]);
		written += NETWORK_CONTACT_ENTRY_SIZE;

		read_index = (read_index + 1) %
			     CONFIG_DSA_NETWORK_RING_COUNT;
		entries_available--;
	}

	if (written > 0) {
		contact_export_source = CONTACT_EXPORT_RAM;
		contact_export_bytes = written;
	} else {
		contact_export_source = CONTACT_EXPORT_NONE;
	}
	*bytes_written = written;
	k_mutex_unlock(&contact_lock);

	return 0;
}

int network_contact_export_commit(void)
{
	enum contact_export_source source;
	uint16_t exported_bytes;
	uint16_t entries_to_drop;
	int err = 0;

	k_mutex_lock(&contact_lock, K_FOREVER);
	source = contact_export_source;
	exported_bytes = contact_export_bytes;

	switch (source) {
	case CONTACT_EXPORT_NVM:
		/* Keep the export reservation active, but release the RAM contact
		 * lock while the store writes a retired marker.
		 */
		k_mutex_unlock(&contact_lock);
		err = network_storage_drop(exported_bytes);
		k_mutex_lock(&contact_lock, K_FOREVER);
		if (contact_export_source != source ||
		    contact_export_bytes != exported_bytes) {
			err = -EIO;
			break;
		}
		/* STORAGE_FULL_CONTACT is owned by flash_ring_store (B2). */
		break;
	case CONTACT_EXPORT_RAM:
		entries_to_drop = exported_bytes / NETWORK_CONTACT_ENTRY_SIZE;
		if (entries_to_drop > contact_count) {
			err = -EIO;
			break;
		}
		idx_read = (idx_read + entries_to_drop) %
			   CONFIG_DSA_NETWORK_RING_COUNT;
		contact_count -= entries_to_drop;
		break;
	case CONTACT_EXPORT_NONE:
	default:
		err = -EINVAL;
		break;
	}

	contact_export_source = CONTACT_EXPORT_NONE;
	contact_export_bytes = 0;
	k_mutex_unlock(&contact_lock);

	if (!err) {
		if (source == CONTACT_EXPORT_NVM) {
			/* A flash export frees blocks: RAM blocks may follow. */
			contact_flash_full_refresh();
		}
		network_update_tag();
		network_schedule_flush_if_needed();
	}

	return err;
}

void network_contact_export_abort(void)
{
	k_mutex_lock(&contact_lock, K_FOREVER);
	contact_export_source = CONTACT_EXPORT_NONE;
	contact_export_bytes = 0;
	k_mutex_unlock(&contact_lock);

	network_schedule_flush_if_needed();
}

void network_set_link_active(bool active)
{
	k_mutex_lock(&contact_lock, K_FOREVER);
	contact_link_active = active;
	k_mutex_unlock(&contact_lock);

	if (!active) {
		network_schedule_flush_if_needed();
	}
}

int network_sync_contact_storage(void)
{
	return network_storage_sync();
}

uint32_t network_get_discarded_contacts(void)
{
	uint32_t discarded;

	k_mutex_lock(&contact_lock, K_FOREVER);
	contacts_discarded += network_storage_take_discarded();
	discarded = contacts_discarded;
	k_mutex_unlock(&contact_lock);
	return discarded;
}

void network_discarded_contacts_reported(uint32_t reported)
{
	k_mutex_lock(&contact_lock, K_FOREVER);
	contacts_discarded -= MIN(reported, contacts_discarded);
	k_mutex_unlock(&contact_lock);
}

int network_get_contact_count(uint32_t *count)
{
	uint32_t stored_count;
	int err;

	if (!count) {
		return -EINVAL;
	}

	err = network_storage_get_contact_count(&stored_count);
	if (err) {
		return err;
	}

	k_mutex_lock(&contact_lock, K_FOREVER);
	*count = stored_count + contact_count;
	k_mutex_unlock(&contact_lock);

	return 0;
}
