#ifndef SHIM_ZEPHYR_DRIVERS_HWINFO_H
#define SHIM_ZEPHYR_DRIVERS_HWINFO_H

#include "shim_common.h"
#include <zephyr/sys/util.h>

#define RESET_PIN BIT(0)
#define RESET_SOFTWARE BIT(1)
#define RESET_BROWNOUT BIT(2)
#define RESET_POR BIT(3)
#define RESET_WATCHDOG BIT(4)
#define RESET_DEBUG BIT(5)
#define RESET_SECURITY BIT(6)
#define RESET_LOW_POWER_WAKE BIT(7)
#define RESET_CPU_LOCKUP BIT(8)

int hwinfo_get_reset_cause(uint32_t *cause);
int hwinfo_clear_reset_cause(void);

/* Test control (shim_drivers.c): the cause the next read returns. */
struct shim_hwinfo_state {
	uint32_t cause;
	int get_err;
	int clears;
};

extern struct shim_hwinfo_state shim_hwinfo;
void shim_hwinfo_reset(void);

#endif /* SHIM_ZEPHYR_DRIVERS_HWINFO_H */
