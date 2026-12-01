/*
 * C9 - radio.c: advertisement content, the scan without accept list
 * (contacts only from known beacons), the parameter-set path through
 * param_set.c -> radio_check_parameter_set / radio_apply_parameter_set ->
 * domain routing (Q10 content, Q17 transport; challenge, signing, versions
 * and result codes in C12), radio parameter validation and persistence,
 * and eco-mode scanning. Advertising reports are injected via
 * the scan callback captured by the Bluetooth shim; led/network/motion/eco
 * log/nus are recording fakes. See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/crc.h>

#include "common_include.h"
#include "device.h"
#include "fake_peers.h"
#include "fake_settings.h"
#include "minitest.h"
#include "param_set.h"
#include "param_set_helper.h"
#include "radio.h"
#include "radio_ids.h"

#define OWN_ID 254
#define ADV_MIN_UNITS 144	/* 90 ms */
#define ADV_MAX_UNITS 192	/* 120 ms */
#define SCAN_INTERVAL_UNITS 11200 /* 7000 ms */
#define SCAN_WINDOW_UNITS 192	/* 120 ms */
#define ECO_WINDOW_UNITS 160	/* 100 ms */
#define ECO_PERIOD_S (CONFIG_DSA_ECO_SCAN_INTERVAL_MS / 1000)

static const bt_addr_le_t own_addr = {
	.type = BT_ADDR_LE_RANDOM,
	.a = { .val = { 0xB1, 0x7D, 0x76, 0x1a, 0x92, 0xd1 } }, /* id 254 */
};
static const bt_addr_le_t peer_addr = {
	.type = BT_ADDR_LE_RANDOM,
	.a = { .val = { 0x97, 0x57, 0xAF, 0xEF, 0xE9, 0xF7 } },
};
/* Not a known beacon: e.g. the laptop's rotating address. */
static const bt_addr_le_t laptop_addr = {
	.type = BT_ADDR_LE_RANDOM,
	.a = { .val = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66 } },
};

static void reset_all(void)
{
	shim_bt_reset();
	shim_bt.identity = own_addr;
	fake_settings_reset();
	fake_peers_reset();
	shim_work_reset();
	shim_set_uptime_ms(0);
	shim_log_clear();
	device_set_radio_status(0);
	device_set_network_status(0);
	device_set_storage_fault(0xFFFFFFFFU, false);
}

static void boot(void)
{
	MT_ASSERT_EQ(0, radio_init());
	MT_ASSERT_EQ(0, radio_start());
	shim_run_ready_work();
}

static uint8_t next_version;

static void setup(void)
{
	reset_all();
	next_version = 0;
}

static void deliver(const char *name, const uint8_t *mfg, uint8_t mfg_len, int8_t rssi)
{
	uint8_t ad[64];
	uint16_t len = shim_bt_build_adv(ad, sizeof(ad), name, mfg, mfg_len);

	MT_ASSERT(len > 0);
	MT_ASSERT(shim_bt_deliver_adv(&peer_addr, rssi, ad, len));
}

/* A parameter set with one parameter, as the laptop station sends it:
 * every parameter at its default except this one. Each call is the next
 * version, so the beacon accepts it.
 */
static void send_set(uint8_t parameter, uint16_t value)
{
	struct ps_triple triple = { parameter, value };

	ps_results_reset();
	ps_deliver(++next_version, 'A', &triple, 1);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, ps_results);
}

/* A set without parameters: everything back to the firmware defaults. */
static void send_empty_set(void)
{
	ps_deliver(++next_version, 'A', NULL, 0);
	shim_run_ready_work();
}

static bool radio_saved(void)
{
	return fake_settings_has("dsa/radio2");
}

static void put_radio_record(const uint8_t stored[17])
{
	uint8_t rec[12 + 17];

	sys_put_be32(0x44534150U, &rec[0]);
	sys_put_be16(1U, &rec[4]);
	sys_put_be16(17U, &rec[6]);
	sys_put_be32(crc32_ieee(stored, 17), &rec[8]);
	memcpy(&rec[12], stored, 17);
	fake_settings_put_raw("dsa/radio2", rec, sizeof(rec));
}

/* ---- startup / advertising --------------------------------------------- */

