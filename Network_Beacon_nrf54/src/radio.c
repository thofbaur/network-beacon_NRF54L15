#include <errno.h>
#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gap.h>
#include <zephyr/bluetooth/hci_types.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/util.h>
#include "common_include.h"
#include "radio_ids.h"
#include "network.h"
#include "param_storage.h"
#include "radio.h"
#include "nus.h"
#include "device.h"
#include "eco_log.h"
#include "led.h"
#include "motion.h"
#include "param_set.h"
/* Radio Parameters
 *
 */
#define CONNECTABLE_ADV_INTERVAL_MIN \
	BT_GAP_MS_TO_ADV_INTERVAL(CONFIG_DSA_ADV_INTERVAL_MIN_MS)
#define CONNECTABLE_ADV_INTERVAL_MAX \
	BT_GAP_MS_TO_ADV_INTERVAL(CONFIG_DSA_ADV_INTERVAL_MAX_MS)
#define SCAN_WINDOW \
	BT_GAP_MS_TO_SCAN_WINDOW(CONFIG_DSA_SCAN_WINDOW_MS)
#define SCAN_INTERVAL \
	BT_GAP_MS_TO_SCAN_INTERVAL(CONFIG_DSA_SCAN_INTERVAL_MS)
#define CONNECTABLE_ADV_INTERVAL_MIN_ECO \
	BT_GAP_MS_TO_ADV_INTERVAL( \
		CONFIG_DSA_ECO_ADV_INTERVAL_MIN_MS)
#define CONNECTABLE_ADV_INTERVAL_MAX_ECO \
	BT_GAP_MS_TO_ADV_INTERVAL( \
		CONFIG_DSA_ECO_ADV_INTERVAL_MAX_MS)
#define ECO_SCAN_WINDOW \
	BT_GAP_MS_TO_SCAN_WINDOW(CONFIG_DSA_ECO_SCAN_WINDOW_MS)
#define HIGH_ACTIVITY				1
#define ECO_ACTIVITY				0
#define ADV_DATA_MAX_LEN		31
/* Renamed from "dsa/radio": low-activity mode was replaced by eco mode and
 * the stored field layout's meaning changed (see DECISIONS.md), so the old
 * key is deliberately abandoned rather than reinterpreted.
 */
#define RADIO_PARAMS_STORAGE_KEY	"dsa/radio2"
#define RADIO_PARAMS_STORED_SIZE	17U

#define SCAN_INTERVAL_MIN_UNITS		0x0004
#define SCAN_INTERVAL_MAX_UNITS		0x4000



/* id, radio status, network status, parameter set version (ADV_POS_*). */
static uint8_t mfg_data[] = { 0xff, 0x00, 0x00, 0x00 };

static const struct bt_data ad[] = {
	BT_DATA(BT_DATA_NAME_COMPLETE, CONFIG_BT_DEVICE_NAME, strlen(CONFIG_BT_DEVICE_NAME)),
	BT_DATA(BT_DATA_MANUFACTURER_DATA, mfg_data, sizeof(mfg_data)),
};

struct radio_params {
	uint16_t	adv_interval_min;
	uint16_t	adv_interval_max;
	uint16_t	adv_interval_min_eco;
	uint16_t	adv_interval_max_eco;
	uint16_t	scan_interval;
	uint16_t	scan_window;
	/* Burst duration (BLE window units) for eco-mode scanning. */
	uint16_t	eco_scan_window;
	/* Burst period in seconds, not BLE units: exceeds the ~10.24 s max
	 * of the native scan-interval field, so eco scanning is periodic
	 * application-triggered bursts rather than a single scan parameter.
	 */
	uint16_t	eco_scan_period_s;
	uint8_t		mode;
};

static struct radio_params params_radio;
static struct radio_params command_old_params_radio;
static bool command_batch_active;
/* radio_apply_mode_locked() ran while a central was connected: the restart
 * after the link applies the whole mode (radio_recycled()).
 */
static bool mode_changed_while_connected;
static bool eco_override_active;
static bool eco_scan_burst_active;
/* Tracks the mode radio_apply_mode_locked() last actually applied, so eco
 * session logging (eco_log_enter/leave) fires only on real transitions,
 * regardless of which of the two triggers (manual command or motion
 * override) caused it, and regardless of how many times the function is
 * called for unrelated parameter changes while the mode itself is unchanged.
 */
static uint8_t last_applied_mode = HIGH_ACTIVITY;

static struct bt_le_scan_param scan_params;
static struct bt_le_adv_param adv_params;
static bool advertising_initialized;
/* The last advertising start succeeded (S2 watchdog check). A connection
 * stops advertising without clearing it; a failed (re)start clears it. */
