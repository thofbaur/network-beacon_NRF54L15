/* Development-only synthetic validation data generator. */

#include <stdint.h>

#include <zephyr/kernel.h>
#include <zephyr/random/random.h>
#include <zephyr/sys/printk.h>

#include "development_validation.h"
#include "network.h"
#include "self_report.h"

#define SYNTHETIC_CONTACT_TIME_MAX 0x00ffffffU
/* Longest wait for one flush before the fill stops pacing (flash broken). */
#define SYNTHETIC_FLUSH_WAIT_MAX_MS 2000

#if defined(CONFIG_DSA_DEV_SYNTHETIC_CONTACTS)
/* Paced like real contacts: the fill runs in main (higher priority than the
 * storage work queue), so without waiting every flush would run only after
 * the whole fill and the RAM ring would overwrite its oldest contacts. The
 * fill waits for each due flush, so a boot with n contacts leaves exactly
 * the blocks a slow field fill would (Testsuite hil/synthetic.py).
 */
void development_validation_fill_random_contacts(uint16_t count)
{
	bool pace = true;

	for (uint16_t i = 0; i < count; i++) {
		uint8_t id = (uint8_t)((i + 1U) & UINT8_MAX);
		uint32_t uptime_s = (i + 1U) & SYNTHETIC_CONTACT_TIME_MAX;
		uint8_t rssi = 30U + (sys_rand8_get() % 70U);

		network_development_validation_append_contact(
			id, uptime_s, rssi);

		for (int waited = 0;
		     pace && network_development_validation_flush_due();
		     waited++) {
			if (waited >= SYNTHETIC_FLUSH_WAIT_MAX_MS) {
				printk("Synthetic fill: flush did not complete; "
				       "continuing without pacing\n");
				pace = false;
				break;
			}
			k_sleep(K_MSEC(1));
		}
	}

	printk("Filled network contact buffer with %u synthetic entries\n",
	       count);
}
#endif

#if defined(CONFIG_DSA_DEV_SYNTHETIC_SELF_REPORTS)
void development_validation_fill_self_reports(uint16_t count)
{
	uint32_t uptime_s = (uint32_t)k_uptime_seconds();

	for (uint16_t i = 0; i < count; i++) {
		uint32_t age_s = sys_rand32_get() & 0x00ffffffU;

		self_report_development_validation_append(uptime_s - age_s);
	}

	printk("Filled self-report buffer with %u synthetic entries\n", count);
}
#endif

#if defined(CONFIG_DSA_DEV_UPTIME_LOG)
/* Clock check (Testsuite F3, B5): the line carries the uptime at the moment
 * it is printed; the computer stamps it when it reads the line.
 */
static void uptime_log_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(uptime_log_work, uptime_log_handler);

static void uptime_log_handler(struct k_work *work)
{
	ARG_UNUSED(work);

	printk("Uptime %lld ms\n", k_uptime_get());
	k_work_reschedule(&uptime_log_work,
			  K_MSEC(CONFIG_DSA_DEV_UPTIME_LOG_INTERVAL_MS));
}

void development_validation_start_uptime_log(void)
{
	k_work_reschedule(&uptime_log_work, K_NO_WAIT);
}
#endif