MT_TEST(c9_scan_takes_every_advertiser_without_accept_list)
{
	boot();
	MT_ASSERT_EQ(0, shim_bt.accept_list_adds);
	MT_ASSERT(!(shim_bt.scan_param.options & BT_LE_SCAN_OPT_FILTER_ACCEPT_LIST));
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SCAN_ERROR));
}

MT_TEST(c9_advertisement_carries_name_id_and_status_bytes)
{
	device_set_network_status(0x35);
	boot();
	MT_ASSERT_EQ(3, shim_bt.adv_name_len);
	MT_ASSERT_MEM_EQ("DSA", shim_bt.adv_name, 3);
	MT_ASSERT_EQ(4, shim_bt.adv_mfg_len);
	MT_ASSERT_EQ(OWN_ID, shim_bt.adv_mfg[ADV_POS_ID]);
	MT_ASSERT_EQ(device_get_radio_status(), shim_bt.adv_mfg[ADV_POS_RADIO_STATUS]);
	MT_ASSERT_EQ(0x35, shim_bt.adv_mfg[ADV_POS_NETWORK_STATUS]);
	MT_ASSERT_EQ(0, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
}

MT_TEST(c9_default_radio_timing_is_applied)
{
	boot();
	MT_ASSERT_EQ(ADV_MIN_UNITS, shim_bt.adv_param.interval_min);
	MT_ASSERT_EQ(ADV_MAX_UNITS, shim_bt.adv_param.interval_max);
	MT_ASSERT(shim_bt.adv_param.options & BT_LE_ADV_OPT_CONN);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(SCAN_INTERVAL_UNITS, shim_bt.scan_param.interval);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
	MT_ASSERT_EQ(BT_LE_SCAN_TYPE_PASSIVE, shim_bt.scan_param.type);
	MT_ASSERT(!(shim_bt.scan_param.options & BT_LE_SCAN_OPT_FILTER_ACCEPT_LIST));
}

MT_TEST(c9_start_fails_when_advertising_fails)
{
	MT_ASSERT_EQ(0, radio_init());
	shim_bt.adv_start_err = -EIO;
	MT_ASSERT_EQ(-EIO, radio_start());
}

MT_TEST(c9_scan_failure_is_degraded_mode)
{
	MT_ASSERT_EQ(0, radio_init());
	shim_bt.scan_start_err = -EIO;
	MT_ASSERT_EQ(0, radio_start());
	MT_ASSERT(shim_bt.advertising);
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SCAN_ERROR);
}

MT_TEST(c9_nus_init_failure_sets_nus_error_bit)
{
	fake_peers.nus_init_err = -EIO;
	boot();
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_NUS_ERROR);
}

MT_TEST(c9_status_change_updates_advertised_bytes)
{
	boot();
	device_set_storage_fault(STORAGE_FAULT_CONTACT_WRITE, true);
	shim_run_ready_work();
	MT_ASSERT(shim_bt.adv_mfg[ADV_POS_RADIO_STATUS] & STORAGE_STATUS_STORAGE_ERROR);
}

MT_TEST(c9_status_update_skipped_while_nus_connected)
{
	int before;

	boot();
	before = shim_bt.adv_update_calls;
	fake_peers.nus_connected = true;
	MT_ASSERT_EQ(0, adv_update());
	MT_ASSERT_EQ(before, shim_bt.adv_update_calls);
}

/* ---- contacts ---------------------------------------------------------- */

MT_TEST(c9_dsa_dst_dsl_advertisements_are_contacts)
{
	uint8_t mfg[3] = { 7, 0, 0 };

	boot();
	deliver("DSA", mfg, 3, -61);
	deliver("DST", mfg, 3, -62);
	deliver("DSL", mfg, 3, -63);
	MT_ASSERT_EQ(3, fake_peers.contact_count);
	MT_ASSERT_EQ(7, fake_peers.contacts[0].id);
	MT_ASSERT_EQ(-61, fake_peers.contacts[0].rssi);
	MT_ASSERT(!fake_peers.contacts[0].is_location_tag);
	MT_ASSERT(!fake_peers.contacts[1].is_location_tag);
	MT_ASSERT(fake_peers.contacts[2].is_location_tag);
}

