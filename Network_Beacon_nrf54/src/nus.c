#include <errno.h>
#include <stdio.h>
#include <string.h>

#include <zephyr/bluetooth/addr.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/hci.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/byteorder.h>

#include <bluetooth/services/nus.h>

#include "nus.h"
#include "battery_voltage.h"
#include "common_include.h"
#include "eco_log.h"
#include "network.h"
#include "param_set.h"
#include "readout_header.h"
#include "self_report.h"

#define NUS_ATT_NOTIFY_HEADER_LEN 3
#define NUS_MAX_PAYLOAD_LEN (CONFIG_BT_L2CAP_TX_MTU - NUS_ATT_NOTIFY_HEADER_LEN)
#define NUS_SEND_RETRY_WAIT_MS 10
#define NUS_SEND_RETRY_TIMEOUT_MS 1000
#define NUS_SEND_CONFIRM_TIMEOUT_MS 5000
#define NUS_TRANSFER_STACK_SIZE 2048
#define NUS_TRANSFER_PRIORITY 5
#define NUS_DATA_PACKET_HEADER_SIZE 2U
#define NUS_ECO_LOG_PACKET_HEADER_SIZE 2U
#define NUS_SELF_REPORT_PACKET_HEADER_SIZE 2U
#define NUS_STORAGE_BUSY_RETRY_MS 50
#define NUS_STORAGE_BUSY_TIMEOUT_MS 2000
/* How long to wait for Network_Base_nrf54 to ack a sent batch (see
 * DSA_NUS_ACK_MAGIC in common_include.h) before giving up on the rest of
 * that domain's export for this connection. Generous over the expected
 * round trip (one ATT write + response on top of the notify that already
 * completed), but well under NUS_SEND_CONFIRM_TIMEOUT_MS since an ack
 * round trip is simpler than the original bulk send.
 */
#define NUS_ACK_TIMEOUT_MS 2000

static struct bt_conn *current_conn;
static bool nus_notifications_enabled;
static bool transfer_active;
static atomic_t pending_nus_sends;
static struct bt_gatt_exchange_params mtu_exchange_params;
static struct bt_conn *transfer_conn;
static uint8_t nus_ack_wait_domain;
static uint8_t nus_ack_wait_count;
static bool nus_ack_wait_active;

/* Q17: a connection is a readout ("st") or a command connection ("pn",
 * "ps"), fixed by its first command, never both.
 */
enum link_kind {
	LINK_NONE,
	LINK_READOUT,
	LINK_COMMAND,
};
static enum link_kind link_kind;

/* Answers of a command connection (challenge, result), sent from the
 * transfer work queue: nus_send_confirmed() waits for the sent callback,
 * which the BT RX thread delivers. The challenge is made there too
 * (len 0 = "make a challenge"): bt_rand() may need the controller, which
 * must not be waited for in the BT RX thread.
 */
#define PARAM_TX_MAX_LEN (2 + PARAM_SET_CHALLENGE_LEN)
struct param_tx {
	uint8_t len;
	uint8_t data[PARAM_TX_MAX_LEN];
};
K_MSGQ_DEFINE(param_tx_msgq, sizeof(struct param_tx), 2, 1);

static void transfer_work_handler(struct k_work *work);
static void param_tx_work_handler(struct k_work *work);
static void nus_idle_timeout_handler(struct k_work *work);
static void nus_finish_timeout_handler(struct k_work *work);
static void disconnect_nus_connection(struct bt_conn *conn);

static K_WORK_DEFINE(transfer_work, transfer_work_handler);
static K_WORK_DEFINE(param_tx_work, param_tx_work_handler);
static K_WORK_DELAYABLE_DEFINE(nus_idle_timeout_work, nus_idle_timeout_handler);
static K_WORK_DELAYABLE_DEFINE(nus_finish_timeout_work, nus_finish_timeout_handler);
static K_SEM_DEFINE(nus_sent_sem, 0, 1);
static K_SEM_DEFINE(nus_ack_sem, 0, 1);
static K_MUTEX_DEFINE(nus_state_lock);
K_THREAD_STACK_DEFINE(transfer_stack, NUS_TRANSFER_STACK_SIZE);
static struct k_work_q transfer_work_q;

#if defined(CONFIG_DSA_DEV_WATCHDOG_HANG_TRIGGER)
static void hang_handler(struct k_work *work)
{
	ARG_UNUSED(work);
	for (;;) {
		k_sleep(K_FOREVER);
	}
}

static K_WORK_DEFINE(hang_work, hang_handler);
#endif

static bool nus_connection_ready(struct bt_conn *conn)
{
	bool ready;

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	ready = current_conn == conn && nus_notifications_enabled;
	k_mutex_unlock(&nus_state_lock);
	return ready;
}

