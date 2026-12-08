#ifndef SELF_REPORT_H
#define SELF_REPORT_H

#include <stdbool.h>
#include <stdint.h>

#include "common_include.h"

/* [kind][24-bit time] (Q13), SELF_REPORT_V2_* in common_include.h. */
#define SELF_REPORT_ENTRY_SIZE ((uint16_t)SELF_REPORT_V2_ENTRY_LEN)

int self_report_init(void);
int self_report_export_begin(uint8_t *buffer, uint16_t buffer_len,
			     uint16_t *bytes_written);
int self_report_export_commit(void);
void self_report_export_abort(void);
int self_report_sync_storage(void);
/* S20: no flush while a central is connected (keeps the export and
 * the flush apart, B7); a block that became due follows when the link
 * ends. Called from nus.c on connect and disconnect.
 */
void self_report_set_link_active(bool active);
int self_report_get_count(uint16_t *count);
#if defined(CONFIG_DSA_DEV_SYNTHETIC_SELF_REPORTS)
void self_report_development_validation_append(uint32_t uptime_s);
#endif

#endif /* SELF_REPORT_H */