MT_TEST(c9_other_names_and_missing_id_are_ignored)
{
	uint8_t mfg[3] = { 7, 0, 0 };

	boot();
	deliver("DSB", mfg, 3, -50);
	deliver("DSAX", mfg, 3, -50);
	deliver("DS", mfg, 3, -50);
	deliver("DSA", NULL, 0, -50);
	MT_ASSERT_EQ(0, fake_peers.contact_count);
}

MT_TEST(c9_contacts_only_from_known_beacons)
{
	uint8_t mfg[3] = { 7, 0, 0 };
	uint8_t ad[32];
	uint16_t len = shim_bt_build_adv(ad, sizeof(ad), "DSA", mfg, 3);

	boot();
	MT_ASSERT(shim_bt_deliver_adv(&laptop_addr, -50, ad, len));
	MT_ASSERT_EQ(0, fake_peers.contact_count);
	MT_ASSERT(shim_bt_deliver_adv(&peer_addr, -50, ad, len));
	MT_ASSERT_EQ(1, fake_peers.contact_count);
}

MT_TEST(c9_four_byte_beacon_advertisement_is_a_contact)
{
	uint8_t mfg[4] = { 7, 0, 0, 3 }; /* with a parameter version (Q10) */

	boot();
	deliver("DSA", mfg, 4, -55);
	MT_ASSERT_EQ(1, fake_peers.contact_count);
	MT_ASSERT_EQ(7, fake_peers.contacts[0].id);
}

MT_TEST(c9_malformed_ad_structures_do_not_crash)
{
	const uint8_t overlong[] = { 0x10, BT_DATA_NAME_COMPLETE, 'D', 'S', 'A' };
	const uint8_t zero_len[] = { 0x00, 0xff, 1, 2 };

	boot();
	MT_ASSERT(shim_bt_deliver_adv(&peer_addr, -50, overlong, sizeof(overlong)));
	MT_ASSERT(shim_bt_deliver_adv(&peer_addr, -50, zero_len, sizeof(zero_len)));
	MT_ASSERT_EQ(0, fake_peers.contact_count);
}

/* ---- parameter-set path ------------------------------------------------ */

MT_TEST(c9_set_resets_every_domain_then_routes_by_parameter_base)
{
	const struct ps_triple triples[] = {
		{ P_MAIN_LED_ACTIVE, 1 },
		{ P_RSSI_NETWORK, 70 },
		{ P_MOTION_INACTIVITY_TIMEOUT_S, 600 },
	};

	boot();
	ps_deliver(1, 'A', triples, 3);
	shim_run_ready_work();
	MT_ASSERT_EQ(2, fake_peers.led_cmd_count);
	MT_ASSERT_EQ(P_MAIN_RESET_PARAMS, fake_peers.led_cmds[0].parameter);
	MT_ASSERT_EQ(P_MAIN_LED_ACTIVE, fake_peers.led_cmds[1].parameter);
	MT_ASSERT_EQ(1, fake_peers.led_cmds[1].value);
	MT_ASSERT_EQ(2, fake_peers.network_cmd_count);
	MT_ASSERT_EQ(P_NETWORK_RESET_PARAMS, fake_peers.network_cmds[0].parameter);
	MT_ASSERT_EQ(70, fake_peers.network_cmds[1].value);
	MT_ASSERT_EQ(2, fake_peers.motion_cmd_count);
	MT_ASSERT_EQ(P_MOTION_RESET_PARAMS, fake_peers.motion_cmds[0].parameter);
	MT_ASSERT_EQ(600, fake_peers.motion_cmds[1].value);
	MT_ASSERT_EQ(1, fake_peers.led_begin);
	MT_ASSERT_EQ(1, fake_peers.led_commit);
	MT_ASSERT_EQ(1, fake_peers.network_commit);
	MT_ASSERT_EQ(1, fake_peers.motion_commit);
}

MT_TEST(c9_empty_set_resets_every_domain)
{
	boot();
	send_empty_set();
	MT_ASSERT_EQ(1, fake_peers.led_cmd_count);
	MT_ASSERT_EQ(P_MAIN_RESET_PARAMS, fake_peers.led_cmds[0].parameter);
	MT_ASSERT_EQ(1, fake_peers.network_cmd_count);
	MT_ASSERT_EQ(1, fake_peers.motion_cmd_count);
	MT_ASSERT_EQ(1, param_set_version());
}