/* Registers (domain, count) as the batch we're about to wait an ack for.
 * Resets nus_ack_sem unconditionally first, so this is safe to call again
 * even if a previous arm's matching nus_ack_wait() was never reached (e.g.
 * the send itself failed) - any stray pending give from that cycle is
 * cleared before the new expectation is armed. Must be called before the
 * notification is actually sent, not after: arming only after sending
 * would leave a window where a (very fast) real ack could arrive and be
 * dropped because nothing was listening for it yet.
 */
static void nus_ack_arm(uint8_t domain, uint8_t count)
{
	k_sem_reset(&nus_ack_sem);

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	nus_ack_wait_domain = domain;
	nus_ack_wait_count = count;
	nus_ack_wait_active = true;
	k_mutex_unlock(&nus_state_lock);
}

/* Waits for the ack armed by nus_ack_arm(). Returns false on timeout - that
 * means Network_Base_nrf54 never confirmed this batch, so it must not be
 * committed/dropped from storage (see the callers in send_networkdata()/
 * send_self_reports()/send_eco_log()).
 */
static bool nus_ack_wait(void)
{
	bool acked = k_sem_take(&nus_ack_sem, K_MSEC(NUS_ACK_TIMEOUT_MS)) == 0;

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	nus_ack_wait_active = false;
	k_mutex_unlock(&nus_state_lock);

	return acked;
}

/* Called from nus_received() when a base -> beacon write arrives. Only
 * wakes a waiting nus_ack_wait() if this ack matches exactly what's
 * currently armed - a stale, duplicate, or mismatched ack is ignored
 * rather than waking the wrong wait.
 */
static void nus_handle_ack(const uint8_t *data, uint16_t len)
{
	bool matched = false;

	if (len != 3 || data[0] != DSA_NUS_ACK_MAGIC) {
		return;
	}

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	if (nus_ack_wait_active && data[1] == nus_ack_wait_domain &&
	    data[2] == nus_ack_wait_count) {
		nus_ack_wait_active = false;
		matched = true;
	}
	k_mutex_unlock(&nus_state_lock);

	if (matched) {
		k_sem_give(&nus_ack_sem);
	}
}

static void transfer_finish(void)
{
	k_mutex_lock(&nus_state_lock, K_FOREVER);
	transfer_active = false;
	k_mutex_unlock(&nus_state_lock);
}

static void nus_idle_timeout_refresh(void)
{
	k_work_reschedule(
		&nus_idle_timeout_work,
		K_MSEC(CONFIG_DSA_NUS_IDLE_TIMEOUT_MS));
}

static void nus_idle_timeout_cancel(void)
{
	k_work_cancel_delayable(&nus_idle_timeout_work);
}

static void nus_idle_timeout_handler(struct k_work *work)
{
	struct bt_conn *conn;

	ARG_UNUSED(work);

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	conn = current_conn ? bt_conn_ref(current_conn) : NULL;
	k_mutex_unlock(&nus_state_lock);
	if (!conn) {
		return;
	}

	printk("NUS idle timeout, disconnecting\n");
	disconnect_nus_connection(conn);
	bt_conn_unref(conn);
}

/* B17: the beacon used to disconnect as soon as the stack reported
 * "finished" sent. That only means the central's controller acknowledged
 * it; a central whose host had not processed it yet when the link ended
 * dropped it (1-3 in 40 readouts with a Windows central). A central may end
 * the link after "finished" (the Base does so 50 ms after it only with
 * parsed output; with the production raw output it does not parse it);
 * otherwise the beacon does after the timeout.
 */
static void nus_finish_timeout_handler(struct k_work *work)
{
	struct bt_conn *conn;

	ARG_UNUSED(work);

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	conn = current_conn ? bt_conn_ref(current_conn) : NULL;
	k_mutex_unlock(&nus_state_lock);
	if (!conn) {
		return;
	}

	printk("Central still connected after finished, disconnecting\n");
	disconnect_nus_connection(conn);
	bt_conn_unref(conn);
}

static int nus_send_confirmed(struct bt_conn *conn, const void *data,
			      uint16_t len)
{
	int err;
	int64_t retry_deadline;

	if (!nus_connection_ready(conn)) {
		return -EINVAL;
	}

	if (!atomic_cas(&pending_nus_sends, 0, 1)) {
		return -EBUSY;
	}

	k_sem_reset(&nus_sent_sem);
	retry_deadline = k_uptime_get() + NUS_SEND_RETRY_TIMEOUT_MS;
	do {
		err = bt_nus_send(conn, data, len);
		if (!err) {
			break;
		}

		if (err != -EAGAIN) {
			break;
		}

		if (!nus_connection_ready(conn)) {
			err = -ECONNRESET;
			break;
		}

		k_sleep(K_MSEC(NUS_SEND_RETRY_WAIT_MS));
	} while (k_uptime_get() < retry_deadline);

	if (err) {
		atomic_set(&pending_nus_sends, 0);
		return err;
	}

	err = k_sem_take(&nus_sent_sem, K_MSEC(NUS_SEND_CONFIRM_TIMEOUT_MS));
	if (err) {
		printk("Timed out waiting for NUS send confirmation\n");
		/* A late sent callback cannot be matched to a future send by the
		 * NUS API. Retire this send slot and disconnect this link before
		 * accepting another transfer.
		 */
		atomic_cas(&pending_nus_sends, 1, 0);
		k_mutex_lock(&nus_state_lock, K_FOREVER);
		if (current_conn == conn) {
			nus_notifications_enabled = false;
		}
		k_mutex_unlock(&nus_state_lock);
		disconnect_nus_connection(conn);
		return -ETIMEDOUT;
	}

	if (!nus_connection_ready(conn)) {
		return -ECONNRESET;
	}

	return 0;
}

