/*
 * C4 - self_report.c and eco_log.c on top of the real ram_log_ring.c,
 * *_storage.c and flash_ring_store.c: button debounce/long-press, 24-bit
 * timestamps, eco session pairing, flush/export ordering and the
 * storage-full signal. See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/drivers/flash.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>

#include "common_include.h"
#include "device.h"
#include "eco_log.h"
#include "eco_log_storage.h"
#include "fake_flash.h"
#include "fake_peers.h"
#include "flash_ring_store.h"
#include "minitest.h"
#include "self_report.h"
#include "self_report_storage.h"

#define BUTTON_PIN 20 /* button0 in the host devicetree shim */
#define DEBOUNCE_MS 40
#define LONG_PRESS_MS CONFIG_DSA_SELF_REPORT_LONG_PRESS_MS

static void setup(void)
{
	fake_flash_reset_all();
	fake_peers_reset();
	shim_gpio_reset();
	shim_work_reset();
	shim_set_uptime_ms(0);
	shim_log_clear();
	shim_flash_set_page_info_error(0);
	device_set_radio_status(0);
	device_set_storage_fault(0xFFFFFFFFU, false);
	device_set_storage_full(0xFFFFFFFFU, false);
}

static uint16_t self_reports(void)
{
	uint16_t count = 0;

	MT_ASSERT_EQ(0, self_report_get_count(&count));
	return count;
}

static uint16_t eco_entries(void)
{
	uint16_t count = 0;

	MT_ASSERT_EQ(0, eco_log_get_count(&count));
	return count;
}

static void press(void)
{
	shim_gpio_set_input(BUTTON_PIN, 1);
	shim_gpio_fire(BUTTON_PIN);
}

static void release(void)
{
	shim_gpio_set_input(BUTTON_PIN, 0);
	shim_gpio_fire(BUTTON_PIN);
}

/* ---- self-report ------------------------------------------------------- */

MT_TEST(c4_long_press_records_one_self_report)
{
	uint8_t buf[30];
	uint16_t written;

	MT_ASSERT_EQ(0, self_report_init());
	shim_advance_ms(100000);
	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS);
	MT_ASSERT_EQ(1, self_reports());
	MT_ASSERT_EQ(1, fake_peers.led_self_report_signals);
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(4, written);
	MT_ASSERT_EQ(SELF_REPORT_KIND_REPORT, buf[0]);
	MT_ASSERT_EQ((100000 + DEBOUNCE_MS + LONG_PRESS_MS) / 1000, sys_get_be24(&buf[1]));
}

MT_TEST(c4_short_press_records_nothing)
{
	MT_ASSERT_EQ(0, self_report_init());
	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS / 2);
	release();
	shim_advance_ms(DEBOUNCE_MS + 2 * LONG_PRESS_MS);
	MT_ASSERT_EQ(0, self_reports());
}

MT_TEST(c4_bouncing_contact_is_debounced)
{
	MT_ASSERT_EQ(0, self_report_init());
	for (int i = 0; i < 5; i++) {
		press();
		shim_advance_ms(5);
		release();
		shim_advance_ms(5);
	}
	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS);
	MT_ASSERT_EQ(1, self_reports());
}

MT_TEST(c4_holding_button_records_only_once)
{
	MT_ASSERT_EQ(0, self_report_init());
	press();
	shim_advance_ms(DEBOUNCE_MS + 5 * LONG_PRESS_MS);
	MT_ASSERT_EQ(1, self_reports());
}

MT_TEST(c4_button_held_at_boot_records_after_long_press)
{
	shim_gpio_set_input(BUTTON_PIN, 1);
	MT_ASSERT_EQ(0, self_report_init());
	shim_advance_ms(LONG_PRESS_MS);
	MT_ASSERT_EQ(1, self_reports());
}

MT_TEST(c4_self_report_time_is_low_24_bits)
{
	uint8_t buf[4];
	uint16_t written;

	MT_ASSERT_EQ(0, self_report_init());
	self_report_development_validation_append(0x01000010U);
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(0x10, sys_get_be24(&buf[1]));
}