MT_TEST(c9_set_with_partial_triple_is_rejected)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN + 3];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 1, 'A', &triple, 1);
	set[len] = 0; /* one byte more: not a whole number of triples */
	ps_results_reset();
	MT_ASSERT_EQ(0, ps_submit_raw(set, len + 1));
	shim_run_ready_work();
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, ps_result[0]);
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c9_unknown_parameter_base_rejects_the_set)
{
	const struct ps_triple triples[] = { { 0x40, 1 }, { P_RSSI_NETWORK, 70 } };

	boot();
	ps_results_reset();
	ps_deliver(1, 'A', triples, 2);
	shim_run_ready_work();
	MT_ASSERT_EQ(PARAM_RESULT_UNKNOWN_PARAMETER, ps_result[0]);
	MT_ASSERT_EQ(0x40, ps_result[2]);
	MT_ASSERT_EQ(0, fake_peers.led_begin);
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c9_set_in_an_advertisement_is_ignored)
{
	/* The Q10 format on the air: a set reaches the beacon only over a
	 * command connection now (Q17).
	 */
	uint8_t mfg[] = { 0xff, 0xff, 0xc1, 0x05, 0x41, 0x64, 0x00, 0x46,
			  0x92, 0x57, 0xf5, 0x06, 0x91, 0x9f };
	uint8_t ad[40];
	uint16_t len = shim_bt_build_adv(ad, sizeof(ad), NULL, mfg, sizeof(mfg));

	boot();
	MT_ASSERT(shim_bt_deliver_adv(&laptop_addr, -40, ad, len));
	shim_run_ready_work();
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c9_dsz_command_is_ignored)
{
	uint8_t mfg[] = { OWN_ID, P_RSSI_NETWORK, 0, 70 };
	uint8_t ad[32];
	uint16_t len = shim_bt_build_adv(ad, sizeof(ad), "DSZ", mfg, sizeof(mfg));

	boot();
	MT_ASSERT(shim_bt_deliver_adv(&laptop_addr, -40, ad, len));
	MT_ASSERT(shim_bt_deliver_adv(&peer_addr, -40, ad, len));
	shim_run_ready_work();
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT_EQ(0, fake_peers.contact_count);
}

