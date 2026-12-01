/*
 * C12 - parameter sets from the laptop station over a command connection
 * (Release 2.0: Q10 content, Q17 transport): command_auth.c (SHA-256, HMAC,
 * fleet key fingerprint) against reference values from Python's
 * hashlib/hmac, and param_set.c (challenge, format, MAC, own type, version
 * rules, all-or-nothing check, storage of the version, result codes). The
 * "pn" / "ps" framing and the separation of readout and command
 * connections are in nus.c (G19, G20). Built twice: c12_param_set_dsa
 * (CONFIG_BT_DEVICE_NAME "DSA") and c12_param_set_dsl ("DSL"). Domains are
 * recording fakes as in C9. See 1_Specification/C_firmware_unit.md.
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
	ps_results_reset();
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

/* One command connection with a one-parameter set; returns the result. */
static uint8_t send(uint8_t version, uint8_t type, uint8_t parameter, uint16_t value)
{
	struct ps_triple triple = { parameter, value };

	ps_results_reset();
	ps_deliver(version, type, &triple, 1);
	shim_run_ready_work();
	MT_ASSERT_EQ(1, ps_results);
	return ps_result[0];
}

static uint8_t submit_and_run(const uint8_t *set, uint16_t len)
{
	ps_results_reset();
	MT_ASSERT_EQ(0, ps_submit_raw(set, len));
	shim_run_ready_work();
	MT_ASSERT_EQ(1, ps_results);
	return ps_result[0];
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

/* A set signed by Python (hmac, test key) over the challenge 10 11 .. 17:
 * version 5, type 'A', P_RSSI_NETWORK = 70. The same bytes as in D4.
 */
static const uint8_t python_challenge[PARAM_SET_CHALLENGE_LEN] = {
	0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17,
};
static const uint8_t python_set_dsa_v5[] = {
	0x02, 0x41, 0x05, 0x01, 0x64, 0x00, 0x46, 0x27, 0xb2, 0xa1, 0x08, 0x5e,
	0x6d, 0x3a, 0x9b, 0x23, 0xd6, 0x28, 0x3c, 0xcc, 0x1e, 0x0f, 0x71,
};

MT_TEST(c12_set_signed_by_python_is_checked_like_the_beacon)
{
	uint8_t built[PARAM_SET_MAX_LEN];
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };

	MT_ASSERT_EQ(sizeof(python_set_dsa_v5),
		     ps_build(built, python_challenge, 5, 'A', &triple, 1));
	MT_ASSERT_MEM_EQ(python_set_dsa_v5, built, sizeof(python_set_dsa_v5));
	boot();
	ps_challenge(challenge); /* the shim's first random bytes: 10 .. 17 */
	MT_ASSERT_MEM_EQ(python_challenge, challenge, sizeof(challenge));
	MT_ASSERT_EQ(OWN_TYPE == 'A' ? PARAM_RESULT_APPLIED : PARAM_RESULT_OTHER_TYPE,
		     submit_and_run(python_set_dsa_v5, sizeof(python_set_dsa_v5)));
	MT_ASSERT_EQ(OWN_TYPE == 'A' ? 5 : 0, param_set_version());
}

/* ---- param_set.c: accepted sets ------------------------------------------ */

MT_TEST(c12_boots_with_version_0)
{
	boot();
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
}

MT_TEST(c12_set_for_own_type_is_applied_saved_advertised_and_confirmed)
{
	boot();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, send(7, OWN_TYPE, P_RSSI_NETWORK, 70));
	MT_ASSERT_EQ(7, ps_result[1]);
	MT_ASSERT_EQ(0, ps_result[2]);
	MT_ASSERT_EQ(7, param_set_version());
	MT_ASSERT_EQ(7, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
	MT_ASSERT(fake_settings_has("dsa/paramset"));
	MT_ASSERT(shim_log_contains("Parameter set accepted: " CONFIG_BT_DEVICE_NAME " version 7"));
	MT_ASSERT_EQ(2, fake_peers.network_cmd_count); /* reset, then the value */
}

MT_TEST(c12_version_kept_across_a_reboot_and_the_same_version_is_already_running)
{
	boot();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, send(9, OWN_TYPE, P_RSSI_NETWORK, 70));
	reboot();
	MT_ASSERT_EQ(9, param_set_version());
	MT_ASSERT_EQ(9, shim_bt.adv_mfg[ADV_POS_PARAM_VERSION]);
	/* e.g. the station lost the first answer and sends again */
	MT_ASSERT_EQ(PARAM_RESULT_ALREADY_RUNNING, send(9, OWN_TYPE, P_RSSI_NETWORK, 70));
	MT_ASSERT_EQ(9, ps_result[1]);
	MT_ASSERT_EQ(0, fake_peers.network_begin); /* not applied again */
}

