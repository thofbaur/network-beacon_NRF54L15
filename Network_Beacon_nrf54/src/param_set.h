#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "common_include.h"

/* Parameter sets from the laptop station over a command connection
 * (Release 2.0: Q10 content, Q17 transport). Format and result codes in
 * common_include.h (PARAM_SET_*, PARAM_RESULT_*), decisions in DECISIONS.md.
 *
 * nus.c only frames: "pn" -> param_set_challenge_new(), "ps" + set ->
 * param_set_submit(). The storage work queue checks the set (format, MAC
 * over the challenge, own type, version, every value) and only then applies
 * it: every parameter back to its firmware default, then the triples; the
 * version is saved and advertised. The result goes to the callback, also on
 * the storage work queue.
 */

typedef void (*param_set_result_cb)(const uint8_t result[PARAM_SET_RESULT_LEN]);

/* Loads the stored version (0 if none). Call before advertising starts. */
int param_set_init(void);

/* Version of the set the beacon runs; 0 = firmware defaults. */
uint8_t param_set_version(void);

/* A new challenge for this connection (replaces an unused one). Returns 0,
 * or a negative error if no random bytes were available.
 */
int param_set_challenge_new(uint8_t out[PARAM_SET_CHALLENGE_LEN]);

/* The connection ended: an unused challenge is void. */
void param_set_challenge_clear(void);

/* A set as received after "ps". Takes the challenge (valid once) and queues
 * the check; done() gets the result. Returns -EBUSY if a set is still being
 * checked (the caller answers PARAM_RESULT_BUSY), else 0.
 */
int param_set_submit(const uint8_t *set, uint16_t len, param_set_result_cb done);