MT_TEST(c9_version_is_advertised)
{
	boot();
	send_set(P_RSSI_NETWORK, 70);
	send_set(P_RSSI_NETWORK, 71);
	MT_ASSERT_EQ(4, shim_bt.adv_mfg_len);
	MT_ASSERT_EQ(2, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
}

/* ---- radio parameters -------------------------------------------------- */

MT_TEST(c9_adv_interval_command_applies_and_persists)
{
	boot();
	send_set(P_ADV_INTERVAL_MS, 1000);
	MT_ASSERT_EQ(1600, shim_bt.adv_param.interval_min);
	MT_ASSERT_EQ(1600, shim_bt.adv_param.interval_max);
	MT_ASSERT(radio_saved());
}

MT_TEST(c9_adv_interval_bounds)
{
	boot();
	send_set(P_ADV_INTERVAL_MS, 19);	/* 30 units < 0x20 */
	MT_ASSERT_EQ(ADV_MIN_UNITS, shim_bt.adv_param.interval_min);
	send_set(P_ADV_INTERVAL_MS, 20);	/* 32 units */
	MT_ASSERT_EQ(32, shim_bt.adv_param.interval_min);
	send_set(P_ADV_INTERVAL_MS, 10240); /* 0x4000 */
	MT_ASSERT_EQ(0x4000, shim_bt.adv_param.interval_min);
	send_set(P_ADV_INTERVAL_MS, 10241); /* > 0x4000: set rejected, unchanged */
	MT_ASSERT_EQ(PARAM_RESULT_VALUE, ps_result[0]);
	MT_ASSERT_EQ(P_ADV_INTERVAL_MS, ps_result[2]);
	MT_ASSERT_EQ(0x4000, shim_bt.adv_param.interval_min);
}

MT_TEST(c9_scan_window_above_interval_is_rejected)
{
	boot();
	send_set(P_SCAN_WINDOW_MS, 8000); /* each value valid, not together */
	MT_ASSERT_EQ(PARAM_RESULT_VALUE, ps_result[0]);
	MT_ASSERT_EQ(P_SCAN_WINDOW_MS, ps_result[2]);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
	MT_ASSERT(!radio_saved());
}

MT_TEST(c9_scan_interval_bounds)
{
	boot();
	send_set(P_SCAN_INTERVAL_MS, 10241); /* > 0x4000 units: default */
	MT_ASSERT_EQ(SCAN_INTERVAL_UNITS, shim_bt.scan_param.interval);
	send_set(P_SCAN_INTERVAL_MS, 10240);
	MT_ASSERT_EQ(0x4000, shim_bt.scan_param.interval);
	send_set(P_SCAN_INTERVAL_MS, 100);	/* below window 120 ms: set rejected */
	MT_ASSERT_EQ(0x4000, shim_bt.scan_param.interval);
}

MT_TEST(c9_zero_eco_scan_period_is_rejected)
{
	boot();
	send_set(P_ECO_SCAN_PERIOD_S, 0);
	MT_ASSERT(!radio_saved());
}

MT_TEST(c9_next_set_without_the_parameter_restores_default_timing)
{
	boot();
	send_set(P_ADV_INTERVAL_MS, 1000);
	MT_ASSERT_EQ(1600, shim_bt.adv_param.interval_min);
	send_empty_set();
	MT_ASSERT_EQ(ADV_MIN_UNITS, shim_bt.adv_param.interval_min);
}

MT_TEST(c9_saved_radio_parameters_are_applied_at_boot)
{
	uint8_t stored[17];

	sys_put_be16(1600, &stored[0]);
	sys_put_be16(1600, &stored[2]);
	sys_put_be16(ADV_MIN_UNITS, &stored[4]);
	sys_put_be16(ADV_MAX_UNITS, &stored[6]);
	sys_put_be16(SCAN_INTERVAL_UNITS, &stored[8]);
	sys_put_be16(SCAN_WINDOW_UNITS, &stored[10]);
	sys_put_be16(ECO_WINDOW_UNITS, &stored[12]);
	sys_put_be16(ECO_PERIOD_S, &stored[14]);
	stored[16] = 1;
	put_radio_record(stored);
	boot();
	MT_ASSERT_EQ(1600, shim_bt.adv_param.interval_min);
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_RADIO_PARAMS));
}

MT_TEST(c9_invalid_saved_radio_parameters_fall_back_to_defaults)
{
	uint8_t stored[17] = { 0 }; /* all-zero intervals are invalid */

	stored[16] = 1;
	put_radio_record(stored);
	boot();
	MT_ASSERT_EQ(ADV_MIN_UNITS, shim_bt.adv_param.interval_min);
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_RADIO_PARAMS);
}

/* ---- eco mode ---------------------------------------------------------- */

MT_TEST(c9_motion_eco_override_scans_in_bursts)
{
	int starts;

	boot();
	radio_set_eco_override(true);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(ECO_WINDOW_UNITS, shim_bt.scan_param.window);
	MT_ASSERT_EQ(ECO_WINDOW_UNITS, shim_bt.scan_param.interval);
	shim_advance_ms(100);
	MT_ASSERT(!shim_bt.scanning);
	starts = shim_bt.scan_start_calls;
	shim_advance_ms((int64_t)ECO_PERIOD_S * 1000 - 1);
	MT_ASSERT_EQ(starts, shim_bt.scan_start_calls);
	shim_advance_ms(1);
	MT_ASSERT_EQ(starts + 1, shim_bt.scan_start_calls);
	MT_ASSERT(shim_bt.scanning);
}

MT_TEST(c9_eco_session_logged_only_on_real_transitions)
{
	boot();
	radio_set_eco_override(true);
	radio_set_eco_override(true);
	radio_set_eco_override(false);
	radio_set_eco_override(false);
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	MT_ASSERT_EQ(1, fake_peers.eco_leave_calls);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
	MT_ASSERT(shim_bt.scanning);
}

MT_TEST(c9_eco_override_keeps_normal_advertising_interval)
{
	boot();
	radio_set_eco_override(true);
	MT_ASSERT_EQ(CONFIG_DSA_ECO_ADV_INTERVAL_MIN_MS * 8 / 5, shim_bt.adv_param.interval_min);
}

