#ifndef SHIM_ZEPHYR_DRIVERS_WATCHDOG_H
#define SHIM_ZEPHYR_DRIVERS_WATCHDOG_H

#include "shim_common.h"
#include <zephyr/device.h>
#include <zephyr/sys/util.h>

#define WDT_OPT_PAUSE_IN_SLEEP BIT(0)
#define WDT_OPT_PAUSE_HALTED_BY_DBG BIT(1)
#define WDT_FLAG_RESET_SOC BIT(1)

struct wdt_window {
	uint32_t min;
	uint32_t max;
};

typedef void (*wdt_callback_t)(const struct device *dev, int channel_id);

struct wdt_timeout_cfg {
	struct wdt_window window;
	wdt_callback_t callback;
	uint8_t flags;
};

int wdt_install_timeout(const struct device *dev, const struct wdt_timeout_cfg *cfg);
int wdt_setup(const struct device *dev, uint8_t options);
int wdt_feed(const struct device *dev, int channel_id);

/* Test control and record (shim_drivers.c). */
struct shim_wdt_state {
	int installs;
	uint32_t timeout_ms;
	uint8_t flags;
	int setups;
	uint8_t options;
	int feeds;
	int install_err; /* returned instead of channel 0 when non-zero */
	int setup_err;
};

extern struct shim_wdt_state shim_wdt;
void shim_wdt_reset(void);

#endif /* SHIM_ZEPHYR_DRIVERS_WATCHDOG_H */