MT_TEST(c4_self_reports_flush_to_flash_and_export_in_order)
{
	uint8_t buf[240];
	uint32_t next = 0;
	uint16_t written;

	MT_ASSERT_EQ(0, self_report_init());
	for (uint32_t i = 0; i < 300; i++) {
		self_report_development_validation_append(i);
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(300, self_reports());
	for (;;) {
		MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
		if (written == 0) {
			break;
		}
		for (uint16_t off = 0; off < written; off += SELF_REPORT_ENTRY_SIZE) {
			MT_ASSERT_EQ(SELF_REPORT_KIND_REPORT, buf[off]);
			MT_ASSERT_EQ(next, sys_get_be24(&buf[off + 1]));
			next++;
		}
		MT_ASSERT_EQ(0, self_report_export_commit());
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(300, next);
	MT_ASSERT_EQ(0, self_reports());
}

MT_TEST(c4_report_during_full_export_is_not_signalled)
{
	uint8_t buf[4];
	uint16_t written;

	MT_ASSERT_EQ(0, self_report_init());
	for (uint32_t i = 0; i < CONFIG_DSA_SELF_REPORT_RING_COUNT; i++) {
		self_report_development_validation_append(i);
	}
	fake_peers.led_self_report_signals = 0;
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS);
	MT_ASSERT_EQ(0, fake_peers.led_self_report_signals);
}

MT_TEST(c4_self_report_storage_full_is_signalled)
{
	MT_ASSERT_EQ(0, self_report_init());
	for (uint32_t i = 0; i < SELF_REPORT_STORAGE_BLOCK_COUNT * 64 + CONFIG_DSA_SELF_REPORT_RING_COUNT + 200; i++) {
		self_report_development_validation_append(i);
		shim_run_ready_work();
	}
	MT_ASSERT_MSG(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL,
		      "self-reports were discarded (%u kept of %u) but the storage-full "
		      "bit is not set", self_reports(),
		      SELF_REPORT_STORAGE_BLOCK_COUNT * 64 + CONFIG_DSA_SELF_REPORT_RING_COUNT + 200);
}

MT_TEST(c4_self_report_sets_pending_bit_until_exported)
{
	uint8_t buf[30];
	uint16_t written;
	uint32_t updates;

	MT_ASSERT_EQ(0, self_report_init());
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING));
	updates = fake_peers.radio_status_updates;
	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS);
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING);
	MT_ASSERT_EQ(updates + 1, fake_peers.radio_status_updates);
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	self_report_export_abort();
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING);
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(4, written);
	MT_ASSERT_EQ(0, self_report_export_commit());
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING));
	MT_ASSERT_EQ(updates + 2, fake_peers.radio_status_updates);
}

MT_TEST(c4_partial_export_keeps_pending_bit)
{
	uint8_t buf[240];
	uint16_t written;

	MT_ASSERT_EQ(0, self_report_init());
	for (uint32_t i = 0; i < 300; i++) {
		self_report_development_validation_append(i);
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT(written > 0);
	MT_ASSERT_EQ(0, self_report_export_commit());
	MT_ASSERT(self_reports() > 0);
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING);
	for (;;) {
		MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
		if (written == 0) {
			break;
		}
		MT_ASSERT_EQ(0, self_report_export_commit());
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(0, self_reports());
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING));
}

/* Reports kept in flash from before a reboot: the bit is set at init,
 * before the first advertisement. A case runs in its own process, so the
 * store is filled before self_report_init() instead of across a reboot.
 */
MT_TEST(c4_self_reports_in_flash_set_pending_bit_at_init)
{
	uint8_t reports[CONFIG_DSA_SELF_REPORT_FLUSH_BATCH * SELF_REPORT_ENTRY_SIZE] = { 0 };

	/* The store takes whole flush batches only. */
	MT_ASSERT_EQ(0, self_report_storage_append(reports, CONFIG_DSA_SELF_REPORT_FLUSH_BATCH));
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING));
	MT_ASSERT_EQ(0, self_report_init());
	MT_ASSERT_EQ(CONFIG_DSA_SELF_REPORT_FLUSH_BATCH, self_reports());
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING);
}

/* ---- cancel window (Q13) ----------------------------------------------- */

#define WINDOW_MS (CONFIG_DSA_SELF_REPORT_CANCEL_WINDOW_S * 1000)
#define SPAN_MS CONFIG_DSA_SELF_REPORT_CANCEL_SPAN_MS

struct sr_entry {
	uint8_t kind;
	uint32_t time;
};

/* A 3 s press; returns the uptime (s) a report made by it carries. */
static uint32_t long_press(void)
{
	uint32_t at;

	press();
	shim_advance_ms(DEBOUNCE_MS + LONG_PRESS_MS);
	at = (uint32_t)k_uptime_seconds();
	release();
	shim_advance_ms(DEBOUNCE_MS + 10);
	return at;
}

