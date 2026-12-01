#include <errno.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/sys/printk.h>

#include "boot_info.h"
#include "common_include.h"
#include "param_storage.h"

#define BOOT_COUNT_STORAGE_KEY "dsa/boot_count"

static uint16_t boot_count;
static uint8_t reset_cause = RESET_CAUSE_UNKNOWN;

uint8_t boot_info_cause_from_hwinfo(uint32_t hwinfo_cause)
{
	if (hwinfo_cause & RESET_WATCHDOG) {
		return RESET_CAUSE_WATCHDOG;
	}
	if (hwinfo_cause & RESET_CPU_LOCKUP) {
		return RESET_CAUSE_LOCKUP;
	}
	if (hwinfo_cause & RESET_BROWNOUT) {
		return RESET_CAUSE_BROWNOUT;
	}
	if (hwinfo_cause & RESET_SOFTWARE) {
		return RESET_CAUSE_SOFTWARE;
	}
	if (hwinfo_cause & RESET_PIN) {
		return RESET_CAUSE_PIN;
	}
	if (hwinfo_cause & RESET_DEBUG) {
		return RESET_CAUSE_DEBUG;
	}
	if (hwinfo_cause & RESET_LOW_POWER_WAKE) {
		return RESET_CAUSE_WAKE;
	}
	if (hwinfo_cause & RESET_POR) {
		return RESET_CAUSE_POWER_ON;
	}
	/* The nRF reports no bit after a plain power-on. */
	return hwinfo_cause == 0U ? RESET_CAUSE_POWER_ON : RESET_CAUSE_UNKNOWN;
}

int boot_info_init(void)
{
	uint32_t cause = 0U;
	uint16_t stored = 0U;
	int err;

	err = hwinfo_get_reset_cause(&cause);
	if (err == 0) {
		reset_cause = boot_info_cause_from_hwinfo(cause);
		(void)hwinfo_clear_reset_cause();
	} else {
		reset_cause = RESET_CAUSE_UNKNOWN;
	}

	err = param_storage_load(BOOT_COUNT_STORAGE_KEY, &stored, sizeof(stored));
	if (err && err != -ENOENT) {
		printk("Boot count unreadable (err %d), counting from 0\n", err);
		stored = 0U;
	} else if (err == -ENOENT) {
		stored = 0U;
	}
	boot_count = stored < UINT16_MAX ? stored + 1U : UINT16_MAX;
	err = param_storage_save(BOOT_COUNT_STORAGE_KEY, &boot_count, sizeof(boot_count));
	if (err) {
		printk("Boot count not saved (err %d)\n", err);
	}
	printk("Boot %u, reset cause %u (hwinfo 0x%08x)\n", (unsigned int)boot_count,
	       (unsigned int)reset_cause, (unsigned int)cause);
	return err;
}

uint16_t boot_info_count(void)
{
	return boot_count;
}

uint8_t boot_info_reset_cause(void)
{
	return reset_cause;
}
