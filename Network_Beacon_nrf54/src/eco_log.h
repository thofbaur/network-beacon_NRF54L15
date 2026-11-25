#ifndef ECO_LOG_H
#define ECO_LOG_H

#include <stdint.h>

#define ECO_LOG_ENTRY_SIZE 6U

int eco_log_init(void);
void eco_log_enter(void);
void eco_log_leave(void);
int eco_log_export_begin(uint8_t *buffer, uint16_t buffer_len,
			 uint16_t *bytes_written);
int eco_log_export_commit(void);
void eco_log_export_abort(void);
int eco_log_sync_storage(void);
/* S20: no flush while a central is connected (keeps the export and
 * the flush apart, B7); a block that became due follows when the link
 * ends. Called from nus.c on connect and disconnect.
 */
void eco_log_set_link_active(bool active);
int eco_log_get_count(uint16_t *count);

#endif /* ECO_LOG_H */