/* A short push: about 200 ms from press to the next possible press. */
static void push(void)
{
	press();
	shim_advance_ms(DEBOUNCE_MS + 60);
	release();
	shim_advance_ms(DEBOUNCE_MS + 60);
}

/* Every stored entry, without taking it out of the store. */
static int entries(struct sr_entry *out, int max)
{
	uint8_t buf[60 * SELF_REPORT_ENTRY_SIZE];
	uint16_t written = 0;
	int n = 0;

	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	for (uint16_t off = 0; off < written && n < max; off += SELF_REPORT_ENTRY_SIZE) {
		out[n].kind = buf[off];
		out[n].time = sys_get_be24(&buf[off + 1]);
		n++;
	}
	self_report_export_abort();
	return n;
}

MT_TEST(c4_three_pushes_in_the_window_cancel_the_report)
{
	struct sr_entry e[8];
	uint32_t at;

	MT_ASSERT_EQ(0, self_report_init());
	shim_advance_ms(100000);
	at = long_press();
	shim_advance_ms(2000);
	push();
	push();
	push();
	MT_ASSERT_EQ(2, entries(e, 8));
	MT_ASSERT_EQ(SELF_REPORT_KIND_REPORT, e[0].kind);
	MT_ASSERT_EQ(at, e[0].time);
	MT_ASSERT_EQ(SELF_REPORT_KIND_CANCEL, e[1].kind);
	MT_ASSERT_EQ(at, e[1].time);
	MT_ASSERT_EQ(1, fake_peers.led_self_report_signals);
	MT_ASSERT_EQ(1, fake_peers.led_self_report_cancel_signals);
	/* The window closed with the cancel: a new report at once, and more
	 * pushes do not cancel twice.
	 */
	push();
	push();
	push();
	MT_ASSERT_EQ(2, entries(e, 8));
	at = long_press();
	MT_ASSERT_EQ(3, entries(e, 8));
	MT_ASSERT_EQ(SELF_REPORT_KIND_REPORT, e[2].kind);
	MT_ASSERT_EQ(at, e[2].time);
}

MT_TEST(c4_pushes_spread_over_more_than_the_span_do_not_cancel)
{
	struct sr_entry e[8];

	MT_ASSERT_EQ(0, self_report_init());
	(void)long_press();
	/* Pushes 1.1 s apart: any three span 2.2 s. */
	for (int i = 0; i < 4; i++) {
		push();
		shim_advance_ms(1100 - 200);
	}
	MT_ASSERT_EQ(1, entries(e, 8));
	MT_ASSERT_EQ(0, fake_peers.led_self_report_cancel_signals);
	/* The last of them and two quick ones: within 2 s, cancel. */
	push();
	push();
	MT_ASSERT_EQ(2, entries(e, 8));
	MT_ASSERT_EQ(SELF_REPORT_KIND_CANCEL, e[1].kind);
}

MT_TEST(c4_pushes_after_the_window_do_nothing)
{
	struct sr_entry e[8];

	MT_ASSERT_EQ(0, self_report_init());
	(void)long_press();
	shim_advance_ms(WINDOW_MS);
	push();
	push();
	push();
	MT_ASSERT_EQ(1, entries(e, 8));
	MT_ASSERT_EQ(SELF_REPORT_KIND_REPORT, e[0].kind);
	MT_ASSERT_EQ(0, fake_peers.led_self_report_cancel_signals);
}

MT_TEST(c4_long_press_in_the_window_is_ignored)
{
	struct sr_entry e[8];
	uint32_t at;

	MT_ASSERT_EQ(0, self_report_init());
	(void)long_press();
	shim_advance_ms(5000);
	(void)long_press();
	MT_ASSERT_EQ(1, entries(e, 8));
	MT_ASSERT_EQ(1, fake_peers.led_self_report_signals);
	shim_advance_ms(WINDOW_MS);
	at = long_press();
	MT_ASSERT_EQ(2, entries(e, 8));
	MT_ASSERT_EQ(at, e[1].time);
	MT_ASSERT_EQ(2, fake_peers.led_self_report_signals);
}

MT_TEST(c4_pushes_without_a_report_do_nothing)
{
	struct sr_entry e[8];

	MT_ASSERT_EQ(0, self_report_init());
	push();
	push();
	push();
	MT_ASSERT_EQ(0, entries(e, 8));
	/* They opened no window either: a long press reports. */
	(void)long_press();
	MT_ASSERT_EQ(1, entries(e, 8));
}