static void disconnect_nus_connection(struct bt_conn *conn)
{
	if (bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN)) {
		printk("Failed to disconnect NUS connection\n");
	}
}

static void print_conn_info(struct bt_conn *conn, const char *prefix)
{
	struct bt_conn_info info;
	int err;

	err = bt_conn_get_info(conn, &info);
	if (err) {
		printk("%s: failed to read connection info (err %d)\n", prefix, err);
		return;
	}

	if (info.type != BT_CONN_TYPE_LE) {
		printk("%s: non-LE connection type %u\n", prefix, info.type);
		return;
	}

	printk("%s: role=%s interval=%u us latency=%u timeout=%u units\n",
	       prefix,
	       info.role == BT_CONN_ROLE_PERIPHERAL ? "peripheral" : "central",
	       info.le.interval_us, info.le.latency, info.le.timeout);
}

static void mtu_exchange_cb(struct bt_conn *conn, uint8_t att_err,
			    struct bt_gatt_exchange_params *params)
{
	printk("MTU exchange %s", att_err ? "failed" : "successful");
	if (att_err) {
		printk(" (ATT err 0x%02x)", att_err);
	}
	printk(", negotiated MTU %u\n", bt_gatt_get_mtu(conn));
}

static void request_connection_params(struct bt_conn *conn)
{
	int err;
	/* 1M, not 2M: about 4-5 dB more sensitive, and the readout rate is set
	 * by the ack round trip per batch (two connection intervals), not by
	 * the PHY. Bench 2026-11-25: with 2M a laptop central lost the link
	 * at -12 dBm beacon TX power, with 1M it read a full store at -20 dBm
	 * (DECISIONS.md 2026-11-25, Q10).
	 */
	const struct bt_conn_le_phy_param phy = {
		.pref_tx_phy = BT_GAP_LE_PHY_1M,
		.pref_rx_phy = BT_GAP_LE_PHY_1M,
	};
	const struct bt_conn_le_data_len_param data_len = {
		.tx_max_len = BT_GAP_DATA_LEN_MAX,
		.tx_max_time = BT_GAP_DATA_TIME_MAX,
	};
	const struct bt_le_conn_param conn_param = {
		.interval_min = BT_GAP_MS_TO_CONN_INTERVAL(7.5),
		.interval_max = BT_GAP_MS_TO_CONN_INTERVAL(15),
		.latency = 0,
		.timeout = BT_GAP_MS_TO_CONN_TIMEOUT(4000),
	};

	printk("Requesting maximum NUS TX connection parameters\n");
	printk("Requested PHY: TX=1M RX=1M\n");
	printk("Requested data length: tx_max_len=%u tx_max_time=%u\n",
	       data_len.tx_max_len, data_len.tx_max_time);
	printk("Requested connection interval: %u-%u units, latency=%u, timeout=%u units\n",
	       conn_param.interval_min, conn_param.interval_max,
	       conn_param.latency, conn_param.timeout);

	mtu_exchange_params.func = mtu_exchange_cb;
	err = bt_gatt_exchange_mtu(conn, &mtu_exchange_params);
	if (err) {
		printk("MTU exchange request failed (err %d). Current MTU %u\n",
		       err, bt_gatt_get_mtu(conn));
	} else {
		printk("MTU exchange request sent\n");
	}

	err = bt_conn_le_phy_update(conn, &phy);
	if (err) {
		printk("PHY update request failed (err %d)\n", err);
	} else {
		printk("PHY update request sent\n");
	}

	err = bt_conn_le_data_len_update(conn, &data_len);
	if (err) {
		printk("Data length update request failed (err %d)\n", err);
	} else {
		printk("Data length update request sent\n");
	}

	err = bt_conn_le_param_update(conn, &conn_param);
	if (err) {
		printk("Connection parameter update request failed (err %d)\n", err);
	} else {
		printk("Connection parameter update request sent\n");
	}
}

/* Readout header: 0x05 (timer, contacts, voltage) as before, so the DK Base,
 * the UART logger and the postprocessing read a readout as they always did,
 * then header v2 (S6) with the same three fields and the new ones; readers
 * that do not know 0x0A pass it on as an unknown message.
 * *discarded_out: the discard count header v2 reported. */