static atomic_t advertising_ok;
/* Scan start/stop failure; advertised as RADIO_STATUS_SCAN_ERROR. */
static bool scan_runtime_fault;

enum target_action {
    ACTION_NONE = 0,
    ACTION_DSA,
    ACTION_DST,
    ACTION_DSL,
};

struct target_device {
    const char *name;
    enum target_action action;
};

static const struct target_device target_devices[] = {
    { .name = "DSA",    .action = ACTION_DSA },
    { .name = "DST", 	.action = ACTION_DST },
    { .name = "DSL", 	.action = ACTION_DSL },
};
struct parsed_advertisement {
	enum target_action action;
	bool name_found;
	bool manufacturer_found;
	uint8_t manufacturer_len;
	uint8_t manufacturer_data[ADV_DATA_MAX_LEN];
};

static void radio_status_update_handler(struct k_work *work);
static void eco_scan_handler(struct k_work *work);
static void scan_cb(const bt_addr_le_t *addr, int8_t rssi, uint8_t adv_type,
		    struct net_buf_simple *buf);
static void radio_status_set_local(uint8_t mask, bool active);
static void radio_update_scan_status(void);
static void adv_prepare_status_data(void);
static int adv_update_locked(void);
static bool adv_interval_valid(uint16_t interval);
static bool scan_interval_valid(uint16_t interval);
static int adv_ms_to_units(uint16_t milliseconds, uint16_t *units);
static int scan_ms_to_units(uint16_t milliseconds, uint16_t *units);
static bool radio_params_equal(const struct radio_params *a,
			       const struct radio_params *b);

static K_WORK_DEFINE(radio_status_update_work, radio_status_update_handler);
static K_WORK_DELAYABLE_DEFINE(eco_scan_work, eco_scan_handler);
static K_MUTEX_DEFINE(radio_operation_lock);

static uint8_t radio_apply_mode_locked(uint8_t mode);
static int radio_params_validate(const struct radio_params *params);

BUILD_ASSERT(CONFIG_DSA_ECO_SCAN_INTERVAL_MS % 1000 == 0,
	     "Eco scan burst period must use whole seconds");

static void radio_params_defaults(struct radio_params *p)
{
	p->adv_interval_min 		= CONNECTABLE_ADV_INTERVAL_MIN;
	p->adv_interval_max 		= CONNECTABLE_ADV_INTERVAL_MAX;
	p->adv_interval_min_eco 	= CONNECTABLE_ADV_INTERVAL_MIN_ECO;
	p->adv_interval_max_eco 	= CONNECTABLE_ADV_INTERVAL_MAX_ECO;
	p->scan_interval 		= (uint16_t)SCAN_INTERVAL;
	p->scan_window 			= (uint16_t)SCAN_WINDOW;
	p->eco_scan_window 		= (uint16_t)ECO_SCAN_WINDOW;
	p->eco_scan_period_s 		= CONFIG_DSA_ECO_SCAN_INTERVAL_MS / 1000;
	p->mode =
		IS_ENABLED(CONFIG_DSA_RADIO_DEFAULT_HIGH_ACTIVITY) ?
			HIGH_ACTIVITY : ECO_ACTIVITY;
}

void set_radio_params_init(void)
{
	radio_params_defaults(&params_radio);
}

static bool parse_advertisement_cb(struct bt_data *data, void *user_data)
{
	struct parsed_advertisement *parsed = user_data;

	if (data->type == BT_DATA_NAME_COMPLETE ||
	    data->type == BT_DATA_NAME_SHORTENED) {
		for (size_t i = 0; i < ARRAY_SIZE(target_devices); i++) {
			const char *target_name = target_devices[i].name;

			if (data->data_len == strlen(target_name) &&
			    memcmp(data->data, target_name, data->data_len) == 0) {
				parsed->name_found = true;
				parsed->action = target_devices[i].action;
				break;
			}
		}
	} else if (data->type == BT_DATA_MANUFACTURER_DATA) {
		parsed->manufacturer_len =
			MIN(data->data_len,
			    (uint8_t)sizeof(parsed->manufacturer_data));
		memcpy(parsed->manufacturer_data, data->data,
		       parsed->manufacturer_len);
		parsed->manufacturer_found = parsed->manufacturer_len > 0;

		if (parsed->manufacturer_len < data->data_len) {
			printk("Manufacturer data truncated from %u to %u bytes\n",
			       data->data_len, parsed->manufacturer_len);
		}
	}

	return true;
}

