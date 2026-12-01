/*
 * Builds parameter sets as the laptop station sends them over a command
 * connection (Release 2.0: Q10 content, Q17 transport; format in
 * shared/common_include.h), signed with the test fleet key
 * (configs/test_fleet_key.conf: bytes 00..0f) over the beacon's challenge,
 * and hands them to param_set.c the way nus.c does for "pn" and "ps".
 */
#ifndef PARAM_SET_HELPER_H
#define PARAM_SET_HELPER_H

#include <string.h>

#include "command_auth.h"
#include "common_include.h"
#include "param_set.h"

static const uint8_t test_fleet_key[COMMAND_AUTH_KEY_LEN] = {
	0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
	0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
};

struct ps_triple {
	uint8_t parameter;
	uint16_t value;
};

/* The last result param_set.c reported, and how many it reported. */
static uint8_t ps_result[PARAM_SET_RESULT_LEN];
static int ps_results;

static inline void ps_capture(const uint8_t result[PARAM_SET_RESULT_LEN])
{
	memcpy(ps_result, result, PARAM_SET_RESULT_LEN);
	ps_results++;
}

static inline void ps_results_reset(void)
{
	memset(ps_result, 0xEE, sizeof(ps_result));
	ps_results = 0;
}

/* MAC of a set body (format byte up to the last triple) over a challenge. */
static inline void ps_mac(uint8_t out[PARAM_SET_MAC_LEN], const uint8_t *key,
			  const uint8_t challenge[PARAM_SET_CHALLENGE_LEN],
			  const uint8_t *body, uint16_t body_len)
{
	uint8_t msg[PARAM_SET_MAC_LABEL_LEN + PARAM_SET_CHALLENGE_LEN + PARAM_SET_MAX_LEN];
	uint8_t digest[COMMAND_AUTH_SHA256_LEN];

	memcpy(msg, PARAM_SET_MAC_LABEL, PARAM_SET_MAC_LABEL_LEN);
	memcpy(&msg[PARAM_SET_MAC_LABEL_LEN], challenge, PARAM_SET_CHALLENGE_LEN);
	memcpy(&msg[PARAM_SET_MAC_LABEL_LEN + PARAM_SET_CHALLENGE_LEN], body, body_len);
	command_auth_hmac_sha256(key, COMMAND_AUTH_KEY_LEN, msg,
				 PARAM_SET_MAC_LABEL_LEN + PARAM_SET_CHALLENGE_LEN + body_len,
				 digest);
	memcpy(out, digest, PARAM_SET_MAC_LEN);
}

/* Writes a set (the bytes after "ps") into out and returns its length.
 * count may exceed PARAM_SET_MAX_TRIPLES: out must then be large enough.
 */
static inline uint16_t ps_build(uint8_t *out, const uint8_t challenge[PARAM_SET_CHALLENGE_LEN],
				uint8_t version, uint8_t type,
				const struct ps_triple *triples, uint8_t count)
{
	uint16_t pos = 0;

	out[pos++] = PARAM_SET_FORMAT;
	out[pos++] = type;
	out[pos++] = version;
	out[pos++] = count;
	for (uint8_t i = 0; i < count; i++) {
		out[pos++] = triples[i].parameter;
		out[pos++] = (uint8_t)(triples[i].value >> 8);
		out[pos++] = (uint8_t)triples[i].value;
	}
	ps_mac(&out[pos], test_fleet_key, challenge, out, pos);
	return (uint16_t)(pos + PARAM_SET_MAC_LEN);
}

/* "pn": a challenge from the beacon. */
static inline void ps_challenge(uint8_t challenge[PARAM_SET_CHALLENGE_LEN])
{
	MT_ASSERT_EQ(0, param_set_challenge_new(challenge));
}

/* "ps" with raw bytes. */
static inline int ps_submit_raw(const uint8_t *set, uint16_t len)
{
	return param_set_submit(set, len, ps_capture);
}

/* "pn", then "ps" with the signed set: as the station does it. The check
 * runs on the storage work queue (shim_run_ready_work()).
 */
static inline void ps_deliver(uint8_t version, uint8_t type,
			      const struct ps_triple *triples, uint8_t count)
{
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint8_t set[PARAM_SET_MAX_LEN + 3 * 4];
	uint16_t len;

	ps_challenge(challenge);
	len = ps_build(set, challenge, version, type, triples, count);
	MT_ASSERT_EQ(0, ps_submit_raw(set, len));
}

#endif
