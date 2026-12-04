#include <errno.h>
#include <zephyr/kernel.h>
#include <zephyr/device.h>
#include <zephyr/drivers/watchdog.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "beacon_watchdog.h"
#include "nus.h"
#include "radio.h"
#include "storage_work_queue.h"

/* Advertising must be missing in this many consecutive rounds before the
 * watchdog is starved: a mode change or the end of a link stops it for a
 * moment. */
#define RADIO_FAIL_ROUNDS 2U

static const struct device *const wdt = DEVICE_DT_GET(DT_NODELABEL(wdt31));
static int wdt_channel = -1;
static atomic_t storage_answered;
static atomic_t transfer_answered;
static uint8_t radio_fail_rounds;

static void storage_probe(struct k_work *work)
{
	ARG_UNUSED(work);
	atomic_set(&storage_answered, 1);
}

static void transfer_probe(struct k_work *work)
{
	ARG_UNUSED(work);
	atomic_set(&transfer_answered, 1);
}

static K_WORK_DEFINE(storage_probe_work, storage_probe);
static K_WORK_DEFINE(transfer_probe_work, transfer_probe);

static void round_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(round_work, round_handler);

bool beacon_watchdog_round(void)
{
	bool storage = atomic_get(&storage_answered) != 0;
	bool transfer = atomic_get(&transfer_answered) != 0;
	bool radio = radio_advertising_ok() || nus_is_connected();
	bool feed;

	if (radio) {
		radio_fail_rounds = 0U;
	} else if (radio_fail_rounds < UINT8_MAX) {
		radio_fail_rounds++;
	}
	feed = storage && transfer && radio_fail_rounds < RADIO_FAIL_ROUNDS;

	/* A probe that has not run yet stays queued; only an answered one is
	 * posted again for the next round. */
	if (storage) {
		atomic_set(&storage_answered, 0);
		(void)storage_work_submit(&storage_probe_work);
	}
	if (transfer) {
		atomic_set(&transfer_answered, 0);
		(void)nus_transfer_submit(&transfer_probe_work);
	}

	if (feed) {
		(void)wdt_feed(wdt, wdt_channel);
	} else {
		printk("Watchdog not fed: storage %s, transfer %s, advertising %s\n",
		       storage ? "ok" : "waiting", transfer ? "ok" : "waiting",
		       radio ? "ok" : "missing");
	}
	return feed;
}

static void round_handler(struct k_work *work)
{
	ARG_UNUSED(work);
	(void)beacon_watchdog_round();
	k_work_reschedule(&round_work, K_MSEC(CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS));
}

int beacon_watchdog_init(void)
{
	struct wdt_timeout_cfg cfg = {
		.window = {.min = 0U, .max = CONFIG_DSA_WATCHDOG_TIMEOUT_MS},
		.callback = NULL,
		.flags = WDT_FLAG_RESET_SOC,
	};
	int err;

	if (!device_is_ready(wdt)) {
		printk("Watchdog device not ready\n");
		return -ENODEV;
	}
	wdt_channel = wdt_install_timeout(wdt, &cfg);
	if (wdt_channel < 0) {
		printk("Watchdog timeout install failed (err %d)\n", wdt_channel);
		return wdt_channel;
	}
	/* Runs in sleep; paused only while a debugger halts the CPU (tests,
	 * bench runs). */
	err = wdt_setup(wdt, WDT_OPT_PAUSE_HALTED_BY_DBG);
	if (err) {
		printk("Watchdog setup failed (err %d)\n", err);
		return err;
	}
	/* Feed once now. A watchdog started in an earlier boot keeps running
	 * through a software or debugger reset (only power-on and its own
	 * reset stop it), and the first round comes only after the feed
	 * interval: a boot that is reset again before it (G25, 2026-12-03:
	 * a reset every 12 s) would otherwise be reset by the old count. */
	(void)wdt_feed(wdt, wdt_channel);
	atomic_set(&storage_answered, 0);
	atomic_set(&transfer_answered, 0);
	radio_fail_rounds = 0U;
	(void)storage_work_submit(&storage_probe_work);
	(void)nus_transfer_submit(&transfer_probe_work);
	k_work_reschedule(&round_work, K_MSEC(CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS));
	printk("Watchdog started: timeout %u ms, fed every %u ms\n",
	       (unsigned int)CONFIG_DSA_WATCHDOG_TIMEOUT_MS,
	       (unsigned int)CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS);
	return 0;
}