/* Q17: a set arrives over a command connection. While the central is
 * connected the beacon cannot start connectable advertising: the mode
 * change sets the intervals only; radio_recycled() starts advertising
 * after the link (bench 2026-11-30: before this, advertising stayed off).
 */
MT_TEST(c9_mode_change_while_connected_leaves_advertising_to_the_restart)
{
	int starts, stops;

	boot();
	shim_bt.advertising = false; /* connected: the controller stopped it */
	fake_peers.nus_connected = true;
	starts = shim_bt.adv_start_calls;
	send_set(P_SET_RAD_ACTIVE, 0);
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, ps_result[0]);
	MT_ASSERT_EQ(starts, shim_bt.adv_start_calls);
	MT_ASSERT(!shim_bt.advertising);
	MT_ASSERT(!shim_log_contains("Advertising start failed"));
	MT_ASSERT(!shim_log_contains("restoring old parameters"));
	MT_ASSERT(radio_saved());
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	stops = shim_bt.scan_start_calls;
	shim_advance_ms((int64_t)(ECO_PERIOD_S + 5) * 1000);
	MT_ASSERT(shim_bt.scan_start_calls > stops); /* eco bursts run meanwhile */

	/* Back to high activity, still connected: the continuous scan starts
	 * during the link; advertising still waits.
	 */
	send_set(P_ECO_SCAN_PERIOD_S, 10);
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, ps_result[0]);
	MT_ASSERT_EQ(starts, shim_bt.adv_start_calls);
	MT_ASSERT(shim_bt.scanning);
	/* The link ends: the whole mode again, advertising first (bench
	 * 2026-11-30: a bare advertising restart failed with -13 here).
	 */
	fake_peers.nus_connected = false;
	stops = shim_bt.scan_stop_calls;
	shim_bt_conn_recycled();
	MT_ASSERT(shim_bt.advertising);
	MT_ASSERT_EQ(starts + 1, shim_bt.adv_start_calls);
	MT_ASSERT_EQ(ADV_MIN_UNITS, shim_bt.adv_param.interval_min);
	MT_ASSERT(shim_bt.scan_stop_calls > stops);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(SCAN_INTERVAL_UNITS, shim_bt.scan_param.interval);
	MT_ASSERT(shim_log_contains("Advertising restarted"));
}

MT_TEST(c9_end_of_a_link_without_mode_change_restarts_advertising_only)
{
	int scans;

	boot();
	fake_peers.nus_connected = true;
	shim_bt.advertising = false;
	send_set(P_RSSI_NETWORK, 70); /* no radio parameter */
	fake_peers.nus_connected = false;
	scans = shim_bt.scan_start_calls;
	shim_bt_conn_recycled();
	MT_ASSERT(shim_bt.advertising);
	MT_ASSERT_EQ(scans, shim_bt.scan_start_calls); /* the scan keeps running */
}

MT_TEST(c9_manual_eco_mode_keeps_periodic_scan_bursts)
{
	int starts;

	boot();
	send_set(P_SET_RAD_ACTIVE, 0);
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	MT_ASSERT(radio_saved());
	starts = shim_bt.scan_start_calls;
	shim_advance_ms((int64_t)(ECO_PERIOD_S + 5) * 1000);
	MT_ASSERT_MSG(shim_bt.scan_start_calls > starts,
		      "manual eco mode (P_SET_RAD_ACTIVE=0) never starts a scan burst: "
		      "eco_scan_handler() returns unless the motion override is "
		      "active, so the beacon stops scanning and can no longer "
		      "receive commands (the mode is persisted across reboot)");
}

MT_TEST(c9_manual_eco_mode_can_be_left_by_command)
{
	int64_t waited_ms = 0;

	boot();
	send_set(P_SET_RAD_ACTIVE, 0);
	/* Past the first burst, then wait for the next one: a command can only
	 * be received while a burst scans.
	 */
	shim_advance_ms(1000);
	while (!shim_bt.scanning && waited_ms <= (int64_t)ECO_PERIOD_S * 1000) {
		shim_advance_ms(10);
		waited_ms += 10;
	}
	MT_ASSERT_MSG(shim_bt.scanning, "no scan burst within one period in manual eco "
			      "mode - a P_SET_RAD_ACTIVE=1 command cannot be received");
	send_set(P_SET_RAD_ACTIVE, 1);
	MT_ASSERT_EQ(1, fake_peers.eco_leave_calls);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
}

