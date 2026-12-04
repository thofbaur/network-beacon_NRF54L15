/*
 * C13 - beacon_watchdog.c (S2): the watchdog is set up to run in sleep
 * (paused only while a debugger halts the CPU) with the configured
 * timeout, and fed only while the storage queue and the NUS transfer queue
 * answer their probe work items and advertising runs (or a connection is
 * up). See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/drivers/watchdog.h>
#include <zephyr/kernel.h>

#include "beacon_watchdog.h"
#include "fake_peers.h"
#include "minitest.h"
#include "storage_work_queue.h"

static void setup(void)
{
	shim_work_reset();
	shim_set_uptime_ms(0);
	shim_generic_device.ready = true;
	shim_wdt_reset();
	fake_peers_reset();
	fake_peers.advertising_ok = true;
	MT_ASSERT_EQ(0, storage_work_queue_init());
}

/* Init: it feeds once at once (a count left running by an earlier boot,
 * G25); the feed counter then starts at 0 for the rounds. */
static void init_ok(void)
{
	MT_ASSERT_EQ(0, beacon_watchdog_init());
	MT_ASSERT_EQ(1, shim_wdt.feeds);
	shim_wdt.feeds = 0;
}

/* Init and let both queues answer their first probe. */
static void start(void)
{
	init_ok();
	shim_run_ready_work();
}

MT_TEST(c13_init_runs_in_sleep_with_the_configured_timeout)
{
	setup();
	MT_ASSERT_EQ(0, beacon_watchdog_init());
	MT_ASSERT_EQ(1, shim_wdt.installs);
	MT_ASSERT_EQ(CONFIG_DSA_WATCHDOG_TIMEOUT_MS, shim_wdt.timeout_ms);
	MT_ASSERT_EQ(60000, CONFIG_DSA_WATCHDOG_TIMEOUT_MS);
	MT_ASSERT(shim_wdt.flags & WDT_FLAG_RESET_SOC);
	MT_ASSERT_EQ(1, shim_wdt.setups);
	MT_ASSERT(shim_wdt.options & WDT_OPT_PAUSE_HALTED_BY_DBG);
	MT_ASSERT_EQ(0, shim_wdt.options & WDT_OPT_PAUSE_IN_SLEEP);
	/* a feed round leaves room for missed rounds within the timeout */
	MT_ASSERT(CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS * 4 <= CONFIG_DSA_WATCHDOG_TIMEOUT_MS);
}

MT_TEST(c13_init_feeds_once_at_start)
{
	/* G25 (2026-12-03): the watchdog keeps counting through a software or
	 * debugger reset; without a feed at start a boot shorter than the feed
	 * interval was reset by the count of an earlier boot. */
	setup();
	MT_ASSERT_EQ(0, beacon_watchdog_init());
	MT_ASSERT_EQ(1, shim_wdt.feeds);
}

MT_TEST(c13_init_fails_without_the_device_or_on_driver_errors)
{
	setup();
	shim_generic_device.ready = false;
	MT_ASSERT_EQ(-ENODEV, beacon_watchdog_init());
	MT_ASSERT_EQ(0, shim_wdt.installs);

	setup();
	shim_wdt.install_err = -ENOMEM;
	MT_ASSERT_EQ(-ENOMEM, beacon_watchdog_init());

	setup();
	shim_wdt.setup_err = -EIO;
	MT_ASSERT_EQ(-EIO, beacon_watchdog_init());
}

MT_TEST(c13_fed_when_queues_answer_and_advertising_runs)
{
	setup();
	start();
	MT_ASSERT(beacon_watchdog_round());
	MT_ASSERT_EQ(1, shim_wdt.feeds);
	/* the probes are posted again and answer again */
	shim_run_ready_work();
	MT_ASSERT(beacon_watchdog_round());
	MT_ASSERT_EQ(2, shim_wdt.feeds);
}

MT_TEST(c13_not_fed_before_the_probes_ran)
{
	setup();
	init_ok();
	MT_ASSERT(!beacon_watchdog_round());
	MT_ASSERT_EQ(0, shim_wdt.feeds);
}

MT_TEST(c13_hung_transfer_queue_starves_the_watchdog)
{
	setup();
	fake_peers.nus_transfer_hung = true;
	start();
	for (int round = 0; round < 5; round++) {
		MT_ASSERT(!beacon_watchdog_round());
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(0, shim_wdt.feeds);
	/* the unanswered probe is not posted again while it waits */
	MT_ASSERT_EQ(1, fake_peers.nus_transfer_submits);
}

MT_TEST(c13_a_late_probe_answer_feeds_again)
{
	setup();
	init_ok();
	/* a long readout: the transfer queue answers only after two rounds */
	MT_ASSERT(!beacon_watchdog_round());
	MT_ASSERT(!beacon_watchdog_round());
	shim_run_ready_work();
	MT_ASSERT(beacon_watchdog_round());
	MT_ASSERT_EQ(1, shim_wdt.feeds);
}

MT_TEST(c13_advertising_must_be_missing_twice)
{
	setup();
	start();
	fake_peers.advertising_ok = false;
	MT_ASSERT(beacon_watchdog_round()); /* first round: a mode change */
	shim_run_ready_work();
	MT_ASSERT(!beacon_watchdog_round());
	shim_run_ready_work();
	MT_ASSERT(!beacon_watchdog_round());
	shim_run_ready_work();
	fake_peers.advertising_ok = true;
	MT_ASSERT(beacon_watchdog_round());
	MT_ASSERT_EQ(2, shim_wdt.feeds);
}

MT_TEST(c13_a_connection_counts_as_advertising)
{
	setup();
	start();
	fake_peers.advertising_ok = false;
	fake_peers.nus_connected = true;
	for (int round = 0; round < 4; round++) {
		MT_ASSERT(beacon_watchdog_round());
		shim_run_ready_work();
	}
}

MT_TEST(c13_rounds_run_periodically)
{
	setup();
	start();
	for (int round = 1; round <= 4; round++) {
		shim_advance_ms(CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS);
		shim_run_ready_work();
		MT_ASSERT_EQ(round, shim_wdt.feeds);
	}
}

MT_MAIN(
	MT_CASE(c13_init_runs_in_sleep_with_the_configured_timeout),
	MT_CASE(c13_init_feeds_once_at_start),
	MT_CASE(c13_init_fails_without_the_device_or_on_driver_errors),
	MT_CASE(c13_fed_when_queues_answer_and_advertising_runs),
	MT_CASE(c13_not_fed_before_the_probes_ran),
	MT_CASE(c13_hung_transfer_queue_starves_the_watchdog),
	MT_CASE(c13_a_late_probe_answer_feeds_again),
	MT_CASE(c13_advertising_must_be_missing_twice),
	MT_CASE(c13_a_connection_counts_as_advertising),
	MT_CASE(c13_rounds_run_periodically))
