#ifndef SELF_REPORT_STORAGE_H
#define SELF_REPORT_STORAGE_H

#include <stdbool.h>
#include <stdint.h>

#define SELF_REPORT_STORAGE_BLOCK_ENTRIES 64U
#define SELF_REPORT_STORAGE_BLOCK_COUNT                                  \
	FLASH_RING_STORE_SLOT_COUNT(CONFIG_DSA_SELF_REPORT_FLASH_SIZE_BYTES, \
				    SELF_REPORT_STORAGE_BLOCK_ENTRIES, SELF_REPORT_ENTRY_SIZE)

int self_report_storage_init(void);
int self_report_storage_append(const uint8_t *reports, uint16_t report_count);
int self_report_storage_peek(uint8_t *buffer, uint16_t buffer_len,
			     uint16_t *bytes_written);
int self_report_storage_drop(uint16_t report_count, bool *block_retired);
int self_report_storage_sync(void);
int self_report_storage_get_count(uint32_t *count);
int self_report_storage_is_full(bool *full);

#endif /* SELF_REPORT_STORAGE_H */