static int send_header(struct bt_conn *conn, uint32_t *discarded_out)
{
	int err;
	uint8_t buffer[1 + HEADER_V2_LEN];
	uint8_t legacy[1 + HEADER_V2_POS_BOOT_COUNT];

	err = readout_header_build(buffer, discarded_out);
	if (err) {
		return err;
	}
	legacy[0] = DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE;
	memcpy(&legacy[1], &buffer[1], HEADER_V2_POS_BOOT_COUNT);
	err = nus_send_confirmed(conn, legacy, sizeof(legacy));
	if (err) {
		printk("Failed to send NUS uptime response (err %d)\n", err);
		return err;
	}
	err = nus_send_confirmed(conn, buffer, sizeof(buffer));
	if (err) {
		printk("Failed to send NUS readout header (err %d)\n", err);
	}

	return err;
}

static int send_finished(struct bt_conn *conn)
{
	int err;
	uint8_t buffer[1 + 8];

	buffer[0] = DSA_NUS_FLAG_CONTROL;
	memcpy(&buffer[1], "finished", 8);


	err = nus_send_confirmed(conn, buffer, sizeof(buffer));
	if (err) {
		printk("Failed to send NUS finished message (err %d)\n", err);
	}

	return err;

}



static int send_networkdata(struct bt_conn *conn)
{
	int err;
	int sync_err;
	int64_t retry_deadline;
	uint16_t max_payload = bt_gatt_get_mtu(conn);
	uint16_t payload_len;
	uint16_t bytes_written = 0;
	uint16_t contact_payload_len;
	uint8_t contacts_written;
	uint8_t buffer[NUS_MAX_PAYLOAD_LEN];
	
	if (max_payload > NUS_ATT_NOTIFY_HEADER_LEN) {
		max_payload -= NUS_ATT_NOTIFY_HEADER_LEN;
	} else {
		max_payload = 0;
	}

	payload_len = MIN(max_payload, (uint16_t)sizeof(buffer));
	if (payload_len <= NUS_DATA_PACKET_HEADER_SIZE) {
		return -EMSGSIZE;
	}

	contact_payload_len = MIN(
		payload_len - NUS_DATA_PACKET_HEADER_SIZE,
		(uint16_t)(NETWORK_CONTACT_ENTRY_SIZE * UINT8_MAX));
	contact_payload_len -= contact_payload_len % NETWORK_CONTACT_ENTRY_SIZE;
	if (contact_payload_len == 0) {
		return -EMSGSIZE;
	}
	buffer[0] = DSA_NUS_FLAG_DATA;

	do {
		retry_deadline = k_uptime_get() + NUS_STORAGE_BUSY_TIMEOUT_MS;
		do {
			err = network_contact_export_begin(
				&buffer[NUS_DATA_PACKET_HEADER_SIZE],
				contact_payload_len, &bytes_written);
			if (err != -EBUSY) {
				break;
			}
			if (!nus_connection_ready(conn)) {
				return -ENOTCONN;
			}
			k_sleep(K_MSEC(NUS_STORAGE_BUSY_RETRY_MS));
		} while (k_uptime_get() < retry_deadline);
		if (err) {
			printk("Failed to reserve network data (err %d)\n", err);
			return err;
		}

		if (bytes_written > 0) {
			contacts_written =
				bytes_written / NETWORK_CONTACT_ENTRY_SIZE;
			buffer[1] = contacts_written;
			nus_ack_arm(DSA_NUS_FLAG_DATA, contacts_written);
			err = nus_send_confirmed(
				conn, buffer,
				bytes_written + NUS_DATA_PACKET_HEADER_SIZE);
			if (err) {
				printk("Failed to send NUS network data (err %d)\n", err);
				network_contact_export_abort();
				sync_err = network_sync_contact_storage();
				if (sync_err) {
					printk("Failed to checkpoint contact storage (err %d)\n",
					       sync_err);
				}
				return err;
			}

			/* Only the base's ack proves this batch actually
			 * arrived - nus_send_confirmed() succeeding only means
			 * the local link transmitted it. Without the ack,
			 * leave it uncommitted (still in storage) rather than
			 * risk dropping data the base never got; just stop
			 * exporting contacts for this connection and let the
			 * transfer continue on to self-reports/eco-log.
			 */
			if (!nus_ack_wait()) {
				printk("Network data batch not acked by base; stopping contact export\n");
				network_contact_export_abort();
				sync_err = network_sync_contact_storage();
				if (sync_err) {
					printk("Failed to checkpoint contact storage (err %d)\n",
					       sync_err);
				}
				return 0;
			}

			err = network_contact_export_commit();
			if (err) {
				printk("Failed to commit sent network data (err %d)\n", err);
				return err;
			}
		}
	} while (bytes_written > 0);

	sync_err = network_sync_contact_storage();
	if (sync_err) {
		printk("Failed to checkpoint contact storage (err %d)\n",
		       sync_err);
	}

	return sync_err;
}