static void put_default_radio_record(uint8_t mode)
{
	uint8_t stored[17];

	sys_put_be16(ADV_MIN_UNITS, &stored[0]);
	sys_put_be16(ADV_MAX_UNITS, &stored[2]);
	sys_put_be16(CONFIG_DSA_ECO_ADV_INTERVAL_MIN_MS * 8 / 5, &stored[4]);
	sys_put_be16(CONFIG_DSA_ECO_ADV_INTERVAL_MAX_MS * 8 / 5, &stored[6]);
	sys_put_be16(SCAN_INTERVAL_UNITS, &stored[8]);
	sys_put_be16(SCAN_WINDOW_UNITS, &stored[10]);
	sys_put_be16(ECO_WINDOW_UNITS, &stored[12]);
	sys_put_be16(ECO_PERIOD_S, &stored[14]);
	stored[16] = mode;
	put_radio_record(stored);
}

MT_TEST(c9_saved_eco_mode_scans_in_bursts_after_boot)
{
	int starts;

	put_default_radio_record(0);
	boot();
	MT_ASSERT(!(device_get_storage_faults() & STORAGE_FAULT_RADIO_PARAMS));
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	MT_ASSERT_EQ(1, fake_peers.led_suspend_calls);
	MT_ASSERT(device_get_network_status() & ECO_MODE_MASK);
	MT_ASSERT_EQ(ECO_WINDOW_UNITS, shim_bt.scan_param.window);
	starts = shim_bt.scan_start_calls;
	shim_advance_ms((int64_t)(ECO_PERIOD_S + 5) * 1000);
	MT_ASSERT_MSG(shim_bt.scan_start_calls > starts,
		      "a beacon booting with eco mode saved never starts a scan burst");
}

MT_TEST(c9_eco_led_and_status_bit_same_for_both_triggers)
{
	boot();
	/* manual trigger */
	send_set(P_SET_RAD_ACTIVE, 0);
	MT_ASSERT_EQ(1, fake_peers.led_suspend_calls);
	MT_ASSERT(device_get_network_status() & ECO_MODE_MASK);
	send_set(P_SET_RAD_ACTIVE, 1);
	MT_ASSERT_EQ(1, fake_peers.led_resume_calls);
	MT_ASSERT(!(device_get_network_status() & ECO_MODE_MASK));
	/* motion trigger */
	radio_set_eco_override(true);
	MT_ASSERT_EQ(2, fake_peers.led_suspend_calls);
	MT_ASSERT(device_get_network_status() & ECO_MODE_MASK);
	radio_set_eco_override(false);
	MT_ASSERT_EQ(2, fake_peers.led_resume_calls);
	MT_ASSERT(!(device_get_network_status() & ECO_MODE_MASK));
	MT_ASSERT_EQ(2, fake_peers.eco_enter_calls);
	MT_ASSERT_EQ(2, fake_peers.eco_leave_calls);
}

MT_TEST(c9_motion_override_ends_inside_manual_eco_keeps_bursts)
{
	int starts;

	boot();
	send_set(P_SET_RAD_ACTIVE, 0);
	radio_set_eco_override(true);
	radio_set_eco_override(false);
	MT_ASSERT_EQ(1, fake_peers.eco_enter_calls);
	MT_ASSERT_EQ(0, fake_peers.eco_leave_calls);
	MT_ASSERT_EQ(0, fake_peers.led_resume_calls);
	MT_ASSERT(device_get_network_status() & ECO_MODE_MASK);
	starts = shim_bt.scan_start_calls;
	shim_advance_ms((int64_t)(ECO_PERIOD_S + 5) * 1000);
	MT_ASSERT(shim_bt.scan_start_calls > starts);
	MT_ASSERT_EQ(ECO_WINDOW_UNITS, shim_bt.scan_param.window);
}