MT_TEST(c4_the_reporting_press_is_not_a_push)
{
	struct sr_entry e[8];

	MT_ASSERT_EQ(0, self_report_init());
	(void)long_press();
	push();
	push();
	MT_ASSERT_EQ(1, entries(e, 8));
	MT_ASSERT_EQ(0, fake_peers.led_self_report_cancel_signals);
}

MT_TEST(c4_synthetic_report_opens_no_window)
{
	struct sr_entry e[8];

	MT_ASSERT_EQ(0, self_report_init());
	self_report_development_validation_append(50);
	push();
	push();
	push();
	MT_ASSERT_EQ(1, entries(e, 8));
	(void)long_press();
	MT_ASSERT_EQ(2, entries(e, 8));
}

/* A readout during the window takes the report; the cancel follows it in
 * the next readout with the report's time and sets the S12 bit again.
 */
MT_TEST(c4_cancel_after_the_report_was_read_out)
{
	uint8_t buf[60];
	uint16_t written;
	struct sr_entry e[8];
	uint32_t at;

	MT_ASSERT_EQ(0, self_report_init());
	shim_advance_ms(7000);
	at = long_press();
	MT_ASSERT_EQ(0, self_report_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(SELF_REPORT_ENTRY_SIZE, written);
	MT_ASSERT_EQ(0, self_report_export_commit());
	MT_ASSERT(!(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING));
	push();
	push();
	push();
	MT_ASSERT_EQ(1, entries(e, 8));
	MT_ASSERT_EQ(SELF_REPORT_KIND_CANCEL, e[0].kind);
	MT_ASSERT_EQ(at, e[0].time);
	MT_ASSERT(device_get_radio_status() & RADIO_STATUS_SELF_REPORT_PENDING);
}

MT_TEST(c4_self_report_storage_init_failure_is_reported)
{
	shim_flash_set_page_info_error(-EIO);
	MT_ASSERT_EQ(-EIO, self_report_init());
	MT_ASSERT(device_get_storage_faults() & STORAGE_FAULT_SELF_REPORT_INIT);
}

MT_TEST(c4_button_gpio_failure_keeps_storage_usable)
{
	shim_gpio_set_configure_error(BUTTON_PIN, -EIO);
	MT_ASSERT_EQ(0, self_report_init());
	self_report_development_validation_append(5);
	MT_ASSERT_EQ(1, self_reports());
}

/* ---- eco log ----------------------------------------------------------- */

MT_TEST(c4_eco_session_records_enter_and_leave_uptime)
{
	uint8_t buf[12];
	uint16_t written;

	MT_ASSERT_EQ(0, eco_log_init());
	shim_set_uptime_ms(100 * 1000);
	eco_log_enter();
	shim_set_uptime_ms(160 * 1000 + 500);
	eco_log_leave();
	MT_ASSERT_EQ(1, eco_entries());
	MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(6, written);
	MT_ASSERT_EQ(100, sys_get_be24(&buf[0]));
	MT_ASSERT_EQ(160, sys_get_be24(&buf[3]));
}

MT_TEST(c4_leave_without_enter_records_nothing)
{
	MT_ASSERT_EQ(0, eco_log_init());
	eco_log_leave();
	MT_ASSERT_EQ(0, eco_entries());
}

MT_TEST(c4_second_enter_restarts_session)
{
	uint8_t buf[12];
	uint16_t written;

	MT_ASSERT_EQ(0, eco_log_init());
	shim_set_uptime_ms(10 * 1000);
	eco_log_enter();
	shim_set_uptime_ms(20 * 1000);
	eco_log_enter();
	shim_set_uptime_ms(30 * 1000);
	eco_log_leave();
	eco_log_leave();
	MT_ASSERT_EQ(1, eco_entries());
	MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(20, sys_get_be24(&buf[0]));
}

MT_TEST(c4_eco_times_are_low_24_bits)
{
	uint8_t buf[6];
	uint16_t written;

	MT_ASSERT_EQ(0, eco_log_init());
	shim_set_uptime_ms(0x01000001LL * 1000);
	eco_log_enter();
	shim_set_uptime_ms(0x01000002LL * 1000);
	eco_log_leave();
	MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT_EQ(1, sys_get_be24(&buf[0]));
	MT_ASSERT_EQ(2, sys_get_be24(&buf[3]));
}

MT_TEST(c4_eco_sessions_flush_and_export_in_order)
{
	uint8_t buf[240];
	uint32_t next = 0;
	uint16_t written;

	MT_ASSERT_EQ(0, eco_log_init());
	for (uint32_t i = 0; i < 100; i++) {
		shim_set_uptime_ms((int64_t)(2 * i) * 1000);
		eco_log_enter();
		shim_set_uptime_ms((int64_t)(2 * i + 1) * 1000);
		eco_log_leave();
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(100, eco_entries());
	for (;;) {
		MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
		if (written == 0) {
			break;
		}
		for (uint16_t off = 0; off < written; off += 6) {
			MT_ASSERT_EQ(2 * next, sys_get_be24(&buf[off]));
			MT_ASSERT_EQ(2 * next + 1, sys_get_be24(&buf[off + 3]));
			next++;
		}
		MT_ASSERT_EQ(0, eco_log_export_commit());
		shim_run_ready_work();
	}
	MT_ASSERT_EQ(100, next);
}

MT_TEST(c4_eco_log_storage_full_until_complete_export)
{
	const uint32_t capacity =
		ECO_LOG_STORAGE_BLOCK_COUNT *
			CONFIG_DSA_ECO_LOG_FLUSH_BATCH +
		CONFIG_DSA_ECO_LOG_RING_COUNT;
	const uint32_t sessions = capacity + 2 * CONFIG_DSA_ECO_LOG_FLUSH_BATCH;
	uint8_t buf[240];
	uint16_t written;

	MT_ASSERT_EQ(0, eco_log_init());
	for (uint32_t i = 0; i < sessions; i++) {
		shim_set_uptime_ms((int64_t)(2 * i) * 1000);
		eco_log_enter();
		shim_set_uptime_ms((int64_t)(2 * i + 1) * 1000);
		eco_log_leave();
		shim_run_ready_work();
	}
	MT_ASSERT_MSG(eco_entries() < sessions, "expected eco sessions to be discarded");
	MT_ASSERT_MSG(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL,
		      "eco sessions were discarded but the storage-full bit is not set");
	MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
	MT_ASSERT(written > 0);
	MT_ASSERT_EQ(0, eco_log_export_commit());
	shim_run_ready_work();
	MT_ASSERT_MSG(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL,
		      "storage-full bit cleared by the first acknowledged batch");
	for (;;) {
		MT_ASSERT_EQ(0, eco_log_export_begin(buf, sizeof(buf), &written));
		if (written == 0) {
			break;
		}
		MT_ASSERT_EQ(0, eco_log_export_commit());
		shim_run_ready_work();
	}
	MT_ASSERT_MSG(!(device_get_radio_status() & STORAGE_STATUS_STORAGE_FULL),
		      "storage-full bit still set after the complete export");
}

MT_MAIN_WITH_SETUP(setup,
	MT_CASE(c4_long_press_records_one_self_report),
	MT_CASE(c4_short_press_records_nothing),
	MT_CASE(c4_bouncing_contact_is_debounced),
	MT_CASE(c4_holding_button_records_only_once),
	MT_CASE(c4_button_held_at_boot_records_after_long_press),
	MT_CASE(c4_self_report_time_is_low_24_bits),
	MT_CASE(c4_self_reports_flush_to_flash_and_export_in_order),
	MT_CASE(c4_report_during_full_export_is_not_signalled),
	MT_CASE(c4_self_report_storage_full_is_signalled),
	MT_CASE(c4_self_report_sets_pending_bit_until_exported),
	MT_CASE(c4_partial_export_keeps_pending_bit),
	MT_CASE(c4_self_reports_in_flash_set_pending_bit_at_init),
	MT_CASE(c4_three_pushes_in_the_window_cancel_the_report),
	MT_CASE(c4_pushes_spread_over_more_than_the_span_do_not_cancel),
	MT_CASE(c4_pushes_after_the_window_do_nothing),
	MT_CASE(c4_long_press_in_the_window_is_ignored),
	MT_CASE(c4_pushes_without_a_report_do_nothing),
	MT_CASE(c4_the_reporting_press_is_not_a_push),
	MT_CASE(c4_synthetic_report_opens_no_window),
	MT_CASE(c4_cancel_after_the_report_was_read_out),
	MT_CASE(c4_self_report_storage_init_failure_is_reported),
	MT_CASE(c4_button_gpio_failure_keeps_storage_usable),
	MT_CASE(c4_eco_session_records_enter_and_leave_uptime),
	MT_CASE(c4_leave_without_enter_records_nothing),
	MT_CASE(c4_second_enter_restarts_session),
	MT_CASE(c4_eco_times_are_low_24_bits),
	MT_CASE(c4_eco_sessions_flush_and_export_in_order),
	MT_CASE(c4_eco_log_storage_full_until_complete_export))
