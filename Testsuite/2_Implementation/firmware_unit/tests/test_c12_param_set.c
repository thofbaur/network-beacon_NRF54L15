/*
 * C12 - parameter sets from the laptop station (Release 2.0, Q10):
 * command_auth.c (SHA-256, HMAC, fleet key fingerprint) against reference
 * values from Python's hashlib/hmac, and param_set.c (format, own type,
 * version rules, MAC, storage of the version, complete sets). Built twice:
 * c12_param_set_dsa (CONFIG_BT_DEVICE_NAME "DSA") and c12_param_set_dsl
 * ("DSL"). Domains are recording fakes as in C9.
 * See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/bluetooth/bluetooth.h>
#include <stdio.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include "command_auth.h"
#include "common_include.h"
#include "device.h"
#include "fake_peers.h"
#include "fake_settings.h"
#include "minitest.h"
#include "param_set.h"
#include "param_set_helper.h"
#include "radio.h"

#define OWN_TYPE ((uint8_t)CONFIG_BT_DEVICE_NAME[sizeof(CONFIG_BT_DEVICE_NAME) - 2])
#define OTHER_TYPE (OWN_TYPE == 'A' ? 'L' : 'A')

static const bt_addr_le_t own_addr = {
	.type = BT_ADDR_LE_RANDOM,
	.a = { .val = { 0xB1, 0x7D, 0x76, 0x1a, 0x92, 0xd1 } }, /* id 254 */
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

/* Power cycle: RAM state gone, the settings (flash) kept. */
static void reboot(void)
{
	shim_bt_reset();
	shim_bt.identity = own_addr;
	fake_peers_reset();
	shim_work_reset();
	shim_log_clear();
	boot();
}

static void setup(void)
{
	reset_all();
}

static void send(uint8_t version, uint8_t type, uint8_t parameter, uint16_t value)
{
	struct ps_triple triple = { parameter, value };

	ps_deliver(version, type, &triple, 1);
	shim_run_ready_work();
}

static uint8_t hex_byte(const char *s)
{
	unsigned int v;

	sscanf(s, "%2x", &v);
	return (uint8_t)v;
}

static void assert_hex(const uint8_t *data, size_t len, const char *hex)
{
	for (size_t i = 0; i < len; i++) {
		MT_ASSERT_EQ(hex_byte(&hex[2 * i]), data[i]);
	}
}

static int log_count(const char *needle)
{
	int n = 0;

	for (const char *p = strstr(shim_log_text(), needle); p; p = strstr(p + 1, needle)) {
		n++;
	}
	return n;
}

/* ---- command_auth.c: reference values from Python --------------------- */

