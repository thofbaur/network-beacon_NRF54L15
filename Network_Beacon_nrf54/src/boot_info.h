#ifndef BOOT_INFO_H_
#define BOOT_INFO_H_

#include <stdint.h>

/* S6: boot count and reset cause of the current boot.
 * boot_info_init() runs once early in main(): it reads and clears the
 * hardware reset cause and increments the stored boot count (one settings
 * write per boot). Without storage the count stays 0 for this boot.
 */
int boot_info_init(void);
uint16_t boot_info_count(void);
/* RESET_CAUSE_* (common_include.h) */
uint8_t boot_info_reset_cause(void);
/* Maps hwinfo RESET_* bits to one RESET_CAUSE_* value (unit tests). */
uint8_t boot_info_cause_from_hwinfo(uint32_t hwinfo_cause);

#endif /* BOOT_INFO_H_ */
