#ifndef LED_H
#define LED_H

#include <stdint.h>

void led_init(void);
void led_signal_self_report(void);
/* Q13: three short blinks of the self-report LED. */
void led_signal_self_report_cancel(void);
void led_suspend_blinking(void);
void led_resume_blinking(void);
void led_command_begin(void);
void led_apply_command(uint8_t parameter, uint16_t value);
/* Checks one value of a parameter set without applying it: 0, -EINVAL or
 * -ENOENT (unknown parameter; the reset is not part of a set).
 */
int led_command_check(uint8_t parameter, uint16_t value);
void led_command_commit(void);
int led_params_load(void);
int led_params_save(void);

#endif /* LED_H */
