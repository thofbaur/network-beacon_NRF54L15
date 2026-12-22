#include <errno.h>
#include <stdbool.h>
#include <string.h>

#include <zephyr/device.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "common_include.h"
#include "device.h"
#include "led.h"
#include "network.h"
#include "radio.h"
#include "ram_log_ring.h"
#include "self_report.h"
#include "self_report_storage.h"
#include "storage_work_queue.h"

#define SELF_REPORT_DEBOUNCE_MS 40

#define SELF_REPORT_BUTTON_NODE DT_NODELABEL(button0)

BUILD_ASSERT(DT_NODE_HAS_STATUS(SELF_REPORT_BUTTON_NODE, okay),
	     "Board must provide button0");

BUILD_ASSERT(CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES >= 2,
	     "A cancel needs at least two pushes");
BUILD_ASSERT(CONFIG_DSA_SELF_REPORT_RING_COUNT > 0,
	     "Self-report ring buffer must have at least one entry");
BUILD_ASSERT(CONFIG_DSA_SELF_REPORT_FLUSH_BATCH <=
	     CONFIG_DSA_SELF_REPORT_FLUSH_THRESHOLD,
	     "Self-report flush batch must not exceed threshold");
BUILD_ASSERT(CONFIG_DSA_SELF_REPORT_FLUSH_THRESHOLD <=
	     CONFIG_DSA_SELF_REPORT_RING_COUNT,
	     "Self-report flush threshold exceeds RAM ring");
BUILD_ASSERT(CONFIG_DSA_SELF_REPORT_FLUSH_BATCH <=
	     SELF_REPORT_STORAGE_BLOCK_ENTRIES,
	     "Self-report flush batch exceeds flash block");

static const struct gpio_dt_spec self_report_button =
	GPIO_DT_SPEC_GET(SELF_REPORT_BUTTON_NODE, gpios);

static struct gpio_callback self_report_button_cb;
static bool button_ready;
static bool button_pressed;

static void long_press_handler(struct k_work *work);
static void debounce_handler(struct k_work *work);

static K_WORK_DELAYABLE_DEFINE(long_press_work, long_press_handler);
static K_WORK_DELAYABLE_DEFINE(debounce_work, debounce_handler);

static const struct ram_log_ring_config self_report_cfg = {
	.ring_count = CONFIG_DSA_SELF_REPORT_RING_COUNT,
	.entry_size = SELF_REPORT_ENTRY_SIZE,
	.flush_threshold = CONFIG_DSA_SELF_REPORT_FLUSH_THRESHOLD,
	.flush_batch = CONFIG_DSA_SELF_REPORT_FLUSH_BATCH,
	.flush_retry_ms = CONFIG_DSA_SELF_REPORT_FLUSH_RETRY_MS,
	.storage_init = self_report_storage_init,
	.storage_append = self_report_storage_append,
	.storage_peek = self_report_storage_peek,
	.storage_drop = self_report_storage_drop,
	.storage_sync = self_report_storage_sync,
	.storage_get_count = self_report_storage_get_count,
	.storage_is_full = self_report_storage_is_full,
	.get_flush_interval_s = network_get_flush_interval_s,
	.domain_name = "self-report",
};

static uint8_t self_report_entries[CONFIG_DSA_SELF_REPORT_RING_COUNT *
				   SELF_REPORT_ENTRY_SIZE];
static uint8_t self_report_flush_buffer[SELF_REPORT_STORAGE_BLOCK_ENTRIES *
					SELF_REPORT_ENTRY_SIZE];
static K_MUTEX_DEFINE(self_report_lock);

static struct ram_log_ring self_report_ring = {
	.cfg = &self_report_cfg,
	.lock = &self_report_lock,
	.entries = self_report_entries,
	.flush_buffer = self_report_flush_buffer,
};

/* Entry (Q13): [kind][24-bit uptime, big endian], SELF_REPORT_V2_* in
 * common_include.h. A cancel carries the time of the report it cancels.
 */
static void self_report_entry_put(uint8_t entry[SELF_REPORT_ENTRY_SIZE],
				  uint8_t kind, uint32_t uptime_s)
{
	entry[SELF_REPORT_V2_POS_KIND] = kind;
	entry[SELF_REPORT_V2_POS_TIME] = (uptime_s >> 16) & 0xff;
	entry[SELF_REPORT_V2_POS_TIME + 1] = (uptime_s >> 8) & 0xff;
	entry[SELF_REPORT_V2_POS_TIME + 2] = uptime_s & 0xff;
}

/* S12: the advertised self-report-pending bit. Set on every stored
 * report; after an export commit and at init it follows the count of
 * unread reports (RAM and flash). The count adds two reads that a flush
 * on the storage work queue could fall between, so it is only used where
 * no flush runs: at init, and at a commit (no flush while a central is
 * connected, S20). A count error leaves the bit as it is.
 */
