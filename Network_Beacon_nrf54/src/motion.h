#ifndef MOTION_H
#define MOTION_H

#include <stdint.h>

int motion_init(void);
void motion_command_begin(void);
void motion_apply_command(uint8_t parameter, uint16_t value);
/* Checks one value of a parameter set without applying it: 0, -EINVAL or
 * -ENOENT (unknown parameter; the reset is not part of a set).
 */
int motion_command_check(uint8_t parameter, uint16_t value);
void motion_command_commit(void);
int motion_params_load(void);
int motion_params_save(void);

#endif /* MOTION_H */