static int send_self_reports(struct bt_conn *conn)
{
	int err;
	int sync_err;
	int64_t retry_deadline;
	uint16_t max_payload = bt_gatt_get_mtu(conn);
	uint16_t payload_len;
	uint16_t report_payload_len;
	uint16_t bytes_written;
	uint16_t reports_sent = 0;
	uint8_t buffer[NUS_MAX_PAYLOAD_LEN];

	if (max_payload > NUS_ATT_NOTIFY_HEADER_LEN) {
		max_payload -= NUS_ATT_NOTIFY_HEADER_LEN;
	} else {
		max_payload = 0;
	}

	payload_len = MIN(max_payload, (uint16_t)sizeof(buffer));
	if (payload_len <= NUS_SELF_REPORT_PACKET_HEADER_SIZE) {
		return -EMSGSIZE;
	}

	report_payload_len = MIN(payload_len - NUS_SELF_REPORT_PACKET_HEADER_SIZE,
				  (uint16_t)(SELF_REPORT_ENTRY_SIZE * UINT8_MAX));
	report_payload_len -= report_payload_len % SELF_REPORT_ENTRY_SIZE;
	if (report_payload_len == 0) {
		return -EMSGSIZE;
	}

	do {
		buffer[0] = DSA_NUS_FLAG_SELF_REPORT_V2;
		retry_deadline = k_uptime_get() + NUS_STORAGE_BUSY_TIMEOUT_MS;
		do {
			err = self_report_export_begin(
				&buffer[NUS_SELF_REPORT_PACKET_HEADER_SIZE],
				report_payload_len, &bytes_written);
			if (err != -EBUSY) {
				break;
			}
			if (!nus_connection_ready(conn)) {
				return -ENOTCONN;
			}
			k_sleep(K_MSEC(NUS_STORAGE_BUSY_RETRY_MS));
		} while (k_uptime_get() < retry_deadline);
		if (err) {
			printk("Failed to reserve self reports (err %d)\n", err);
			return err;
		}
		if (bytes_written == 0) {
			break;
		}

		buffer[1] = (uint8_t)(bytes_written / SELF_REPORT_ENTRY_SIZE);

		nus_ack_arm(DSA_NUS_FLAG_SELF_REPORT_V2, buffer[1]);
		err = nus_send_confirmed(
			conn, buffer, bytes_written + NUS_SELF_REPORT_PACKET_HEADER_SIZE);
		if (err) {
			printk("Failed to send NUS self reports (err %d)\n", err);
			self_report_export_abort();
			sync_err = self_report_sync_storage();
			if (sync_err) {
				printk("Failed to checkpoint self-report storage (err %d)\n",
				       sync_err);
			}
			return err;
		}

		if (!nus_ack_wait()) {
			printk("Self report batch not acked by base; stopping self-report export\n");
			self_report_export_abort();
			sync_err = self_report_sync_storage();
			if (sync_err) {
				printk("Failed to checkpoint self-report storage (err %d)\n",
				       sync_err);
			}
			printk("Sent %u self report(s)\n", reports_sent);
			return 0;
		}

		err = self_report_export_commit();
		if (err) {
			printk("Failed to commit sent self reports (err %d)\n", err);
			return err;
		}
		reports_sent += bytes_written / SELF_REPORT_ENTRY_SIZE;
	} while (bytes_written > 0);

	sync_err = self_report_sync_storage();
	if (sync_err) {
		printk("Failed to checkpoint self-report storage (err %d)\n",
		       sync_err);
		return sync_err;
	}

	printk("Sent %u self report(s)\n", reports_sent);
	return 0;
}