MT_TEST(c12_missed_version_ends_with_the_complete_newer_set)
{
	const struct ps_triple v3[] = { { P_MAIN_LED_ACTIVE, 1 }, { P_RSSI_NETWORK, 60 } };

	boot();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED,
		     send(1, OWN_TYPE, P_MOTION_INACTIVITY_TIMEOUT_S, 600));
	/* version 2 (motion timeout 900) never reached this beacon */
	fake_peers_reset();
	ps_results_reset();
	ps_deliver(3, OWN_TYPE, v3, 2);
	shim_run_ready_work();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, ps_result[0]);
	MT_ASSERT_EQ(3, param_set_version());
	/* every domain back to its default first: the motion timeout of
	 * version 1 is gone, only the reset reached motion.c
	 */
	MT_ASSERT_EQ(1, fake_peers.motion_cmd_count);
	MT_ASSERT_EQ(P_MOTION_RESET_PARAMS, fake_peers.motion_cmds[0].parameter);
	MT_ASSERT_EQ(2, fake_peers.led_cmd_count);
	MT_ASSERT_EQ(2, fake_peers.network_cmd_count);
}

MT_TEST(c12_thirty_two_parameters_fit_thirty_three_do_not)
{
	/* 32 distinct parameters do not exist: the size limit is checked
	 * before the parameters, so 32 copies of one value would be "twice";
	 * build 32 and 33 triples and check the length rule alone.
	 */
	struct ps_triple triples[33];
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN + 3];
	uint16_t len;

	for (int i = 0; i < 33; i++) {
		triples[i].parameter = P_RSSI_NETWORK;
		triples[i].value = (uint16_t)(60 + i);
	}
	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 1, OWN_TYPE, triples, 32);
	MT_ASSERT_EQ(PARAM_SET_MAX_LEN, len);
	MT_ASSERT_EQ(116, len); /* + "ps": 118 bytes, one write with MTU 247 */
	/* passes the length check, then the duplicate check stops it */
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len));
	MT_ASSERT_EQ(P_RSSI_NETWORK, ps_result[2]);
	MT_ASSERT(shim_log_contains("parameter 0x64 twice"));

	ps_challenge(challenge);
	len = ps_build(set, challenge, 1, OWN_TYPE, triples, 33);
	shim_log_clear();
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len));
	MT_ASSERT(shim_log_contains("malformed"));
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_every_parameter_once_is_accepted)
{
	const struct ps_triple all[] = {
		{ P_MAIN_LED_ACTIVE, 0 }, { P_MAIN_LED_INTERVAL_S, 30 },
		{ P_MAIN_FIREWORK_ACTIVE, 1 }, { P_RSSI_NETWORK, 75 },
		{ P_RSSI_LOCATION, 90 }, { P_TRACKING_ACTIVE, 1 },
		{ P_ADV_INTERVAL_MS, 200 }, { P_ADV_INTERVAL_ECO_MS, 500 },
		{ P_SCAN_INTERVAL_MS, 5000 }, { P_SCAN_WINDOW_MS, 100 },
		{ P_ECO_SCAN_WINDOW_MS, 80 }, { P_ECO_SCAN_PERIOD_S, 120 },
		{ P_SET_RAD_ACTIVE, 1 }, { P_MOTION_ACTIVE, 1 },
		{ P_MOTION_INACTIVITY_TIMEOUT_S, 900 },
	};

	boot();
	ps_results_reset();
	ps_deliver(4, OWN_TYPE, all, ARRAY_SIZE(all));
	shim_run_ready_work();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, ps_result[0]);
	MT_ASSERT_EQ(4, param_set_version());
	MT_ASSERT_EQ(1 + 3, fake_peers.led_cmd_count);
	MT_ASSERT_EQ(1 + 3, fake_peers.network_cmd_count);
	MT_ASSERT_EQ(1 + 2, fake_peers.motion_cmd_count);
}

/* ---- rejected sets: nothing changes -------------------------------------- */

MT_TEST(c12_set_for_other_type_is_rejected)
{
	boot();
	MT_ASSERT_EQ(PARAM_RESULT_OTHER_TYPE, send(7, OTHER_TYPE, P_RSSI_NETWORK, 70));
	MT_ASSERT_EQ(0, ps_result[1]);
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_lower_version_is_rejected)
{
	boot();
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, send(10, OWN_TYPE, P_RSSI_NETWORK, 70));
	MT_ASSERT_EQ(PARAM_RESULT_LOWER_VERSION, send(4, OWN_TYPE, P_RSSI_NETWORK, 71));
	MT_ASSERT_EQ(10, ps_result[1]);
	MT_ASSERT_EQ(10, param_set_version());
	MT_ASSERT_EQ(1, fake_peers.network_begin);
	MT_ASSERT(shim_log_contains("Parameter set rejected: version 4 lower than 10"));
}

