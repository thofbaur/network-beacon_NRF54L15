#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Authentication of parameter sets from the laptop station (Release 2.0,
 * Q10): HMAC-SHA256 with the 128-bit fleet key (CONFIG_DSA_FLEET_KEY),
 * truncated to the first PARAM_SET_MAC_LEN bytes. Software SHA-256: one MAC
 * per received set, the same code in the host tests. See DECISIONS.md.
 */

#define COMMAND_AUTH_KEY_LEN		16
#define COMMAND_AUTH_SHA256_LEN		32
#define COMMAND_AUTH_FINGERPRINT_LEN	4

/* Parses CONFIG_DSA_FLEET_KEY (32 hex digits). Returns -EINVAL if it is
 * not a key; command_auth_check() then rejects everything.
 */
int command_auth_init(void);

/* First 4 bytes of SHA-256(key): printed at boot, shown by the station. */
const uint8_t *command_auth_fingerprint(void);

/* True if mac (mac_len bytes) equals the first mac_len bytes of
 * HMAC-SHA256(key, msg). Compares in constant time.
 */
bool command_auth_check(const uint8_t *msg, size_t len, const uint8_t *mac,
			size_t mac_len);

/* Building blocks, also used by the host tests. */
void command_auth_sha256(const uint8_t *data, size_t len,
			 uint8_t out[COMMAND_AUTH_SHA256_LEN]);
void command_auth_hmac_sha256(const uint8_t *key, size_t key_len,
			      const uint8_t *msg, size_t len,
			      uint8_t out[COMMAND_AUTH_SHA256_LEN]);