static int send_eco_log(struct bt_conn *conn)
{
	int err;
	int sync_err;
	int64_t retry_deadline;
	uint16_t max_payload = bt_gatt_get_mtu(conn);
	uint16_t payload_len;
	uint16_t entry_payload_len;
	uint16_t bytes_written;
	uint16_t entries_sent = 0;
	uint8_t buffer[NUS_MAX_PAYLOAD_LEN];

	if (max_payload > NUS_ATT_NOTIFY_HEADER_LEN) {
		max_payload -= NUS_ATT_NOTIFY_HEADER_LEN;
	} else {
		max_payload = 0;
	}

	payload_len = MIN(max_payload, (uint16_t)sizeof(buffer));
	if (payload_len <= NUS_ECO_LOG_PACKET_HEADER_SIZE) {
		return -EMSGSIZE;
	}

	entry_payload_len = MIN(payload_len - NUS_ECO_LOG_PACKET_HEADER_SIZE,
				 (uint16_t)(ECO_LOG_ENTRY_SIZE * UINT8_MAX));
	entry_payload_len -= entry_payload_len % ECO_LOG_ENTRY_SIZE;
	if (entry_payload_len == 0) {
		return -EMSGSIZE;
	}

	do {
		buffer[0] = DSA_NUS_FLAG_ECO_LOG;
		retry_deadline = k_uptime_get() + NUS_STORAGE_BUSY_TIMEOUT_MS;
		do {
			err = eco_log_export_begin(
				&buffer[NUS_ECO_LOG_PACKET_HEADER_SIZE],
				entry_payload_len, &bytes_written);
			if (err != -EBUSY) {
				break;
			}
			if (!nus_connection_ready(conn)) {
				return -ENOTCONN;
			}
			k_sleep(K_MSEC(NUS_STORAGE_BUSY_RETRY_MS));
		} while (k_uptime_get() < retry_deadline);
		if (err) {
			printk("Failed to reserve eco log entries (err %d)\n", err);
			return err;
		}
		if (bytes_written == 0) {
			break;
		}

		buffer[1] = (uint8_t)(bytes_written / ECO_LOG_ENTRY_SIZE);

		nus_ack_arm(DSA_NUS_FLAG_ECO_LOG, buffer[1]);
		err = nus_send_confirmed(
			conn, buffer, bytes_written + NUS_ECO_LOG_PACKET_HEADER_SIZE);
		if (err) {
			printk("Failed to send NUS eco log (err %d)\n", err);
			eco_log_export_abort();
			sync_err = eco_log_sync_storage();
			if (sync_err) {
				printk("Failed to checkpoint eco log storage (err %d)\n",
				       sync_err);
			}
			return err;
		}

		if (!nus_ack_wait()) {
			printk("Eco log batch not acked by base; stopping eco log export\n");
			eco_log_export_abort();
			sync_err = eco_log_sync_storage();
			if (sync_err) {
				printk("Failed to checkpoint eco log storage (err %d)\n",
				       sync_err);
			}
			printk("Sent %u eco log entrie(s)\n", entries_sent);
			return 0;
		}

		err = eco_log_export_commit();
		if (err) {
			printk("Failed to commit sent eco log entries (err %d)\n", err);
			return err;
		}
		entries_sent += bytes_written / ECO_LOG_ENTRY_SIZE;
	} while (bytes_written > 0);

	sync_err = eco_log_sync_storage();
	if (sync_err) {
		printk("Failed to checkpoint eco log storage (err %d)\n",
		       sync_err);
		return sync_err;
	}

	printk("Sent %u eco log entrie(s)\n", entries_sent);
	return 0;
}


static void param_tx_queue(const uint8_t *data, uint8_t len)
{
	struct param_tx tx = { .len = len };

	if (len > 0) {
		memcpy(tx.data, data, len);
	}
	if (k_msgq_put(&param_tx_msgq, &tx, K_NO_WAIT)) {
		printk("Parameter answer dropped: queue full\n");
		return;
	}
	k_work_submit_to_queue(&transfer_work_q, &param_tx_work);
}

static void param_tx_result(uint8_t code, uint8_t version, uint8_t detail)
{
	const uint8_t answer[] = { DSA_NUS_FLAG_PARAM, 'R', code, version, detail };

	param_tx_queue(answer, sizeof(answer));
}

/* param_set.c's callback, on the storage work queue. */
static void param_set_done(const uint8_t result[PARAM_SET_RESULT_LEN])
{
	param_tx_result(result[0], result[1], result[2]);
}

static void param_tx_work_handler(struct k_work *work)
{
	struct param_tx tx;
	struct bt_conn *conn;
	int err;

	ARG_UNUSED(work);

	while (k_msgq_get(&param_tx_msgq, &tx, K_NO_WAIT) == 0) {
		if (tx.len == 0) {
			tx.data[0] = DSA_NUS_FLAG_PARAM;
			tx.data[1] = 'N';
			if (param_set_challenge_new(&tx.data[2])) {
				continue; /* logged; the station times out */
			}
			tx.len = 2 + PARAM_SET_CHALLENGE_LEN;
		}
		k_mutex_lock(&nus_state_lock, K_FOREVER);
		conn = current_conn ? bt_conn_ref(current_conn) : NULL;
		k_mutex_unlock(&nus_state_lock);
		if (!conn) {
			continue;
		}
		err = nus_send_confirmed(conn, tx.data, tx.len);
		if (err) {
			printk("Failed to send parameter answer (err %d)\n", err);
		}
		bt_conn_unref(conn);
	}
}

/* "pn" / "ps" + set (Q17). Returns false if the connection is a readout. */
static bool command_connection(void)
{
	bool readout;

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	readout = link_kind == LINK_READOUT;
	if (!readout) {
		link_kind = LINK_COMMAND;
	}
	k_mutex_unlock(&nus_state_lock);
	if (readout) {
		printk("Parameter command in a readout connection: busy\n");
		param_tx_result(PARAM_RESULT_BUSY, param_set_version(), 0);
	}
	return !readout;
}