MT_TEST(c12_wrong_mac_is_rejected)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	set[len - 1] ^= 0x01;
	MT_ASSERT_EQ(PARAM_RESULT_MAC, submit_and_run(set, len));
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT(shim_log_contains("Parameter set rejected: MAC (version 2)"));
}

MT_TEST(c12_changed_value_breaks_the_mac)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	set[PARAM_SET_POS_TRIPLES + 2] = 99; /* value 70 -> 99, MAC unchanged */
	MT_ASSERT_EQ(PARAM_RESULT_MAC, submit_and_run(set, len));
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_set_signed_with_another_key_is_rejected)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t other_key[COMMAND_AUTH_KEY_LEN] = { 0xAA };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	ps_mac(&set[len - PARAM_SET_MAC_LEN], other_key, challenge, set,
	       len - PARAM_SET_MAC_LEN);
	MT_ASSERT_EQ(PARAM_RESULT_MAC, submit_and_run(set, len));
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c12_set_without_challenge_is_rejected)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN] = { 0 };
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);

	boot();
	MT_ASSERT_EQ(PARAM_RESULT_NO_CHALLENGE, submit_and_run(set, len));
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT(shim_log_contains("Parameter set rejected: no challenge"));
}

MT_TEST(c12_a_challenge_is_valid_once)
{
	/* A recorded "ps" replayed in the same connection: */
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, submit_and_run(set, len));
	MT_ASSERT_EQ(PARAM_RESULT_NO_CHALLENGE, submit_and_run(set, len));
	/* a rejected set uses up its challenge too */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 3, OWN_TYPE, &triple, 1);
	set[len - 1] ^= 0x01;
	MT_ASSERT_EQ(PARAM_RESULT_MAC, submit_and_run(set, len));
	set[len - 1] ^= 0x01;
	MT_ASSERT_EQ(PARAM_RESULT_NO_CHALLENGE, submit_and_run(set, len));
	MT_ASSERT_EQ(2, param_set_version());
}

MT_TEST(c12_set_for_an_earlier_challenge_is_rejected)
{
	/* A set recorded in an earlier connection, or signed before the
	 * station asked again: only the newest challenge counts.
	 */
	uint8_t old_challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(old_challenge);
	len = ps_build(set, old_challenge, 2, OWN_TYPE, &triple, 1);
	ps_challenge(challenge);
	MT_ASSERT(memcmp(old_challenge, challenge, sizeof(challenge)) != 0);
	MT_ASSERT_EQ(PARAM_RESULT_MAC, submit_and_run(set, len));
	MT_ASSERT_EQ(0, param_set_version());
}

MT_TEST(c12_end_of_connection_voids_the_challenge)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	param_set_challenge_clear(); /* nus.c at disconnect and connect */
	MT_ASSERT_EQ(PARAM_RESULT_NO_CHALLENGE, submit_and_run(set, len));
}

MT_TEST(c12_no_random_bytes_no_challenge)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];

	boot();
	shim_bt.rand_err = -EIO;
	MT_ASSERT_EQ(-EIO, param_set_challenge_new(challenge));
	MT_ASSERT(shim_log_contains("Parameter set: no challenge (err -5)"));
}

MT_TEST(c12_second_set_while_one_is_checked_is_busy)
{
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN];
	uint16_t len;

	boot();
	ps_results_reset();
	ps_deliver(2, OWN_TYPE, &triple, 1); /* not checked yet */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 3, OWN_TYPE, &triple, 1);
	MT_ASSERT_EQ(-EBUSY, ps_submit_raw(set, len));
	shim_run_ready_work();
	MT_ASSERT_EQ(1, ps_results);
	MT_ASSERT_EQ(PARAM_RESULT_APPLIED, ps_result[0]);
	MT_ASSERT_EQ(2, param_set_version());
}

