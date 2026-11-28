/*
 * Builds parameter sets as the laptop station sends them (Release 2.0, Q10;
 * format in shared/common_include.h), signed with the test fleet key
 * (configs/test_fleet_key.conf: bytes 00..0f), and delivers them from an
 * address that is not a known beacon (the laptop's rotating address).
 */
#ifndef PARAM_SET_HELPER_H
#define PARAM_SET_HELPER_H

#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>

#include "command_auth.h"
#include "common_include.h"

static const uint8_t test_fleet_key[COMMAND_AUTH_KEY_LEN] = {
	0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07,
	0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
};

static const bt_addr_le_t laptop_addr = {
	.type = BT_ADDR_LE_RANDOM,
	.a = { .val = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66 } },
};

struct ps_triple {
	uint8_t parameter;
	uint16_t value;
};

/* Writes the manufacturer data of a set into out (PARAM_SET_MAX_LEN
 * bytes) and returns its length.
 */
static inline uint8_t ps_build(uint8_t *out, uint8_t version, uint8_t type,
			       const struct ps_triple *triples, uint8_t count)
{
	uint8_t digest[COMMAND_AUTH_SHA256_LEN];
	uint8_t pos = 0;

	out[pos++] = (uint8_t)(PARAM_SET_COMPANY_ID & 0xFF);
	out[pos++] = (uint8_t)(PARAM_SET_COMPANY_ID >> 8);
	out[pos++] = PARAM_SET_MARKER;
	out[pos++] = version;
	out[pos++] = type;
	for (uint8_t i = 0; i < count; i++) {
		out[pos++] = triples[i].parameter;
		out[pos++] = (uint8_t)(triples[i].value >> 8);
		out[pos++] = (uint8_t)triples[i].value;
	}
	command_auth_hmac_sha256(test_fleet_key, sizeof(test_fleet_key), out, pos,
				 digest);
	memcpy(&out[pos], digest, PARAM_SET_MAC_LEN);
	return (uint8_t)(pos + PARAM_SET_MAC_LEN);
}

/* Delivers raw manufacturer data without a name from the laptop. */
static inline void ps_deliver_raw(const uint8_t *mfg, uint8_t len)
{
	uint8_t ad[64];
	uint16_t ad_len = shim_bt_build_adv(ad, sizeof(ad), NULL, mfg, len);

	MT_ASSERT(ad_len > 0);
	MT_ASSERT(shim_bt_deliver_adv(&laptop_addr, -40, ad, ad_len));
}

static inline void ps_deliver(uint8_t version, uint8_t type,
			      const struct ps_triple *triples, uint8_t count)
{
	uint8_t mfg[PARAM_SET_MAX_LEN + 3];
	uint8_t len = ps_build(mfg, version, type, triples, count);

	ps_deliver_raw(mfg, len);
}

#endif
