#include <errno.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "command_auth.h"
#include "common_include.h"
#include "param_set.h"
#include "param_storage.h"
#include "radio.h"
#include "storage_work_queue.h"

#define PARAM_SET_STORAGE_KEY	"dsa/paramset"
#define PARAM_SET_QUEUE_DEPTH	4

/* The beacon type is the last letter of the advertised name (DSA, DSL,
 * DST); fixed at build time (Q16 would make it a setting).
 */
#define OWN_TYPE ((uint8_t)CONFIG_BT_DEVICE_NAME[sizeof(CONFIG_BT_DEVICE_NAME) - 2])

struct param_set_msg {
	uint8_t len;
	uint8_t data[PARAM_SET_MAX_LEN];
};

static void param_set_work_handler(struct k_work *work);

K_MSGQ_DEFINE(param_set_msgq, sizeof(struct param_set_msg), PARAM_SET_QUEUE_DEPTH, 1);
static K_WORK_DEFINE(param_set_work, param_set_work_handler);

static volatile uint8_t current_version;
/* Last packet queued, so the repeats of one set (the station sends it every
 * 100 ms) never reach the queue twice. Only touched in the scan callback.
 */
static struct param_set_msg last_queued;
static uint8_t last_logged_lower;

int param_set_init(void)
{
	uint8_t stored;
	int err;

	current_version = 0;
	last_queued.len = 0;
	last_logged_lower = 0;
	command_auth_init();

	err = param_storage_load(PARAM_SET_STORAGE_KEY, &stored, sizeof(stored));
	if (err == 0) {
		current_version = stored;
	} else if (err != -ENOENT) {
		printk("Parameter set version not readable (err %d), using 0\n", err);
	}
	printk("Parameter set: %s version %u\n", CONFIG_BT_DEVICE_NAME,
	       current_version);
	return err == -ENOENT ? 0 : err;
}

uint8_t param_set_version(void)
{
	return current_version;
}

static bool well_formed(const uint8_t *mfg, uint8_t len)
{
	return len >= PARAM_SET_MIN_LEN && len <= PARAM_SET_MAX_LEN &&
	       (len - PARAM_SET_MIN_LEN) % 3U == 0U &&
	       mfg[0] == (uint8_t)(PARAM_SET_COMPANY_ID & 0xFF) &&
	       mfg[1] == (uint8_t)(PARAM_SET_COMPANY_ID >> 8) &&
	       mfg[PARAM_SET_POS_MARKER] == PARAM_SET_MARKER;
}

bool param_set_offer(const uint8_t *mfg, uint8_t len)
{
	uint8_t version;
	int err;

	if (!mfg || !well_formed(mfg, len)) {
		return false;
	}
	if (mfg[PARAM_SET_POS_TYPE] != OWN_TYPE) {
		return false; /* sets of every type are on the air */
	}

	version = mfg[PARAM_SET_POS_VERSION];
	if (version == current_version) {
		return false; /* the repeats of the set the beacon runs */
	}
	if (version < current_version) {
		if (version != last_logged_lower) {
			printk("Parameter set rejected: version %u lower than %u\n",
			       version, current_version);
			last_logged_lower = version;
		}
		return false;
	}
	if (last_queued.len == len && memcmp(last_queued.data, mfg, len) == 0) {
		return false;
	}

	struct param_set_msg msg = { .len = len };

	memcpy(msg.data, mfg, len);
	err = k_msgq_put(&param_set_msgq, &msg, K_NO_WAIT);
	if (err) {
		printk("Parameter set queue full, dropping (err %d)\n", err);
		return false;
	}
	last_queued = msg;
	storage_work_submit(&param_set_work);
	return true;
}

static void param_set_apply(const struct param_set_msg *msg)
{
	const uint8_t *data = msg->data;
	uint8_t mac_pos = msg->len - PARAM_SET_MAC_LEN;
	uint8_t version = data[PARAM_SET_POS_VERSION];
	uint8_t count = (mac_pos - PARAM_SET_POS_TRIPLES) / 3U;
	int err;

	if (!command_auth_check(data, mac_pos, &data[mac_pos], PARAM_SET_MAC_LEN)) {
		printk("Parameter set rejected: MAC (version %u)\n", version);
		return;
	}
	/* Checked again: a higher one may have been applied since it was queued. */
	if (version <= current_version) {
		return;
	}

	radio_apply_parameter_set(&data[PARAM_SET_POS_TRIPLES], count);

	current_version = version;
	err = param_storage_save(PARAM_SET_STORAGE_KEY, &version, sizeof(version));
	if (err) {
		printk("Parameter set version not saved (err %d)\n", err);
	}
	radio_schedule_status_update();
	printk("Parameter set accepted: %s version %u (%u parameters)\n",
	       CONFIG_BT_DEVICE_NAME, version, count);
}

static void param_set_work_handler(struct k_work *work)
{
	struct param_set_msg msg;

	ARG_UNUSED(work);

	while (k_msgq_get(&param_set_msgq, &msg, K_NO_WAIT) == 0) {
		param_set_apply(&msg);
	}
}
