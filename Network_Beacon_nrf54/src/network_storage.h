#ifndef NETWORK_STORAGE_H
#define NETWORK_STORAGE_H

#include <stdbool.h>
#include <stdint.h>

#include "flash_ring_store.h"

#define NETWORK_STORAGE_CONTACT_SIZE 5
#define NETWORK_STORAGE_TOTAL_BYTES CONFIG_DSA_NETWORK_FLASH_SIZE_BYTES
/* Contacts per flash block: kept from the NVS layout (one block per 4 KiB
 * sector), so the flush thresholds and their tests stay as they are (S22).
 */
#define NETWORK_STORAGE_BLOCK_CONTACTS 804
#define NETWORK_STORAGE_BLOCK_DATA_LEN \
	(NETWORK_STORAGE_BLOCK_CONTACTS * NETWORK_STORAGE_CONTACT_SIZE)
#define NETWORK_STORAGE_BLOCK_COUNT                                        \
	FLASH_RING_STORE_SLOT_COUNT(NETWORK_STORAGE_TOTAL_BYTES,           \
				    NETWORK_STORAGE_BLOCK_CONTACTS,        \
				    NETWORK_STORAGE_CONTACT_SIZE)

int network_storage_init(void);
int network_storage_append_block(const uint8_t *data, uint16_t len);
int network_storage_peek(uint8_t *buffer, uint16_t buffer_len,
			 uint16_t *bytes_written);
int network_storage_drop(uint16_t bytes_to_drop);
int network_storage_get_contact_count(uint32_t *count);
/* True when no flash block is free, or the store cannot be read (S20). */
bool network_storage_is_full(void);
/* Contacts the flash store discarded since the last call (S6). */
uint32_t network_storage_take_discarded(void);
int network_storage_sync(void);

#endif /* NETWORK_STORAGE_H */