void radio_command_begin(void)
{
	command_old_params_radio = params_radio;
	command_batch_active = true;
}

/* One radio parameter into p: 0, -EINVAL (value) or -ENOENT (unknown;
 * P_RADIO_RESET_PARAMS is not a value and is handled by the caller).
 */
static int radio_param_set_value(struct radio_params *p, uint8_t parameter,
				 uint16_t value)
{
	uint16_t converted;

	switch (parameter) {
	case P_ADV_INTERVAL_MS:
		if (adv_ms_to_units(value, &converted)) {
			return -EINVAL;
		}
		p->adv_interval_min = converted;
		p->adv_interval_max = converted;
		return 0;
	case P_ADV_INTERVAL_ECO_MS:
		if (adv_ms_to_units(value, &converted)) {
			return -EINVAL;
		}
		p->adv_interval_min_eco = converted;
		p->adv_interval_max_eco = converted;
		return 0;
	case P_SCAN_INTERVAL_MS:
		if (scan_ms_to_units(value, &converted)) {
			return -EINVAL;
		}
		p->scan_interval = converted;
		return 0;
	case P_ECO_SCAN_PERIOD_S:
		if (value == 0U) {
			return -EINVAL;
		}
		p->eco_scan_period_s = value;
		return 0;
	case P_SCAN_WINDOW_MS:
		if (scan_ms_to_units(value, &converted)) {
			return -EINVAL;
		}
		p->scan_window = converted;
		return 0;
	case P_ECO_SCAN_WINDOW_MS:
		if (scan_ms_to_units(value, &converted)) {
			return -EINVAL;
		}
		p->eco_scan_window = converted;
		return 0;
	case P_SET_RAD_ACTIVE:
		if (value > 1U) {
			return -EINVAL;
		}
		p->mode = value ? HIGH_ACTIVITY : ECO_ACTIVITY;
		return 0;
	default:
		return -ENOENT;
	}
}

static void radio_apply_command(uint8_t parameter, uint16_t value)
{
	int err;

	if (parameter == P_RADIO_RESET_PARAMS) {
		set_radio_params_init();
		return;
	}
	err = radio_param_set_value(&params_radio, parameter, value);
	if (err == -ENOENT) {
		printk("Unknown radio parameter 0x%02x value %u\n", parameter, value);
	} else if (err) {
		printk("Rejecting invalid radio parameter 0x%02x value %u\n",
		       parameter, value);
	}
}

/* Applies advertising + scanning for the given mode (HIGH_ACTIVITY or
 * ECO_ACTIVITY) and returns BLE_UPDATE_*_ERROR bits. Caller must hold
 * radio_operation_lock. Used by both the manually-persisted radio mode
 * (P_SET_RAD_ACTIVE) and motion.c's temporary, non-persisted override, so
 * the two never diverge in how "eco" is actually implemented: everything
 * eco mode does (eco session log, status LED off, eco bit in the network
 * status, scan bursts) is switched here, on a real change of the applied
 * mode, whichever trigger caused it.
 *
 * Advertising keeps a normal, continuous parameter set in both modes.
 * Scanning differs: HIGH_ACTIVITY scans continuously; ECO_ACTIVITY scans in
 * short periodic bursts (eco_scan_handler), since CONFIG_DSA_ECO_SCAN_INTERVAL_MS
 * exceeds what the BLE scan-interval field can express (max ~10.24 s).
 */