static void self_report_set_pending(bool pending)
{
	uint8_t previous = device_get_radio_status();

	device_set_radio_status_bit(RADIO_STATUS_SELF_REPORT_PENDING, pending);
	if (device_get_radio_status() != previous) {
		radio_schedule_status_update();
	}
}

static void self_report_update_pending(void)
{
	uint16_t count;

	if (ram_log_ring_get_count(&self_report_ring, &count) == 0) {
		self_report_set_pending(count > 0);
	}
}

static bool self_report_store(uint32_t uptime_s)
{
	uint8_t entry[SELF_REPORT_ENTRY_SIZE];

	self_report_entry_put(entry, SELF_REPORT_KIND_REPORT, uptime_s);
	if (!ram_log_ring_push(&self_report_ring, entry)) {
		return false;
	}

	printk("Stored self report at uptime %u s\n", uptime_s);
	self_report_set_pending(true);
	led_signal_self_report();
	return true;
}

/* Cancel window (Q13). A report made with the button opens it; inside it a
 * long press is ignored and CANCEL_PRESSES pushes within CANCEL_SPAN_MS
 * store a cancel record for that report and close it. All button events
 * run on the system work queue, so the state needs no lock.
 */
static bool window_open;
static int64_t window_end_ms;
static uint32_t window_report_s;
static int64_t push_ms[CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES];
static uint8_t push_count;

static bool self_report_window_active(int64_t now_ms)
{
	if (window_open && now_ms >= window_end_ms) {
		window_open = false;
		printk("Self-report cancel window closed\n");
	}
	return window_open;
}

static void self_report_cancel(void)
{
	uint8_t entry[SELF_REPORT_ENTRY_SIZE];

	self_report_entry_put(entry, SELF_REPORT_KIND_CANCEL, window_report_s);
	if (!ram_log_ring_push(&self_report_ring, entry)) {
		/* Ring pinned by an export: the window stays open, the
		 * participant can repeat the sequence.
		 */
		printk("Self-report cancel not stored (ring busy)\n");
		push_count = 0;
		return;
	}

	window_open = false;
	printk("Cancelled self report of uptime %u s\n", window_report_s);
	self_report_set_pending(true);
	led_signal_self_report_cancel();
}

static void self_report_on_long_press(void)
{
	uint32_t uptime_s = (uint32_t)k_uptime_seconds();

	if (self_report_window_active(k_uptime_get())) {
		printk("Self report ignored: cancel window open\n");
		return;
	}
	if (self_report_store(uptime_s)) {
		window_open = true;
		window_end_ms = k_uptime_get() +
				(int64_t)CONFIG_DSA_SELF_REPORT_CANCEL_WINDOW_S * 1000;
		window_report_s = uptime_s;
		push_count = 0;
	}
}

static void self_report_on_push(void)
{
	int64_t now_ms = k_uptime_get();

	if (!self_report_window_active(now_ms)) {
		return;
	}
	if (push_count == CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES) {
		memmove(&push_ms[0], &push_ms[1],
			sizeof(push_ms[0]) * (CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES - 1));
		push_count--;
	}
	push_ms[push_count++] = now_ms;
	if (push_count == CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES &&
	    now_ms - push_ms[0] <= CONFIG_DSA_SELF_REPORT_CANCEL_SPAN_MS) {
		self_report_cancel();
	}
}

static bool self_report_button_is_pressed(void)
{
	int state;

	if (!button_ready) {
		return false;
	}

	state = gpio_pin_get_dt(&self_report_button);
	if (state < 0) {
		printk("Self-report button read failed (err %d)\n", state);
		return false;
	}

	return state > 0;
}

static void long_press_handler(struct k_work *work)
{
	ARG_UNUSED(work);

	if (!self_report_button_is_pressed()) {
		return;
	}

	self_report_on_long_press();
}

static void debounce_handler(struct k_work *work)
{
	bool pressed;

	ARG_UNUSED(work);

	pressed = self_report_button_is_pressed();
	if (pressed == button_pressed) {
		return;
	}

	button_pressed = pressed;
	if (pressed) {
		self_report_on_push();
		k_work_reschedule(&long_press_work,
				  K_MSEC(CONFIG_DSA_SELF_REPORT_LONG_PRESS_MS));
	} else {
		k_work_cancel_delayable(&long_press_work);
	}
}

#if defined(CONFIG_DSA_DEV_SELF_REPORT_SCRIPT)
/* Test only (G27, Q13): debounced button events played after boot, on the
 * system work queue like the real ones.
 */
enum self_report_script_event {
	SCRIPT_LONG_PRESS,
	SCRIPT_PUSH,
	SCRIPT_DONE,
};