static void nus_received(struct bt_conn *conn, const uint8_t *const data, uint16_t len)
{
	bool already_active = false;
	bool notifications_disabled = false;
	bool command_link = false;

	nus_idle_timeout_refresh();

	printk("NUS RX len=%u first=%02x %02x %02x %02x\n", len,
	       len > 0 ? data[0] : 0,
	       len > 1 ? data[1] : 0,
	       len > 2 ? data[2] : 0,
	       len > 3 ? data[3] : 0);

#if defined(CONFIG_DSA_DEV_WATCHDOG_HANG_TRIGGER)
	/* Test only (F4): block the transfer queue for good; the watchdog
	 * must reset the beacon. E3 keeps this out of release images. */
	if (len == 2 && memcmp(data, "hg", 2) == 0) {
		printk("Hang trigger: blocking the transfer queue\n");
		k_work_submit_to_queue(&transfer_work_q, &hang_work);
		return;
	}
#endif

	if (len == 2 && memcmp(data, "pn", 2) == 0) {
		if (command_connection()) {
			param_tx_queue(NULL, 0); /* the challenge, made in the work queue */
		}
		return;
	}

	if (len >= 2 && memcmp(data, "ps", 2) == 0) {
		if (!command_connection()) {
			return;
		}
		if (param_set_submit(&data[2], len - 2, param_set_done) == -EBUSY) {
			param_tx_result(PARAM_RESULT_BUSY, param_set_version(), 0);
		}
		return;
	}

	if (len == 2 && memcmp(data, "st", 2) == 0) {
		k_mutex_lock(&nus_state_lock, K_FOREVER);
		if (link_kind == LINK_COMMAND) {
			command_link = true;
		} else if (transfer_active) {
			already_active = true;
		} else if (!nus_notifications_enabled || current_conn != conn) {
			notifications_disabled = true;
		} else {
			transfer_active = true;
			transfer_conn = bt_conn_ref(conn);
			link_kind = LINK_READOUT;
		}
		k_mutex_unlock(&nus_state_lock);

		if (command_link) {
			printk("Readout start ignored in a command connection\n");
			return;
		}
		if (already_active) {
			printk("NUS transfer already active, ignoring start command\n");
			return;
		}
		if (notifications_disabled) {
			printk("NUS transfer requested before notifications are enabled\n");
			return;
		}

		k_work_submit_to_queue(&transfer_work_q, &transfer_work);
		return;
	}

	nus_handle_ack(data, len);
}

static void transfer_work_handler(struct k_work *work)
{
	int err;
	struct bt_conn *conn;
	uint32_t discarded_reported = 0U;

	ARG_UNUSED(work);

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	conn = transfer_conn;
	transfer_conn = NULL;
	k_mutex_unlock(&nus_state_lock);
	if (!conn) {
		transfer_finish();
		return;
	}

	printk("Starting sending data\n");	

	err = send_header(conn, &discarded_reported);
	if (err) {
		goto transfer_failed;
	}
	printk("Sent time and status\n");

	printk("Starting sending data\n");
	err = send_networkdata(conn);
	if (err) {
		goto transfer_failed;
	}

	err = send_self_reports(conn);
	if (err) {
		goto transfer_failed;
	}

	err = send_eco_log(conn);
	if (err) {
		/* Eco log has its own persistent storage, independent of
		 * self-reports and contact data. Don't let a fault there (e.g.
		 * NVM initialization failure) block the rest of the transfer.
		 */
		printk("Eco log transfer failed (err %d); continuing without it\n",
		       err);
	} else {
		printk("Sent eco log\n");
	}

	err = send_finished(conn);
	if (err) {
		printk("Failed to send NUS finished response (err %d)\n", err);
		goto transfer_failed;
	} else {
		k_work_reschedule(
			&nus_finish_timeout_work,
			K_MSEC(CONFIG_DSA_NUS_FINISH_DISCONNECT_TIMEOUT_MS));
		/* Complete readout: the reported losses are delivered (S6). */
		network_discarded_contacts_reported(discarded_reported);
		printk("Sent finished message\n");
	}

	transfer_finish();
	bt_conn_unref(conn);
	return;

transfer_failed:
	printk("NUS transfer failed (err %d), disconnecting\n", err);
	transfer_finish();
	if (nus_connection_ready(conn)) {
		disconnect_nus_connection(conn);
	}
	bt_conn_unref(conn);
}

static void nus_sent(struct bt_conn *conn)
{
	if (!nus_connection_ready(conn)) {
		return;
	}

	nus_idle_timeout_refresh();

	if (atomic_cas(&pending_nus_sends, 1, 0)) {
		k_sem_give(&nus_sent_sem);
	}
}