MT_TEST(c12_malformed_sets_are_rejected)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN + 4];
	struct ps_triple triple = { P_RSSI_NETWORK, 70 };
	uint16_t len;

	boot();
	/* wrong format byte (the advertised format of Q10 was 0xC1) */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	set[PARAM_SET_POS_FORMAT] = 0xC1;
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len));
	/* count does not match the length */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	set[PARAM_SET_POS_COUNT] = 2;
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len));
	/* one byte more */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 2, OWN_TYPE, &triple, 1);
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len + 1));
	/* too short for a MAC */
	ps_challenge(challenge);
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, 10));
	/* version 0 is the firmware default, never a set */
	ps_challenge(challenge);
	len = ps_build(set, challenge, 0, OWN_TYPE, &triple, 1);
	MT_ASSERT_EQ(PARAM_RESULT_MALFORMED, submit_and_run(set, len));
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_invalid_value_rejects_the_whole_set)
{
	const struct ps_triple set_values[] = {
		{ P_RSSI_NETWORK, 70 }, { P_MOTION_ACTIVE, 2 }, { P_MAIN_LED_ACTIVE, 0 },
	};

	boot();
	ps_results_reset();
	ps_deliver(2, OWN_TYPE, set_values, ARRAY_SIZE(set_values));
	shim_run_ready_work();
	MT_ASSERT_EQ(PARAM_RESULT_VALUE, ps_result[0]);
	MT_ASSERT_EQ(P_MOTION_ACTIVE, ps_result[2]);
	MT_ASSERT_EQ(0, param_set_version());
	/* nothing applied, not even the valid values before it */
	MT_ASSERT_EQ(0, fake_peers.network_begin);
	MT_ASSERT_EQ(0, fake_peers.led_begin);
	MT_ASSERT_EQ(0, fake_peers.motion_begin);
	MT_ASSERT(shim_log_contains("parameter 0xa1 value invalid (version 2)"));
}

MT_TEST(c12_unknown_parameter_rejects_the_whole_set)
{
	MT_ASSERT_EQ(PARAM_RESULT_UNKNOWN_PARAMETER, (boot(), send(2, OWN_TYPE, 0x6F, 1)));
	MT_ASSERT_EQ(0x6F, ps_result[2]);
	MT_ASSERT_EQ(PARAM_RESULT_UNKNOWN_PARAMETER, send(3, OWN_TYPE, 0x01, 1)); /* no base */
	/* the resets are part of every set, not a parameter of one */
	MT_ASSERT_EQ(PARAM_RESULT_UNKNOWN_PARAMETER,
		     send(4, OWN_TYPE, P_NETWORK_RESET_PARAMS, 0));
	MT_ASSERT_EQ(PARAM_RESULT_UNKNOWN_PARAMETER,
		     send(5, OWN_TYPE, P_RADIO_RESET_PARAMS, 0));
	MT_ASSERT_EQ(0, param_set_version());
	MT_ASSERT_EQ(0, fake_peers.network_begin);
}

MT_TEST(c12_storage_failure_is_reported_and_the_set_stays_applied)
{
	boot();
	fake_settings_set_save_error(-EIO);
	MT_ASSERT_EQ(PARAM_RESULT_STORAGE, send(4, OWN_TYPE, P_RSSI_NETWORK, 70));
	MT_ASSERT_EQ(4, ps_result[1]);
	MT_ASSERT_EQ(4, param_set_version());
	MT_ASSERT(shim_log_contains("Parameter set version not saved"));
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c12_sha256_matches_reference),
	MT_CASE(c12_hmac_sha256_matches_rfc4231_case_2),
	MT_CASE(c12_fingerprint_of_the_test_key),
	MT_CASE(c12_set_signed_by_python_is_checked_like_the_beacon),
	MT_CASE(c12_boots_with_version_0),
	MT_CASE(c12_set_for_own_type_is_applied_saved_advertised_and_confirmed),
	MT_CASE(c12_version_kept_across_a_reboot_and_the_same_version_is_already_running),
	MT_CASE(c12_missed_version_ends_with_the_complete_newer_set),
	MT_CASE(c12_thirty_two_parameters_fit_thirty_three_do_not),
	MT_CASE(c12_every_parameter_once_is_accepted),
	MT_CASE(c12_set_for_other_type_is_rejected),
	MT_CASE(c12_lower_version_is_rejected),
	MT_CASE(c12_wrong_mac_is_rejected),
	MT_CASE(c12_changed_value_breaks_the_mac),
	MT_CASE(c12_set_signed_with_another_key_is_rejected),
	MT_CASE(c12_set_without_challenge_is_rejected),
	MT_CASE(c12_a_challenge_is_valid_once),
	MT_CASE(c12_set_for_an_earlier_challenge_is_rejected),
	MT_CASE(c12_end_of_connection_voids_the_challenge),
	MT_CASE(c12_no_random_bytes_no_challenge),
	MT_CASE(c12_second_set_while_one_is_checked_is_busy),
	MT_CASE(c12_malformed_sets_are_rejected),
	MT_CASE(c12_invalid_value_rejects_the_whole_set),
	MT_CASE(c12_unknown_parameter_rejects_the_whole_set),
	MT_CASE(c12_storage_failure_is_reported_and_the_set_stays_applied));
