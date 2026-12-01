#ifndef RADIO_H
#define RADIO_H

#include <stdbool.h>
#include <stdint.h>

int radio_init(void);
int radio_start(void);
int radio_params_load(void);
int radio_params_save(void);
void radio_command_begin(void);
void radio_command_commit(void);
/* Checks a complete set of count (parameter, be16 value) triples against
 * the firmware defaults without applying anything: 0, -ENOENT (unknown
 * parameter), -EINVAL (value, or radio values that do not fit together),
 * -EBADMSG (a parameter twice). *bad_parameter names the parameter.
 */
int radio_check_parameter_set(const uint8_t *triples, uint8_t count,
			      uint8_t *bad_parameter);
/* Firmware defaults, then the triples (param_set.c, after
 * radio_check_parameter_set() and the MAC and version checks).
 */
void radio_apply_parameter_set(const uint8_t *triples, uint8_t count);
int adv_update(void);
void radio_schedule_status_update(void);
void radio_set_eco_override(bool active);
/* True while the last advertising start succeeded (a connection keeps it;
 * a failed restart clears it). Checked by the S2 watchdog. */
bool radio_advertising_ok(void);

#endif /* RADIO_H */