static uint8_t radio_apply_mode_locked(uint8_t mode)
{
	int err;
	bool connected;
	uint8_t errors = 0;

	if (mode != last_applied_mode) {
		if (mode == ECO_ACTIVITY) {
			eco_log_enter();
			led_suspend_blinking();
			device_set_network_status_bits(ECO_MODE_MASK, ECO_MODE_MASK);
		} else {
			eco_log_leave();
			led_resume_blinking();
			device_set_network_status_bits(ECO_MODE_MASK, 0);
		}
		last_applied_mode = mode;
	}

	k_work_cancel_delayable(&eco_scan_work);
	err = bt_le_scan_stop();
	if (err && err != -EALREADY) {
		printk("Scan stop before mode change failed (err %d)\n", err);
		scan_runtime_fault = true;
		radio_update_scan_status();
		errors |= BLE_UPDATE_SCAN_ERROR;
	}
	eco_scan_burst_active = false;

	/* While a central is connected (a parameter set over a command
	 * connection, Q17, or the motion override during a readout) the
	 * beacon does not advertise and cannot start connectable advertising
	 * (one connection at most): only adv_params change, and
	 * radio_recycled() starts advertising with them after the link.
	 */
	connected = nus_is_connected();
	mode_changed_while_connected = connected;
	if (!connected) {
		err = bt_le_adv_stop();
		if (err && err != -EALREADY) {
			printk("Advertising stop before mode change failed (err %d)\n", err);
			errors |= BLE_UPDATE_ADV_ERROR;
		}
	}

	if (mode == ECO_ACTIVITY) {
		adv_params.interval_min = params_radio.adv_interval_min_eco;
		adv_params.interval_max = params_radio.adv_interval_max_eco;
	} else {
		adv_params.interval_min = params_radio.adv_interval_min;
		adv_params.interval_max = params_radio.adv_interval_max;
	}

	if (!connected) {
		err = bt_le_adv_start(&adv_params, ad, ARRAY_SIZE(ad), NULL, 0);
		if (err && err != -EALREADY) {
			printk("Advertising start failed (err %d)\n", err);
			errors |= BLE_UPDATE_ADV_ERROR;
		}
		atomic_set(&advertising_ok, (err == 0 || err == -EALREADY) ? 1 : 0);
	}

	scan_params.type = BT_LE_SCAN_TYPE_PASSIVE;
	scan_params.options = BT_LE_SCAN_OPT_NONE;

	if (mode == ECO_ACTIVITY) {
		scan_params.interval = params_radio.eco_scan_window;
		scan_params.window = params_radio.eco_scan_window;
		/* The scan error bit is kept until the first burst
		 * (immediately) shows whether scanning works.
		 */
		k_work_reschedule(&eco_scan_work, K_NO_WAIT);
	} else {
		scan_params.interval = params_radio.scan_interval;
		scan_params.window = params_radio.scan_window;
		err = bt_le_scan_start(&scan_params, scan_cb);
		if (err && err != -EALREADY) {
			printk("Scan start failed (err %d)\n", err);
			scan_runtime_fault = true;
			errors |= BLE_UPDATE_SCAN_ERROR;
		} else {
			scan_runtime_fault = false;
		}
		radio_update_scan_status();
	}

	if (!(errors & BLE_UPDATE_ADV_ERROR)) {
		err = adv_update_locked();
		if (err) {
			errors |= BLE_UPDATE_STATUS_ERROR;
		}
	}

	return errors;
}

void radio_command_commit(void)
{
	uint8_t update_errors;
	int err;
	uint8_t effective_mode;

	if (!command_batch_active) {
		return;
	}
	command_batch_active = false;

	if (!radio_params_equal(&command_old_params_radio, &params_radio)) {
		err = radio_params_validate(&params_radio);
		if (err) {
			printk("Rejecting invalid radio parameters (err %d)\n", err);
			params_radio = command_old_params_radio;
			return;
		}

		k_mutex_lock(&radio_operation_lock, K_FOREVER);
		effective_mode = eco_override_active ? ECO_ACTIVITY : params_radio.mode;
		update_errors = radio_apply_mode_locked(effective_mode);
		k_mutex_unlock(&radio_operation_lock);

		if (update_errors & (BLE_UPDATE_ADV_ERROR | BLE_UPDATE_SCAN_ERROR)) {
			printk("Radio parameter update had error flags 0x%02x, restoring old parameters\n",
			       update_errors);

			params_radio = command_old_params_radio;
			k_mutex_lock(&radio_operation_lock, K_FOREVER);
			effective_mode = eco_override_active ? ECO_ACTIVITY : params_radio.mode;
			update_errors = radio_apply_mode_locked(effective_mode);
			k_mutex_unlock(&radio_operation_lock);
			if (update_errors & BLE_UPDATE_ADV_ERROR) {
				printk("Failed to restore advertising parameters, not saving radio parameters\n");
			} else if (update_errors & BLE_UPDATE_SCAN_ERROR) {
				printk("Failed to restore scan parameters, not saving radio parameters\n");
			}
			return;
		}
		if (update_errors & BLE_UPDATE_STATUS_ERROR) {
			printk("Radio status advertising data update failed, keeping accepted parameters\n");
		}

		err = radio_params_save();
		if (err) {
			printk("Failed to save radio parameters (err %d)\n", err);
		}
	}
}

/* Scanning while inactive is duty-cycled in software: eco_scan_period_s
 * (5 minutes by default) is far beyond what the BLE scan-interval field can
 * express (max ~10.24 s), so this alternates short scan bursts with the
 * radio off in between rather than setting a single scan parameter.
 *
 * Runs for eco mode from either trigger (P_SET_RAD_ACTIVE = 0 or the motion
 * override): it checks the mode radio_apply_mode_locked() last applied, not
 * the trigger. A handler already waiting for the lock when the mode changes
 * back to HIGH_ACTIVITY therefore returns without touching the continuous
 * scan. Burst start/stop failures set the scan error bit like the
 * continuous scan does; the next successful burst start clears it.
 */
