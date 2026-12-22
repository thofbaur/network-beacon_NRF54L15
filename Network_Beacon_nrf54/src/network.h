#ifndef NETWORK_H
#define NETWORK_H

#include <stdbool.h>
#include <stdint.h>

#define NETWORK_CONTACT_ENTRY_SIZE 5U

void network_evaluate_contact(uint8_t id, int8_t rssi, bool is_location_tag);
int network_init(void);
void network_command_begin(void);
void network_apply_command(uint8_t parameter, uint16_t value);
/* Checks one value of a parameter set without applying it: 0, -EINVAL or
 * -ENOENT (unknown parameter; the reset is not part of a set).
 */
int network_command_check(uint8_t parameter, uint16_t value);
void network_command_commit(void);
int network_params_load(void);
int network_params_save(void);
int network_contact_export_begin(uint8_t *buffer, uint16_t buffer_len,
				 uint16_t *bytes_written);
int network_contact_export_commit(void);
void network_contact_export_abort(void);
int network_sync_contact_storage(void);
/* S20: no flush while a central is connected (keeps the export and
 * the flush apart, B7); a block that became due follows when the link
 * ends. Called from nus.c on connect and disconnect.
 */
void network_set_link_active(bool active);
/* S21: the current flush_interval_s, shared with the self-report and
 * eco-log RAM buffers via ram_log_ring_config.get_flush_interval_s.
 */
uint16_t network_get_flush_interval_s(void);
#if defined(CONFIG_DSA_DEV_SYNTHETIC_CONTACTS)
void network_development_validation_append_contact(uint8_t id,
						   uint32_t uptime_s,
						   uint8_t rssi);
bool network_development_validation_flush_due(void);
#endif
int network_get_contact_count(uint32_t *count);
/* S6: contacts lost (RAM or flash full) and not yet reported. A readout
 * header reports the value; after "finished" the reported part is cleared
 * with network_discarded_contacts_reported(). */
uint32_t network_get_discarded_contacts(void);
void network_discarded_contacts_reported(uint32_t reported);

#endif /* NETWORK_H */
