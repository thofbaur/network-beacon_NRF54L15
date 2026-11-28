#pragma once

#include <stdbool.h>
#include <stdint.h>

/* Parameter sets from the laptop station (Release 2.0, Q10): format in
 * common_include.h (PARAM_SET_*), decisions in DECISIONS.md.
 *
 * The scan callback offers every advertisement that is not a known
 * beacon's; param_set_offer() keeps the cheap checks there (format, own
 * type, a higher version, not the same packet as the last one queued) and
 * queues the rest. The storage work queue checks the MAC and applies the
 * set: every parameter back to its firmware default, then the triples,
 * then the version is saved and advertised.
 */

/* Loads the stored version (0 if none). Call before advertising starts. */
int param_set_init(void);

/* Version of the set the beacon runs; 0 = firmware defaults. */
uint8_t param_set_version(void);

/* Manufacturer data of an advertisement (company ID first). Returns true if
 * it was queued for the MAC check. Safe to call from the scan callback.
 */
bool param_set_offer(const uint8_t *mfg, uint8_t len);