static void eco_scan_handler(struct k_work *work)
{
	int err;

	ARG_UNUSED(work);

	k_mutex_lock(&radio_operation_lock, K_FOREVER);
	if (last_applied_mode != ECO_ACTIVITY) {
		k_mutex_unlock(&radio_operation_lock);
		return;
	}

	if (eco_scan_burst_active) {
		err = bt_le_scan_stop();
		if (err && err != -EALREADY) {
			printk("Energy-conservation scan burst stop failed (err %d)\n", err);
			scan_runtime_fault = true;
			radio_update_scan_status();
		}
		eco_scan_burst_active = false;
		k_work_reschedule(&eco_scan_work,
				  K_SECONDS(params_radio.eco_scan_period_s));
	} else {
		err = bt_le_scan_start(&scan_params, scan_cb);
		if (err && err != -EALREADY) {
			printk("Energy-conservation scan burst start failed (err %d)\n", err);
			scan_runtime_fault = true;
		} else {
			scan_runtime_fault = false;
		}
		radio_update_scan_status();
		eco_scan_burst_active = true;
		/* Convert the BLE-unit burst window back to milliseconds
		 * (inverse of scan_ms_to_units's ms*8/5) for the wall-clock
		 * delay before ending the burst.
		 */
		k_work_reschedule(&eco_scan_work,
				  K_MSEC(((uint32_t)params_radio.eco_scan_window * 5U) / 8U));
	}
	k_mutex_unlock(&radio_operation_lock);
}

bool radio_advertising_ok(void)
{
	return atomic_get(&advertising_ok) != 0;
}

void radio_set_eco_override(bool active)
{
	uint8_t update_errors;

	k_mutex_lock(&radio_operation_lock, K_FOREVER);

	if (eco_override_active == active) {
		k_mutex_unlock(&radio_operation_lock);
		return;
	}
	eco_override_active = active;

	update_errors = radio_apply_mode_locked(active ? ECO_ACTIVITY : params_radio.mode);
	if (update_errors & (BLE_UPDATE_ADV_ERROR | BLE_UPDATE_SCAN_ERROR)) {
		printk("Energy-conservation radio update had error flags 0x%02x\n",
		       update_errors);
	}

	k_mutex_unlock(&radio_operation_lock);
}

int radio_params_load(void)
{
	uint8_t stored[RADIO_PARAMS_STORED_SIZE];
	struct radio_params loaded;
	int err;

	err = param_storage_load(RADIO_PARAMS_STORAGE_KEY, stored, sizeof(stored));
	if (err == -ENOENT) {
		device_set_storage_fault(STORAGE_FAULT_RADIO_PARAMS, false);
		return err;
	}
	if (err) {
		device_set_storage_fault(STORAGE_FAULT_RADIO_PARAMS, true);
		return err;
	}

	loaded.adv_interval_min = sys_get_be16(&stored[0]);
	loaded.adv_interval_max = sys_get_be16(&stored[2]);
	loaded.adv_interval_min_eco = sys_get_be16(&stored[4]);
	loaded.adv_interval_max_eco = sys_get_be16(&stored[6]);
	loaded.scan_interval = sys_get_be16(&stored[8]);
	loaded.scan_window = sys_get_be16(&stored[10]);
	loaded.eco_scan_window = sys_get_be16(&stored[12]);
	loaded.eco_scan_period_s = sys_get_be16(&stored[14]);
	loaded.mode = stored[16];
	if (radio_params_validate(&loaded)) {
		device_set_storage_fault(STORAGE_FAULT_RADIO_PARAMS, true);
		return -EBADMSG;
	}
	params_radio = loaded;
	device_set_storage_fault(STORAGE_FAULT_RADIO_PARAMS, false);
	return 0;
}

int radio_params_save(void)
{
	uint8_t stored[RADIO_PARAMS_STORED_SIZE];

	sys_put_be16(params_radio.adv_interval_min, &stored[0]);
	sys_put_be16(params_radio.adv_interval_max, &stored[2]);
	sys_put_be16(params_radio.adv_interval_min_eco, &stored[4]);
	sys_put_be16(params_radio.adv_interval_max_eco, &stored[6]);
	sys_put_be16(params_radio.scan_interval, &stored[8]);
	sys_put_be16(params_radio.scan_window, &stored[10]);
	sys_put_be16(params_radio.eco_scan_window, &stored[12]);
	sys_put_be16(params_radio.eco_scan_period_s, &stored[14]);
	stored[16] = params_radio.mode;

	int err = param_storage_save(RADIO_PARAMS_STORAGE_KEY, stored,
				    sizeof(stored));

	device_set_storage_fault(STORAGE_FAULT_RADIO_PARAMS, err != 0);
	return err;
}

