#ifndef READOUT_HEADER_H_
#define READOUT_HEADER_H_

#include <stdint.h>

#include "common_include.h"

/* Readout header v2 (S6, S13, Q5): DSA_NUS_FLAG_HEADER_V2 followed by the
 * HEADER_V2_LEN payload bytes (layout in common_include.h).
 * *discarded_out is the "Contacts discarded" value written, for
 * network_discarded_contacts_reported() after "finished".
 * Returns 0, or the error of the contact count (no header without it).
 */
int readout_header_build(uint8_t out[1 + HEADER_V2_LEN], uint32_t *discarded_out);

#endif /* READOUT_HEADER_H_ */
