#include <errno.h>
#include <string.h>

#include <zephyr/bluetooth/crypto.h>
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

/* The beacon type is the last letter of the advertised name (DSA, DSL,
 * DST); fixed at build time (Q16 would make it a setting).
 */
#define OWN_TYPE ((uint8_t)CONFIG_BT_DEVICE_NAME[sizeof(CONFIG_BT_DEVICE_NAME) - 2])

static void param_set_work_handler(struct k_work *work);
static K_WORK_DEFINE(param_set_work, param_set_work_handler);

static K_MUTEX_DEFINE(param_set_lock);

static volatile uint8_t current_version;

/* The challenge of the current connection: valid once. */
static uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
static bool challenge_valid;

/* One set at a time: the station sends one per connection and waits. */
static struct {
	bool busy;
	bool had_challenge;
	uint8_t challenge[PARAM_SET_CHALLENGE_LEN];
	uint16_t len;
	uint8_t data[PARAM_SET_MAX_LEN];
	param_set_result_cb done;
} pending;

int param_set_init(void)
{
	uint8_t stored;
	int err;

	current_version = 0;
	k_mutex_lock(&param_set_lock, K_FOREVER);
	challenge_valid = false;
	pending.busy = false;
	k_mutex_unlock(&param_set_lock);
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

int param_set_challenge_new(uint8_t out[PARAM_SET_CHALLENGE_LEN])
{
	uint8_t fresh[PARAM_SET_CHALLENGE_LEN];
	int err = bt_rand(fresh, sizeof(fresh));

	k_mutex_lock(&param_set_lock, K_FOREVER);
	if (err) {
		challenge_valid = false;
	} else {
		memcpy(challenge, fresh, sizeof(challenge));
		challenge_valid = true;
	}
	k_mutex_unlock(&param_set_lock);
	if (err) {
		printk("Parameter set: no challenge (err %d)\n", err);
		return err;
	}
	memcpy(out, fresh, sizeof(fresh));
	return 0;
}

void param_set_challenge_clear(void)
{
	k_mutex_lock(&param_set_lock, K_FOREVER);
	challenge_valid = false;
	memset(challenge, 0, sizeof(challenge));
	k_mutex_unlock(&param_set_lock);
}

int param_set_submit(const uint8_t *set, uint16_t len, param_set_result_cb done)
{
	k_mutex_lock(&param_set_lock, K_FOREVER);
	if (pending.busy) {
		k_mutex_unlock(&param_set_lock);
		return -EBUSY;
	}
	pending.busy = true;
	pending.had_challenge = challenge_valid;
	memcpy(pending.challenge, challenge, sizeof(challenge));
	challenge_valid = false; /* valid once, whatever the set holds */
	pending.done = done;
	/* Longer than any set: kept as malformed by the length check. */
	pending.len = len > sizeof(pending.data) ? 0 : len;
	if (pending.len > 0) {
		memcpy(pending.data, set, pending.len);
	}
	k_mutex_unlock(&param_set_lock);

	storage_work_submit(&param_set_work);
	return 0;
}

static bool mac_valid(const uint8_t *chal, const uint8_t *data, uint16_t body_len)
{
	uint8_t msg[PARAM_SET_MAC_LABEL_LEN + PARAM_SET_CHALLENGE_LEN + PARAM_SET_MAX_LEN];
	size_t pos = 0;

	memcpy(&msg[pos], PARAM_SET_MAC_LABEL, PARAM_SET_MAC_LABEL_LEN);
	pos += PARAM_SET_MAC_LABEL_LEN;
	memcpy(&msg[pos], chal, PARAM_SET_CHALLENGE_LEN);
	pos += PARAM_SET_CHALLENGE_LEN;
	memcpy(&msg[pos], data, body_len);
	pos += body_len;
	return command_auth_check(msg, pos, &data[body_len], PARAM_SET_MAC_LEN);
}

static bool well_formed(const uint8_t *data, uint16_t len)
{
	uint8_t count;

	if (len < PARAM_SET_MIN_LEN || data[PARAM_SET_POS_FORMAT] != PARAM_SET_FORMAT) {
		return false;
	}
	count = data[PARAM_SET_POS_COUNT];
	return count <= PARAM_SET_MAX_TRIPLES &&
	       len == PARAM_SET_POS_TRIPLES + 3U * count + PARAM_SET_MAC_LEN &&
	       data[PARAM_SET_POS_VERSION] != 0U;
}

/* Returns a PARAM_RESULT_* code; *detail is the parameter at fault. */
static uint8_t param_set_check_and_apply(uint8_t *detail)
{
	const uint8_t *data = pending.data;
	uint8_t version;
	uint8_t count;
	uint8_t bad = 0;
	int err;

	*detail = 0;
	if (!pending.had_challenge) {
		printk("Parameter set rejected: no challenge\n");
		return PARAM_RESULT_NO_CHALLENGE;
	}
	if (!well_formed(data, pending.len)) {
		printk("Parameter set rejected: malformed (%u bytes)\n", pending.len);
		return PARAM_RESULT_MALFORMED;
	}
	count = data[PARAM_SET_POS_COUNT];
	version = data[PARAM_SET_POS_VERSION];
	if (!mac_valid(pending.challenge, data, PARAM_SET_POS_TRIPLES + 3U * count)) {
		printk("Parameter set rejected: MAC (version %u)\n", version);
		return PARAM_RESULT_MAC;
	}
	if (data[PARAM_SET_POS_TYPE] != OWN_TYPE) {
		printk("Parameter set rejected: type %c, this beacon is %s\n",
		       data[PARAM_SET_POS_TYPE], CONFIG_BT_DEVICE_NAME);
		return PARAM_RESULT_OTHER_TYPE;
	}
	if (version == current_version) {
		printk("Parameter set: version %u already running\n", version);
		return PARAM_RESULT_ALREADY_RUNNING;
	}
	if (version < current_version) {
		printk("Parameter set rejected: version %u lower than %u\n",
		       version, current_version);
		return PARAM_RESULT_LOWER_VERSION;
	}

	err = radio_check_parameter_set(&data[PARAM_SET_POS_TRIPLES], count, &bad);
	if (err) {
		*detail = bad;
		printk("Parameter set rejected: parameter 0x%02x %s (version %u)\n", bad,
		       err == -ENOENT ? "unknown" :
		       err == -EBADMSG ? "twice" : "value invalid", version);
		return err == -ENOENT ? PARAM_RESULT_UNKNOWN_PARAMETER :
		       err == -EBADMSG ? PARAM_RESULT_MALFORMED : PARAM_RESULT_VALUE;
	}

	radio_apply_parameter_set(&data[PARAM_SET_POS_TRIPLES], count);
	current_version = version;
	radio_schedule_status_update();
	err = param_storage_save(PARAM_SET_STORAGE_KEY, &version, sizeof(version));
	if (err) {
		printk("Parameter set version not saved (err %d)\n", err);
		return PARAM_RESULT_STORAGE;
	}
	printk("Parameter set accepted: %s version %u (%u parameters)\n",
	       CONFIG_BT_DEVICE_NAME, version, count);
	return PARAM_RESULT_APPLIED;
}

static void param_set_work_handler(struct k_work *work)
{
	uint8_t result[PARAM_SET_RESULT_LEN];
	uint8_t detail;
	param_set_result_cb done;

	ARG_UNUSED(work);

	result[0] = param_set_check_and_apply(&detail);
	result[1] = current_version;
	result[2] = detail;

	k_mutex_lock(&param_set_lock, K_FOREVER);
	done = pending.done;
	pending.busy = false;
	k_mutex_unlock(&param_set_lock);
	if (done) {
		done(result);
	}
}