int radio_check_parameter_set(const uint8_t *triples, uint8_t count,
			      uint8_t *bad_parameter)
{
	struct radio_params trial;
	uint8_t last_radio = 0;

	radio_params_defaults(&trial);
	*bad_parameter = 0;
	for (uint8_t i = 0; i < count; i++) {
		uint8_t parameter = triples[3 * i];
		uint16_t value = sys_get_be16(&triples[3 * i + 1]);
		int err;

		for (uint8_t j = 0; j < i; j++) {
			if (triples[3 * j] == parameter) {
				*bad_parameter = parameter;
				return -EBADMSG;
			}
		}
		switch (parameter & P_BASE_MASK) {
		case P_BASE_MAIN:
			err = led_command_check(parameter, value);
			break;
		case P_BASE_NETWORK:
			err = network_command_check(parameter, value);
			break;
		case P_BASE_RADIO:
			err = radio_param_set_value(&trial, parameter, value);
			last_radio = parameter;
			break;
		case P_BASE_MOTION:
			err = motion_command_check(parameter, value);
			break;
		default:
			err = -ENOENT;
			break;
		}
		if (err) {
			*bad_parameter = parameter;
			return err;
		}
	}
	/* Values that are valid alone but not together (scan window above
	 * the scan interval).
	 */
	if (radio_params_validate(&trial)) {
		*bad_parameter = last_radio;
		return -EINVAL;
	}
	return 0;
}

/* Applies a complete parameter set (param_set.c, after
 * radio_check_parameter_set() and its MAC and version checks): every domain
 * back to its firmware defaults, then the triples, all in one command batch
 * per domain, so each domain saves once.
 */
void radio_apply_parameter_set(const uint8_t *triples, uint8_t count)
{
	led_command_begin();
	network_command_begin();
	radio_command_begin();
	motion_command_begin();

	led_apply_command(P_MAIN_RESET_PARAMS, 0);
	network_apply_command(P_NETWORK_RESET_PARAMS, 0);
	radio_apply_command(P_RADIO_RESET_PARAMS, 0);
	motion_apply_command(P_MOTION_RESET_PARAMS, 0);

	for (uint8_t i = 0; i < count; i++) {
		uint8_t parameter = triples[3 * i];
		uint16_t value = sys_get_be16(&triples[3 * i + 1]);

		printk("Parameter 0x%02x value %u\n", parameter, value);

		switch (parameter & P_BASE_MASK) {
		case P_BASE_MAIN:
			led_apply_command(parameter, value);
			break;
		case P_BASE_NETWORK:
			network_apply_command(parameter, value);
			break;
		case P_BASE_RADIO:
			radio_apply_command(parameter, value);
			break;
		case P_BASE_MOTION:
			motion_apply_command(parameter, value);
			break;
		default:
			printk("Unknown parameter base 0x%02x for parameter 0x%02x\n",
			       parameter & P_BASE_MASK, parameter);
			break;
		}
	}

	led_command_commit();
	network_command_commit();
	radio_command_commit();
	motion_command_commit();
}

/* Without the controller's accept list (the laptop's address rotates, Q10)
 * every advertiser reaches the callback; contacts count only from the known
 * beacons, as with the accept list before.
 */
static bool known_device(const bt_addr_le_t *addr)
{
	for (size_t i = 0; i < known_device_table_len; i++) {
		if (bt_addr_le_eq(addr, &known_device_table[i].addr)) {
			return true;
		}
	}
	return false;
}

static void scan_cb(const bt_addr_le_t *addr, int8_t rssi, uint8_t adv_type,
		    struct net_buf_simple *buf)
{
	struct net_buf_simple ad_temp;
	struct parsed_advertisement parsed = {
		.action = ACTION_NONE,
	};

	/* Contacts only from known beacons; parameter sets come over a
	 * command connection (Q17), not in advertisements.
	 */
	if (!known_device(addr)) {
		return;
	}

	net_buf_simple_clone(buf, &ad_temp);
	bt_data_parse(&ad_temp, parse_advertisement_cb, &parsed);