MT_TEST(c9_leaving_eco_keeps_continuous_scan)
{
	int stops;

	boot();
	send_set(P_SET_RAD_ACTIVE, 0);
	shim_advance_ms(50); /* inside a burst */
	send_set(P_SET_RAD_ACTIVE, 1);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
	stops = shim_bt.scan_stop_calls;
	shim_advance_ms((int64_t)ECO_PERIOD_S * 2000);
	MT_ASSERT_EQ(stops, shim_bt.scan_stop_calls);
	MT_ASSERT(shim_bt.scanning);
	MT_ASSERT_EQ(SCAN_WINDOW_UNITS, shim_bt.scan_param.window);
}

MT_TEST(c9_eco_burst_start_failure_sets_scan_error)
{
	boot();
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SCAN_ERROR));
	shim_bt.scan_start_err = -EIO;
	send_set(P_SET_RAD_ACTIVE, 0);
	MT_ASSERT_MSG(device_get_radio_status() & RADIO_STATUS_SCAN_ERROR,
		      "a failed eco scan burst must set the scan error bit");
	shim_bt.scan_start_err = 0;
	shim_advance_ms((int64_t)(ECO_PERIOD_S + 5) * 1000);
	MT_ASSERT(shim_bt.scanning || shim_bt.scan_start_calls > 1);
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SCAN_ERROR));
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c9_scan_takes_every_advertiser_without_accept_list),
	MT_CASE(c9_advertisement_carries_name_id_and_status_bytes),
	MT_CASE(c9_default_radio_timing_is_applied),
	MT_CASE(c9_start_fails_when_advertising_fails),
	MT_CASE(c9_scan_failure_is_degraded_mode),
	MT_CASE(c9_nus_init_failure_sets_nus_error_bit),
	MT_CASE(c9_status_change_updates_advertised_bytes),
	MT_CASE(c9_status_update_skipped_while_nus_connected),
	MT_CASE(c9_dsa_dst_dsl_advertisements_are_contacts),
	MT_CASE(c9_other_names_and_missing_id_are_ignored),
	MT_CASE(c9_contacts_only_from_known_beacons),
	MT_CASE(c9_four_byte_beacon_advertisement_is_a_contact),
	MT_CASE(c9_malformed_ad_structures_do_not_crash),
	MT_CASE(c9_set_resets_every_domain_then_routes_by_parameter_base),
	MT_CASE(c9_empty_set_resets_every_domain),
	MT_CASE(c9_set_with_partial_triple_is_rejected),
	MT_CASE(c9_unknown_parameter_base_rejects_the_set),
	MT_CASE(c9_set_in_an_advertisement_is_ignored),
	MT_CASE(c9_dsz_command_is_ignored),
	MT_CASE(c9_version_is_advertised),
	MT_CASE(c9_adv_interval_command_applies_and_persists),
	MT_CASE(c9_adv_interval_bounds),
	MT_CASE(c9_scan_window_above_interval_is_rejected),
	MT_CASE(c9_scan_interval_bounds),
	MT_CASE(c9_zero_eco_scan_period_is_rejected),
	MT_CASE(c9_next_set_without_the_parameter_restores_default_timing),
	MT_CASE(c9_saved_radio_parameters_are_applied_at_boot),
	MT_CASE(c9_invalid_saved_radio_parameters_fall_back_to_defaults),
	MT_CASE(c9_motion_eco_override_scans_in_bursts),
	MT_CASE(c9_eco_session_logged_only_on_real_transitions),
	MT_CASE(c9_eco_override_keeps_normal_advertising_interval),
	MT_CASE(c9_mode_change_while_connected_leaves_advertising_to_the_restart),
	MT_CASE(c9_end_of_a_link_without_mode_change_restarts_advertising_only),
	MT_CASE(c9_manual_eco_mode_keeps_periodic_scan_bursts),
	MT_CASE(c9_manual_eco_mode_can_be_left_by_command),
	MT_CASE(c9_saved_eco_mode_scans_in_bursts_after_boot),
	MT_CASE(c9_eco_led_and_status_bit_same_for_both_triggers),
	MT_CASE(c9_motion_override_ends_inside_manual_eco_keeps_bursts),
	MT_CASE(c9_leaving_eco_keeps_continuous_scan),
	MT_CASE(c9_eco_burst_start_failure_sets_scan_error))