MT_TEST(c12_sha256_matches_reference)
{
	uint8_t out[COMMAND_AUTH_SHA256_LEN];
	uint8_t million_a[1000];

	command_auth_sha256((const uint8_t *)"abc", 3, out);
	assert_hex(out, sizeof(out),
		   "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
	command_auth_sha256(NULL, 0, out);
	assert_hex(out, sizeof(out),
		   "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
	/* 1000 bytes: several blocks and a padding block of its own. */
	memset(million_a, 'a', sizeof(million_a));
	command_auth_sha256(million_a, sizeof(million_a), out);
	assert_hex(out, sizeof(out),
		   "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3");
}

MT_TEST(c12_hmac_sha256_matches_rfc4231_case_2)
{
	uint8_t out[COMMAND_AUTH_SHA256_LEN];
	const char *msg = "what do ya want for nothing?";

	command_auth_hmac_sha256((const uint8_t *)"Jefe", 4, (const uint8_t *)msg,
				 strlen(msg), out);
	assert_hex(out, sizeof(out),
		   "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843");
}

MT_TEST(c12_fingerprint_of_the_test_key)
{
	boot();
	assert_hex(command_auth_fingerprint(), COMMAND_AUTH_FINGERPRINT_LEN, "be45cb26");
	MT_ASSERT(shim_log_contains("Fleet key fingerprint be45cb26"));
}

/* A set signed by Python (hmac, test key): version 5, type 'A',
 * P_RSSI_NETWORK = 70. The same bytes as in D4.
 */
static const uint8_t python_set_dsa_v5[] = {
	0xff, 0xff, 0xc1, 0x05, 0x41, 0x64, 0x00, 0x46,
	0x92, 0x57, 0xf5, 0x06, 0x91, 0x9f,
};

MT_TEST(c12_set_signed_by_python_is_checked_like_the_beacon)
{
	uint8_t built[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };

	MT_ASSERT_EQ(sizeof(python_set_dsa_v5), ps_build(built, 5, 'A', &triple, 1));
	MT_ASSERT_MEM_EQ(python_set_dsa_v5, built, sizeof(python_set_dsa_v5));
	boot();
	MT_ASSERT(command_auth_check(python_set_dsa_v5, sizeof(python_set_dsa_v5) - 6,
				     &python_set_dsa_v5[sizeof(python_set_dsa_v5) - 6], 6));
	ps_deliver_raw(python_set_dsa_v5, sizeof(python_set_dsa_v5));
	shim_run_ready_work();
	MT_ASSERT_EQ(OWN_TYPE == 'A' ? 5 : 0, param_set_version());
}

/* ---- param_set.c ------------------------------------------------------- */

MT_TEST(c12_boots_with_version_0)
{
	boot();
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
}

MT_TEST(c12_set_for_own_type_is_accepted_saved_and_advertised)
{
	boot();
	send(7, OWN_TYPE, P_RSSI_NETWORK, 70);
	MT_ASSERT_EQ(7, param_set_version());
	MT_ASSERT_EQ(7, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
	MT_ASSERT(fake_settings_has("dsa/paramset"));
	MT_ASSERT(shim_log_contains("Parameter set accepted: " CONFIG_BT_DEVICE_NAME " version 7"));
	MT_ASSERT_EQ(2, fake_peers.network_cmd_count); /* reset, then the value */
}

MT_TEST(c12_set_for_other_type_is_skipped_silently)
{
	boot();
	shim_log_clear();
	send(7, OTHER_TYPE, P_RSSI_NETWORK, 70);
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT(!shim_log_contains("Parameter set"));
}

MT_TEST(c12_version_kept_across_a_reboot)
{
	boot();
	send(9, OWN_TYPE, P_RSSI_NETWORK, 70);
	reboot();
	MT_ASSERT_EQ(9, param_set_version());
	MT_ASSERT_EQ(9, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
	send(9, OWN_TYPE, P_RSSI_NETWORK, 70);
	MT_ASSERT_EQ(0, fake_peers.network_begin); /* not applied again */
}

MT_TEST(c12_same_version_is_skipped_silently)
{
	boot();
	send(3, OWN_TYPE, P_RSSI_NETWORK, 70);
	shim_log_clear();
	for (int i = 0; i < 5; i++) {
		send(3, OWN_TYPE, P_RSSI_NETWORK, 70);
	}
	MT_ASSERT_EQ(1, fake_peers.network_begin);
	MT_ASSERT(!shim_log_contains("Parameter set"));
}

MT_TEST(c12_lower_version_is_rejected_with_one_log_line)
{
	boot();
	send(10, OWN_TYPE, P_RSSI_NETWORK, 70);
	shim_log_clear();
	send(4, OWN_TYPE, P_RSSI_NETWORK, 71); /* e.g. a recorded older set */
	send(4, OWN_TYPE, P_RSSI_NETWORK, 71);
	MT_ASSERT_EQ(10, param_set_version());
	MT_ASSERT_EQ(1, fake_peers.network_begin);
	MT_ASSERT_EQ(1, log_count("Parameter set rejected: version 4 lower than 10"));
}

MT_TEST(c12_wrong_mac_is_rejected)
{
	uint8_t mfg[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);

	boot();
	mfg[len - 1] ^= 0x01;
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT(shim_log_contains("Parameter set rejected: MAC (version 2)"));
}

MT_TEST(c12_changed_value_breaks_the_mac)
{
	uint8_t mfg[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);

	boot();
	mfg[PARAM_SET_POS_TRIPLES + 2] = 99; /* value 70 -> 99, MAC unchanged */
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_set_signed_with_another_key_is_rejected)
{
	uint8_t mfg[PARAM_SET_MAX_LEN];
	uint8_t digest[COMMAND_AUTH_SHA256_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);
	uint8_t other_key[COMMAND_AUTH_KEY_LEN] = { 0xAA };

	command_auth_hmac_sha256(other_key, sizeof(other_key), mfg, len - 6, digest);
	memcpy(&mfg[len - 6], digest, 6);
	boot();
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c12_repeats_reach_the_queue_once)
{
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };

	boot();
	for (int i = 0; i < 5; i++) {
		ps_deliver(2, OWN_TYPE, &triple, 1); /* before the work runs */
	}
	MT_ASSERT(!shim_log_contains("queue full"));
	shim_run_ready_work();
	MT_ASSERT_EQ(1, fake_peers.network_begin);
	MT_ASSERT_EQ(2, param_set_version());
}

MT_TEST(c12_missed_version_ends_with_the_complete_newer_set)
{
	const struct ps_triple v3[] = { { P_MAIN_LED_ACTIVE, 1 }, { P_RSSI_NETWORK, 60 } };

	boot();
	send(1, OWN_TYPE, P_MOTION_INACTIVITY_TIMEOUT_S, 600);
	/* version 2 (motion timeout 900) never reached this beacon */
	fake_peers_reset();
	ps_deliver(3, OWN_TYPE, v3, 2);
	shim_run_ready_work();
	MT_ASSERT_EQ(3, param_set_version());
	/* every domain back to its default first: the motion timeout of
	 * version 1 is gone, only the reset reached motion.c
	 */
	MT_ASSERT_EQ(1, fake_peers.motion_cmd_count);
	MT_ASSERT_EQ(P_MOTION_RESET_PARAMS, fake_peers.motion_cmds[0].parameter);
	MT_ASSERT_EQ(2, fake_peers.led_cmd_count);
	MT_ASSERT_EQ(2, fake_peers.network_cmd_count);
}

MT_TEST(c12_six_parameters_fit_seven_do_not)
{
	struct ps_triple triples[7];
	uint8_t mfg[PARAM_SET_MAX_LEN + 3];
	uint8_t len;

	for (int i = 0; i < 7; i++) {
		triples[i].parameter = P_RSSI_NETWORK;
		triples[i].value = (uint16_t)(60 + i);
	}
	boot();
	len = ps_build(mfg, 1, OWN_TYPE, triples, 6);
	MT_ASSERT_EQ(PARAM_SET_MAX_LEN, len);
	MT_ASSERT_EQ(29, len); /* with the AD header: 31 bytes, one advertisement */
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, param_set_version());
	MT_ASSERT_EQ(7, fake_peers.network_cmd_count);

	fake_peers_reset();
	len = ps_build(mfg, 2, OWN_TYPE, triples, 7);
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_wrong_company_or_marker_is_ignored)
{
	uint8_t mfg[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);

	boot();
	mfg[0] = 0x59; /* Nordic's company ID 0x0059 */
	mfg[1] = 0x00;
	ps_deliver_raw(mfg, len);
	len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);
	mfg[PARAM_SET_POS_MARKER] = 0xC2;
	ps_deliver_raw(mfg, len);
	shim_run_ready_work();
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_set_from_a_known_beacon_address_is_not_a_set)
{
	/* A beacon address only ever gives contacts. */
	static const bt_addr_le_t tag1 = {
		.type = BT_ADDR_LE_RANDOM,
		.a = { .val = { 0x97, 0x57, 0xAF, 0xEF, 0xE9, 0xF7 } },
	};
	uint8_t mfg[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t len = ps_build(mfg, 2, OWN_TYPE, &triple, 1);
	uint8_t ad[40];
	uint16_t ad_len = shim_bt_build_adv(ad, sizeof(ad), NULL, mfg, len);

	boot();
	MT_ASSERT(shim_bt_deliver_adv(&tag1, -40, ad, ad_len));
	shim_run_ready_work();
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c12_storage_failure_keeps_the_set_applied)
{
	boot();
	fake_settings_set_save_error(-EIO);
	send(4, OWN_TYPE, P_RSSI_NETWORK, 70);
	MT_ASSERT_EQ(4, param_set_version());
	MT_ASSERT(shim_log_contains("Parameter set version not saved"));
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c12_sha256_matches_reference),
	MT_CASE(c12_hmac_sha256_matches_rfc4231_case_2),
	MT_CASE(c12_fingerprint_of_the_test_key),
	MT_CASE(c12_set_signed_by_python_is_checked_like_the_beacon),
	MT_CASE(c12_boots_with_version_0),
	MT_CASE(c12_set_for_own_type_is_accepted_saved_and_advertised),
	MT_CASE(c12_set_for_other_type_is_skipped_silently),
	MT_CASE(c12_version_kept_across_a_reboot),
	MT_CASE(c12_same_version_is_skipped_silently),
	MT_CASE(c12_lower_version_is_rejected_with_one_log_line),
	MT_CASE(c12_wrong_mac_is_rejected),
	MT_CASE(c12_changed_value_breaks_the_mac),
	MT_CASE(c12_set_signed_with_another_key_is_rejected),
	MT_CASE(c12_repeats_reach_the_queue_once),
	MT_CASE(c12_missed_version_ends_with_the_complete_newer_set),
	MT_CASE(c12_six_parameters_fit_seven_do_not),
	MT_CASE(c12_wrong_company_or_marker_is_ignored),
	MT_CASE(c12_set_from_a_known_beacon_address_is_not_a_set),
	MT_CASE(c12_storage_failure_keeps_the_set_applied));