	if (parsed.name_found) {
		switch (parsed.action) {
		case ACTION_DSA:
		case ACTION_DST:
		case ACTION_DSL:
			if (parsed.manufacturer_found &&
			    parsed.manufacturer_len >= 1U) {
				network_evaluate_contact(
					parsed.manufacturer_data[0], rssi,
					parsed.action == ACTION_DSL);
			} else {
				printk("Contact advertisement has no device id\n");
			}
			break;

		default:
			break;
		}
	}
	ARG_UNUSED(adv_type);
}

static void radio_status_update_handler(struct k_work *work)
{
	ARG_UNUSED(work);

	if (adv_update()) {
		printk("Failed to advertise updated storage status\n");
	}
}

void radio_schedule_status_update(void)
{
	if (advertising_initialized) {
		k_work_submit(&radio_status_update_work);
	}
}

static int radio_params_validate(const struct radio_params *params)
{
	if (params->mode != HIGH_ACTIVITY && params->mode != ECO_ACTIVITY) {
		return -EINVAL;
	}

	if (params->adv_interval_min == 0 ||
	    params->adv_interval_max == 0 ||
	    params->adv_interval_min_eco == 0 ||
	    params->adv_interval_max_eco == 0 ||
	    params->scan_interval == 0 ||
	    params->scan_window == 0 ||
	    params->eco_scan_window == 0 ||
	    params->eco_scan_period_s == 0) {
		return -EINVAL;
	}

	if (params->adv_interval_min > params->adv_interval_max ||
	    params->adv_interval_min_eco > params->adv_interval_max_eco) {
		return -EINVAL;
	}

	if (!adv_interval_valid(params->adv_interval_min) ||
	    !adv_interval_valid(params->adv_interval_max) ||
	    !adv_interval_valid(params->adv_interval_min_eco) ||
	    !adv_interval_valid(params->adv_interval_max_eco)) {
		return -EINVAL;
	}

	if (!scan_interval_valid(params->scan_interval) ||
	    !scan_interval_valid(params->scan_window) ||
	    !scan_interval_valid(params->eco_scan_window)) {
		return -EINVAL;
	}

	if (params->scan_window > params->scan_interval) {
		return -EINVAL;
	}

	return 0;
}

static bool radio_params_equal(const struct radio_params *a,
			       const struct radio_params *b)
{
	return a->adv_interval_min == b->adv_interval_min &&
	       a->adv_interval_max == b->adv_interval_max &&
	       a->adv_interval_min_eco == b->adv_interval_min_eco &&
	       a->adv_interval_max_eco == b->adv_interval_max_eco &&
	       a->scan_interval == b->scan_interval &&
	       a->scan_window == b->scan_window &&
	       a->eco_scan_window == b->eco_scan_window &&
	       a->eco_scan_period_s == b->eco_scan_period_s &&
	       a->mode == b->mode;
}

static bool adv_interval_valid(uint16_t interval)
{
	return interval >= BT_LE_ADV_INTERVAL_MIN &&
	       interval <= BT_LE_ADV_INTERVAL_MAX;
}

static bool scan_interval_valid(uint16_t interval)
{
	return interval >= SCAN_INTERVAL_MIN_UNITS &&
	       interval <= SCAN_INTERVAL_MAX_UNITS;
}

static int adv_ms_to_units(uint16_t milliseconds, uint16_t *units)
{
	uint32_t converted;

	if (!units) {
		return -EINVAL;
	}

	converted = ((uint32_t)milliseconds * 8U) / 5U;
	if (converted > UINT16_MAX ||
	    !adv_interval_valid((uint16_t)converted)) {
		return -EINVAL;
	}

	*units = (uint16_t)converted;
	return 0;
}

static int scan_ms_to_units(uint16_t milliseconds, uint16_t *units)
{
	uint32_t converted;

	if (!units) {
		return -EINVAL;
	}

	converted = ((uint32_t)milliseconds * 8U) / 5U;
	if (converted > UINT16_MAX ||
	    !scan_interval_valid((uint16_t)converted)) {
		return -EINVAL;
	}

	*units = (uint16_t)converted;
	return 0;
}

void adv_init(void)
{
	adv_params.id = 0U;
	adv_params.sid = 0U;
	adv_params.secondary_max_skip = 0U;
	adv_params.options = BT_LE_ADV_OPT_CONN | BT_LE_ADV_OPT_USE_IDENTITY;
	mfg_data[ADV_POS_ID] = get_device_id();
	adv_prepare_status_data();
	advertising_initialized = true;
}