struct self_report_script_step {
	uint16_t delay_ms;
	uint8_t event;
};

static const struct self_report_script_step self_report_script[] = {
	{ 2000, SCRIPT_LONG_PRESS },	/* report 1, window opens */
	{ 1000, SCRIPT_LONG_PRESS },	/* in the window: ignored */
	{ 1000, SCRIPT_PUSH },		/* three pushes in 0.8 s: cancel */
	{ 400, SCRIPT_PUSH },
	{ 400, SCRIPT_PUSH },
	{ 1000, SCRIPT_PUSH },		/* window closed: nothing */
	{ 400, SCRIPT_PUSH },
	{ 400, SCRIPT_PUSH },
	{ 1000, SCRIPT_LONG_PRESS },	/* report 2 */
	{ 0, SCRIPT_DONE },
};

static void self_report_script_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(self_report_script_work, self_report_script_handler);
static size_t self_report_script_index;

static void self_report_script_handler(struct k_work *work)
{
	const struct self_report_script_step *step;

	ARG_UNUSED(work);

	step = &self_report_script[self_report_script_index++];
	switch (step->event) {
	case SCRIPT_LONG_PRESS:
		self_report_on_long_press();
		break;
	case SCRIPT_PUSH:
		self_report_on_push();
		break;
	default:
		printk("Self-report script done\n");
		return;
	}
	k_work_reschedule(&self_report_script_work,
			  K_MSEC(self_report_script[self_report_script_index].delay_ms));
}
#endif

static void self_report_button_handler(const struct device *port,
				       struct gpio_callback *cb,
				       uint32_t pins)
{
	ARG_UNUSED(port);
	ARG_UNUSED(cb);
	ARG_UNUSED(pins);

	k_work_reschedule(&debounce_work,
			  K_MSEC(SELF_REPORT_DEBOUNCE_MS));
}

int self_report_init(void)
{
	int err;

	storage_work_queue_init();
	ram_log_ring_init(&self_report_ring);
	err = self_report_storage_init();
	if (err) {
		printk("Failed to initialize self-report NVM storage (err %d)\n",
		       err);
		return err;
	}
	self_report_update_pending();
#if defined(CONFIG_DSA_DEV_SELF_REPORT_SCRIPT)
	printk("Self-report script starts\n");
	k_work_reschedule(&self_report_script_work,
			  K_MSEC(self_report_script[0].delay_ms));
#endif

	if (!device_is_ready(self_report_button.port)) {
		printk("Self-report button GPIO device not ready\n");
		return 0;
	}

	err = gpio_pin_configure_dt(&self_report_button, GPIO_INPUT);
	if (err) {
		printk("Self-report button configure failed (err %d)\n", err);
		return 0;
	}

	button_ready = true;
	button_pressed = self_report_button_is_pressed();

	gpio_init_callback(&self_report_button_cb, self_report_button_handler,
			   BIT(self_report_button.pin));

	err = gpio_add_callback(self_report_button.port, &self_report_button_cb);
	if (err) {
		printk("Self-report button callback failed (err %d)\n", err);
		button_ready = false;
		return 0;
	}

	err = gpio_pin_interrupt_configure_dt(&self_report_button,
					     GPIO_INT_EDGE_BOTH);
	if (err) {
		printk("Self-report button interrupt failed (err %d)\n", err);
		gpio_remove_callback(self_report_button.port,
				     &self_report_button_cb);
		button_ready = false;
		return 0;
	}

	if (button_pressed) {
		k_work_reschedule(&long_press_work,
				  K_MSEC(CONFIG_DSA_SELF_REPORT_LONG_PRESS_MS));
	}

	printk("Self-report button initialized on button0\n");
	return 0;
}

int self_report_export_begin(uint8_t *buffer, uint16_t buffer_len,
			     uint16_t *bytes_written)
{
	return ram_log_ring_export_begin(&self_report_ring, buffer, buffer_len,
					 bytes_written);
}

int self_report_export_commit(void)
{
	int err = ram_log_ring_export_commit(&self_report_ring);

	self_report_update_pending();
	return err;
}

void self_report_set_link_active(bool active)
{
	ram_log_ring_set_link_active(&self_report_ring, active);
}

int self_report_sync_storage(void)
{
	return ram_log_ring_sync(&self_report_ring);
}

void self_report_export_abort(void)
{
	ram_log_ring_export_abort(&self_report_ring);
}

int self_report_get_count(uint16_t *count)
{
	return ram_log_ring_get_count(&self_report_ring, count);
}

#if defined(CONFIG_DSA_DEV_SYNTHETIC_SELF_REPORTS)
void self_report_development_validation_append(uint32_t uptime_s)
{
	(void)self_report_store(uptime_s);
}
#endif