static void nus_send_enabled(enum bt_nus_send_status status)
{
	bool enabled = status == BT_NUS_SEND_STATUS_ENABLED;

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	nus_notifications_enabled = enabled;
	k_mutex_unlock(&nus_state_lock);
	printk("NUS TX notifications %s\n", enabled ? "enabled" : "disabled");
}

static struct bt_nus_cb nus_cb = {
	.received = nus_received,
	.sent = nus_sent,
	.send_enabled = nus_send_enabled,
};

static void set_link_active(bool active)
{
	network_set_link_active(active);
	self_report_set_link_active(active);
	eco_log_set_link_active(active);
}

static void connected(struct bt_conn *conn, uint8_t err)
{
	struct bt_conn *old_conn;
	char addr[BT_ADDR_LE_STR_LEN];

	bt_addr_le_to_str(bt_conn_get_dst(conn), addr, sizeof(addr));
	printk("Connection event from %s\n", addr);

	if (err) {
		printk("Connection failed from %s (HCI err 0x%02x)\n", addr, err);
		return;
	}

	printk("Connected: %s\n", addr);
	print_conn_info(conn, "Initial connection parameters");

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	old_conn = current_conn;
	current_conn = bt_conn_ref(conn);
	nus_notifications_enabled = false;
	link_kind = LINK_NONE;
	k_mutex_unlock(&nus_state_lock);
	param_set_challenge_clear();

	if (old_conn) {
		printk("Replacing previous connection reference\n");
		bt_conn_unref(old_conn);
	}

	/* No flush to flash while a central is connected (S20). */
	set_link_active(true);

	nus_idle_timeout_refresh();
	request_connection_params(conn);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
	struct bt_conn *current_ref = NULL;
	struct bt_conn *queued_transfer_ref = NULL;
	char addr[BT_ADDR_LE_STR_LEN];

	bt_addr_le_to_str(bt_conn_get_dst(conn), addr, sizeof(addr));
	printk("Disconnected: %s (reason 0x%02x)\n", addr, reason);

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	if (current_conn == conn) {
		current_ref = current_conn;
		current_conn = NULL;
	}

	nus_notifications_enabled = false;
	link_kind = LINK_NONE;
	if (transfer_conn) {
		queued_transfer_ref = transfer_conn;
		transfer_conn = NULL;
		transfer_active = false;
	}
	k_mutex_unlock(&nus_state_lock);
	param_set_challenge_clear();

	k_work_cancel_delayable(&nus_finish_timeout_work);
	nus_idle_timeout_cancel();
	if (current_ref) {
		bt_conn_unref(current_ref);
	}
	if (queued_transfer_ref) {
		bt_conn_unref(queued_transfer_ref);
	}
	atomic_set(&pending_nus_sends, 0);
	k_sem_give(&nus_sent_sem);

	if (current_ref) {
		/* The link ended: blocks that became due go to flash (S20). */
		set_link_active(false);
	}
}

static void le_param_updated(struct bt_conn *conn, uint16_t interval,
			     uint16_t latency, uint16_t timeout)
{
	printk("Connection parameters updated: interval=%u units latency=%u timeout=%u units\n",
	       interval, latency, timeout);
}

static void le_phy_updated(struct bt_conn *conn, struct bt_conn_le_phy_info *param)
{
	ARG_UNUSED(conn);

	printk("PHY updated: TX=%u RX=%u\n", param->tx_phy, param->rx_phy);
}

static void le_data_len_updated(struct bt_conn *conn,
				struct bt_conn_le_data_len_info *info)
{
	ARG_UNUSED(conn);

	printk("Data length updated: tx_len=%u tx_time=%u rx_len=%u rx_time=%u\n",
	       info->tx_max_len, info->tx_max_time,
	       info->rx_max_len, info->rx_max_time);
}

BT_CONN_CB_DEFINE(conn_callbacks) = {
	.connected = connected,
	.disconnected = disconnected,
	.le_param_updated = le_param_updated,
	.le_phy_updated = le_phy_updated,
	.le_data_len_updated = le_data_len_updated,
};

int nus_service_init(void)
{
	int err;

	atomic_set(&pending_nus_sends, 0);

	err = bt_nus_init(&nus_cb);
	if (err) {
		printk("Failed to initialize NUS (err %d)\n", err);
		return err;
	}

	k_work_queue_start(&transfer_work_q, transfer_stack,
			   K_THREAD_STACK_SIZEOF(transfer_stack),
			   NUS_TRANSFER_PRIORITY, NULL);

	return 0;
}

int nus_transfer_submit(struct k_work *work)
{
	return k_work_submit_to_queue(&transfer_work_q, work);
}

bool nus_is_connected(void)
{
	bool connected;

	k_mutex_lock(&nus_state_lock, K_FOREVER);
	connected = current_conn != NULL;
	k_mutex_unlock(&nus_state_lock);
	return connected;
}