static int adv_update_locked(void)
{
	int err;
	uint8_t old_mfg_data[sizeof(mfg_data)];

	memcpy(old_mfg_data, mfg_data, sizeof(mfg_data));

	adv_prepare_status_data();

	if (nus_is_connected()) {
		return 0;
	}

	err = bt_le_adv_update_data(ad, ARRAY_SIZE(ad), NULL, 0);
	if (err) {
		memcpy(mfg_data, old_mfg_data, sizeof(mfg_data));
		printk("Advertising data update failed (err %d)\n", err);
		return err;
	}

	return 0;
}

int adv_update(void)
{
	int err;

	k_mutex_lock(&radio_operation_lock, K_FOREVER);
	err = adv_update_locked();
	k_mutex_unlock(&radio_operation_lock);
	return err;
}

static void radio_status_set_local(uint8_t mask, bool active)
{
	device_set_radio_status_bit(mask, active);
}

static void radio_update_scan_status(void)
{
	radio_status_set_local(RADIO_STATUS_SCAN_ERROR, scan_runtime_fault);
}

static void adv_prepare_status_data(void)
{
	mfg_data[ADV_POS_RADIO_STATUS] = device_get_radio_status();
	mfg_data[ADV_POS_NETWORK_STATUS] = device_get_network_status();
	mfg_data[ADV_POS_PARAM_VERSION] = param_set_version();
}

int radio_init(void)
{
  	int err;
	int load_err;

	err = bt_enable(NULL);
	if (err) {
		printk("Bluetooth init failed (err %d)\n", err);
		return err;
	}

	printk("Bluetooth initialized\n");

	err = nus_service_init();
	if (err) {
		printk("NUS init failed (err %d), continuing without NUS\n", err);
		radio_status_set_local(RADIO_STATUS_NUS_ERROR, true);
	} else {
		radio_status_set_local(RADIO_STATUS_NUS_ERROR, false);
		printk("NUS initialized\n");
	}
	set_radio_params_init();
	load_err = radio_params_load();
	if (load_err == -ENOENT) {
		printk("No stored radio parameters, using defaults\n");
	} else if (load_err) {
		printk("Failed to load radio parameters (err %d), using defaults\n", load_err);
	} else {
		err = radio_params_validate(&params_radio);
		if (err) {
			printk("Stored radio parameters invalid (err %d), using defaults\n", err);
			set_radio_params_init();
		}
	}
	param_set_init();
	radio_update_scan_status();
	adv_init();
	return 0;
}

/* Advertising is required; scan failures are degraded mode, tolerated and
 * exposed through the radio status byte.
 */
int radio_start(void)
{
	uint8_t update_errors;

	k_mutex_lock(&radio_operation_lock, K_FOREVER);
	update_errors = radio_apply_mode_locked(params_radio.mode);
	k_mutex_unlock(&radio_operation_lock);

	if (update_errors & BLE_UPDATE_ADV_ERROR) {
		printk("Advertising failed to start\n");
		return -EIO;
	}
	if (update_errors & BLE_UPDATE_SCAN_ERROR) {
		printk("Starting scanning failed, entering advertising-only degraded mode\n");
	}
	return 0;
}


static void radio_disconnected(struct bt_conn *conn, uint8_t reason)
{
	ARG_UNUSED(conn);

	printk("Connection disconnected, advertising restart waits for recycled callback (reason 0x%02x)\n",
	       reason);
}

static void radio_recycled(void)
{
	int err;
	uint8_t update_errors;

	printk("Connection object recycled, restarting advertising\n");
	k_mutex_lock(&radio_operation_lock, K_FOREVER);
	if (mode_changed_while_connected) {
		/* The mode changed during the link (Q17): scanning may have been
		 * started while connected, and advertising does not start
		 * alongside it then (bench 2026-11-30: err -13). Apply the
		 * whole mode as at boot: advertising first, then scanning.
		 */
		update_errors = radio_apply_mode_locked(
			eco_override_active ? ECO_ACTIVITY : params_radio.mode);
		err = (update_errors & BLE_UPDATE_ADV_ERROR) ? -EIO : 0;
	} else {
		err = bt_le_adv_start(&adv_params, ad, ARRAY_SIZE(ad), NULL, 0);
		atomic_set(&advertising_ok, (err == 0 || err == -EALREADY) ? 1 : 0);
	}
	k_mutex_unlock(&radio_operation_lock);
	if (err) {
		printk("Advertising failed to restart (err %d)\n", err);
	} else {
		printk("Advertising restarted\n");
	}
}

BT_CONN_CB_DEFINE(radio_conn_callbacks) = {
	.disconnected = radio_disconnected,
	.recycled = radio_recycled,
};
