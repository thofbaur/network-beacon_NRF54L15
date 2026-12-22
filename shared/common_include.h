#ifndef COMMON_INCLUDES_H_
#define COMMON_INCLUDES_H_

/* NUS packet type flags. */
#define DSA_NUS_FLAG_TIME			0x01
#define DSA_NUS_FLAG_DATA			0x02
#define DSA_NUS_FLAG_VOLTAGE			0x03
#define DSA_NUS_FLAG_CONTROL			0x04
#define DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE	0x05
#define DSA_NUS_FLAG_SELF_REPORT		0x06
#define DSA_NUS_FLAG_ECO_LOG			0x07

/* Self-reports with cancel records (Release 2.0 Q13), sent instead of
 * DSA_NUS_FLAG_SELF_REPORT (3-byte times, firmware 1.x). Payload after the
 * flag: a count byte, then count entries of 4 bytes:
 *   0  Kind (SELF_REPORT_KIND_*)       1
 *   1  Time (uptime, s, low 24 bits)   3   big endian
 * A report carries its own time; a cancel the time of the report it
 * cancels (always the beacon's last report, at most the cancel window
 * earlier; the cancel may arrive in the next readout).
 */
#define DSA_NUS_FLAG_SELF_REPORT_V2		0x0B
#define SELF_REPORT_V2_ENTRY_LEN		4
#define SELF_REPORT_V2_POS_KIND			0
#define SELF_REPORT_V2_POS_TIME			1
#define SELF_REPORT_KIND_REPORT			0x00
#define SELF_REPORT_KIND_CANCEL			0x01

/* Readout header v2 (Release 2.0 S6, S13, Q5), sent instead of
 * DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE at the start of a readout. Payload
 * after the flag, big endian:
 *   0  Current Timer (uptime, s)      4
 *   4  Contact count                  3
 *   7  Voltage (mV)                   2
 *   9  Boot count                     2
 *  11  Reset cause (RESET_CAUSE_*)    1
 *  12  Contacts discarded             3   since the last complete readout
 *  15  Firmware version               3   major, minor, patch
 *  18  Identity address               6   most significant byte first
 *  24  Parameter-set version          1   running set (Q8, Q17); 0 = never set
 * The first three fields are those of 0x05.
 */
#define DSA_NUS_FLAG_HEADER_V2			0x0A
#define HEADER_V2_POS_TIMER			0
#define HEADER_V2_POS_CONTACTS			4
#define HEADER_V2_POS_VOLTAGE			7
#define HEADER_V2_POS_BOOT_COUNT		9
#define HEADER_V2_POS_RESET_CAUSE		11
#define HEADER_V2_POS_DISCARDED			12
#define HEADER_V2_POS_VERSION			15
#define HEADER_V2_POS_ADDRESS			18
#define HEADER_V2_POS_PARAM_VERSION		24
#define HEADER_V2_LEN				25

/* Reset cause of the current boot (hwinfo bits, one value, most telling
 * first: watchdog, lockup, brownout, software, pin, debugger, power-on). */
#define RESET_CAUSE_UNKNOWN			0
#define RESET_CAUSE_POWER_ON			1
#define RESET_CAUSE_PIN				2
#define RESET_CAUSE_WATCHDOG			3
#define RESET_CAUSE_SOFTWARE			4
#define RESET_CAUSE_LOCKUP			5
#define RESET_CAUSE_BROWNOUT			6
#define RESET_CAUSE_DEBUG			7
#define RESET_CAUSE_WAKE			8

/* Synthesized by Network_Base_nrf54 itself on connect, from the advertised
 * fault/error status byte (ADV_POS_RADIO_STATUS) rather than a beacon-sent
 * NUS notification. Framed like a regular NUS message so the raw log parser
 * (dsa_logger.py) can decode it the same way.
 */
#define DSA_NUS_FLAG_CONNECT_STATUS		0x08

/* Base -> beacon acknowledgment, sent over the same NUS RX write channel as
 * the "st" start command (bt_nus_client_send() -> bt_gatt_write(), ATT
 * Write Request - acknowledged at the protocol level, unlike notifications).
 * 3 bytes: { DSA_NUS_ACK_MAGIC, domain, entries_acked }.
 *
 * "domain" reuses DSA_NUS_FLAG_DATA/SELF_REPORT/ECO_LOG directly - it's
 * already the flag byte the base just received and is acking, no separate
 * mapping needed. "entries_acked" mirrors the count byte the beacon already
 * put in that same payload (see e.g. send_networkdata()'s buffer[1] in
 * Network_Beacon_nrf54/src/nus.c).
 *
 * The beacon only commits/drops an exported batch once it sees this ack for
 * that exact (domain, count) - its own local NUS send confirmation only
 * means the link transmitted it, not that Network_Base_nrf54 ever received
 * it. See DECISIONS.md.
 *
 * 0xAC can't collide with the 2-byte ASCII "st" command (nus_received()
 * distinguishes by first byte/length) or with any DSA_NUS_FLAG_* value.
 */
#define DSA_NUS_ACK_MAGIC			0xAC

/* Manufacturer-data byte positions. ADV_POS_PARAM_VERSION (Release 2.0,
 * Q10): the version of the parameter set the beacon runs, 0 = firmware
 * defaults. Receivers accept 3 or more bytes.
 */
#define ADV_POS_ID 0
#define ADV_POS_RADIO_STATUS 1
#define ADV_POS_NETWORK_STATUS 2
#define ADV_POS_PARAM_VERSION 3
#define ADV_MFG_MIN_LEN 3

/* Parameter sets from the laptop station over a command connection
 * (Release 2.0, Q10 content, Q17 transport; DECISIONS.md). A command
 * connection carries no readout ("st") and a readout connection no set.
 *
 * Station -> beacon on NUS RX (write with response):
 *   "pn"  challenge request
 *   "ps" + set:
 *     [0]    format PARAM_SET_FORMAT
 *     [1]    beacon type: last letter of the advertised name ('A', 'L', 'T')
 *     [2]    version 1-255 (per beacon type)
 *     [3]    count of triples, 0-PARAM_SET_MAX_TRIPLES
 *     [4..]  triples (parameter, value high byte, value low byte)
 *     last 16 bytes: first 16 bytes of HMAC-SHA256(fleet key,
 *            PARAM_SET_MAC_LABEL + challenge + set bytes [0] up to the last
 *            triple)
 * Beacon -> station as NUS notifications, flag DSA_NUS_FLAG_PARAM:
 *   [0] flag, [1] 'N', [2..9] challenge (random, valid once, this
 *       connection only)
 *   [0] flag, [1] 'R', [2] result PARAM_RESULT_*, [3] version the beacon
 *       runs now, [4] detail (the parameter of a value / unknown-parameter /
 *       duplicate error, else 0)
 * The set is complete: the beacon resets every parameter to its firmware
 * default, then applies the triples; all values are checked first, a
 * rejected set changes nothing. "applied" is sent after the version is
 * saved.
 */
#define DSA_NUS_FLAG_PARAM		0x09
#define PARAM_SET_FORMAT		0x02
#define PARAM_SET_POS_FORMAT		0
#define PARAM_SET_POS_TYPE		1
#define PARAM_SET_POS_VERSION		2
#define PARAM_SET_POS_COUNT		3
#define PARAM_SET_POS_TRIPLES		4
#define PARAM_SET_MAX_TRIPLES		32
#define PARAM_SET_MAC_LEN		16
#define PARAM_SET_CHALLENGE_LEN		8
#define PARAM_SET_MAC_LABEL		"DSA-PS"
#define PARAM_SET_MAC_LABEL_LEN		6
#define PARAM_SET_MIN_LEN		(PARAM_SET_POS_TRIPLES + PARAM_SET_MAC_LEN)
#define PARAM_SET_MAX_LEN \
	(PARAM_SET_POS_TRIPLES + 3 * PARAM_SET_MAX_TRIPLES + PARAM_SET_MAC_LEN)
#define PARAM_SET_RESULT_LEN		3

#define PARAM_RESULT_APPLIED		0
#define PARAM_RESULT_ALREADY_RUNNING	1
#define PARAM_RESULT_LOWER_VERSION	2
#define PARAM_RESULT_MAC		3
#define PARAM_RESULT_NO_CHALLENGE	4
#define PARAM_RESULT_OTHER_TYPE		5
#define PARAM_RESULT_MALFORMED		6
#define PARAM_RESULT_UNKNOWN_PARAMETER	7
#define PARAM_RESULT_VALUE		8
#define PARAM_RESULT_BUSY		9
#define PARAM_RESULT_STORAGE		10

/* Radio and advertising status bits.
 * Bit 0: scanning isn't tracking contacts right now, whether because a
 *   runtime start/stop failed or the accept-list configuration failed at
 *   boot - both look the same to anyone who can only reach the tag over
 *   BLE, so they share one advertised bit (see radio.c's scan_runtime_fault
 *   / scan_config_fault).
 * Bit 1: NUS unavailable - the tag can never be read out over BLE.
 * Bit 5: motion sensor unavailable - inactivity detection can't run, so the
 *   tag is stuck in high-activity mode (see motion.c).
 * Bit 6: only meaningful alongside bit 5. Set if motion_init() never once
 *   saw the ADXL367 answer correctly on the I2C bus within its retry
 *   window (still points at power/timing/wiring on the sensor itself).
 *   Clear if the chip *was* seen alive but bring-up still failed
 *   afterwards (points at the driver probe or trigger setup instead - a
 *   different bug, not a power/timing one). See motion.c.
 * Bit 7: self-report pending (S12): unread self-reports are stored (RAM or
 *   flash); the station reads such a beacon regardless of its data level.
 *   Cleared once a readout has exported and confirmed all of them. 1.x
 *   firmware always sends 0 here.
 * Bits 2-4 are STORAGE_STATUS_* (device.h).
 */
#define RADIO_STATUS_SCAN_ERROR		BIT(0)
#define RADIO_STATUS_NUS_ERROR		BIT(1)
#define RADIO_STATUS_MOTION_UNAVAILABLE	BIT(5)
#define RADIO_STATUS_MOTION_PROBE_TIMEOUT	BIT(6)
#define RADIO_STATUS_SELF_REPORT_PENDING	BIT(7)

#define BLE_UPDATE_ADV_ERROR		BIT(0)
#define BLE_UPDATE_SCAN_ERROR		BIT(1)
#define BLE_UPDATE_STATUS_ERROR		BIT(2)

/* Network data-level encoding.*/
#define DATA_LEVEL_1	0
#define DATA_LEVEL_2	1
#define DATA_LEVEL_3	5000
#define DATA_LEVEL_4	40000
#define DATA_LEVEL_5	100000
#define DATA_LEVEL_6	150000
#define DATA_LEVEL_7	210000

#define DATA_LEVEL_MASK		0x0F
#define P_SHIFT_STATUS_DATA	0

/* Battery status only ever uses values 0-3; the mask was narrowed from
 * 0xF0 to free bit 7 for ECO_MODE_MASK. See DECISIONS.md.
 */
#define BATTERY_LEVEL_MASK	0x70
#define P_SHIFT_STATUS_BATTERY	4

#define ECO_MODE_MASK		BIT(7)

#define BATTERY_LEVEL_1_THRESHOLD_MV	2900
#define BATTERY_LEVEL_2_THRESHOLD_MV	2750
#define BATTERY_LEVEL_3_THRESHOLD_MV	2550

/* Runtime command parameter encoding. */
#define P_NULL				0
#define P_BASE_MASK			0xE0
#define P_BASE_MAIN			0x20
#define P_BASE_NETWORK		0x60
#define P_BASE_RADIO		0x80
#define P_BASE_MOTION		0xA0

/* Main parameters. */
#define P_MAIN_LED_ACTIVE		(P_BASE_MAIN + 1)
#define P_MAIN_LED_INTERVAL_S		(P_BASE_MAIN + 2)
#define P_MAIN_FIREWORK_ACTIVE		(P_BASE_MAIN + 3)
#define P_MAIN_RESET_PARAMS		(P_BASE_MAIN + 12)

/* Network parameters. */
#define P_RSSI_NETWORK			(P_BASE_NETWORK + 4)
#define P_RSSI_LOCATION			(P_BASE_NETWORK + 5)
#define P_NETWORK_FLUSH_INTERVAL_S	(P_BASE_NETWORK + 6)
#define P_NETWORK_RESET_PARAMS		(P_BASE_NETWORK + 12)
#define P_TRACKING_ACTIVE		(P_BASE_NETWORK + 13)

/* Radio parameters.
 * Low-activity mode was replaced by eco mode (see DECISIONS.md); +4
 * (formerly P_SCAN_INTERVAL_LOWACTIVITY_MS, a millisecond BLE scan
 * interval) is retired rather than reinterpreted, since eco's scan burst
 * period is a plain-seconds duration with no native BLE representation.
 * Do not reuse +4 for an unrelated parameter.
 */
#define P_ADV_INTERVAL_MS			(P_BASE_RADIO + 1)
#define P_ADV_INTERVAL_ECO_MS			(P_BASE_RADIO + 2)
#define P_SCAN_INTERVAL_MS			(P_BASE_RADIO + 3)
#define P_SCAN_WINDOW_MS			(P_BASE_RADIO + 5)
#define P_ECO_SCAN_WINDOW_MS			(P_BASE_RADIO + 6)
#define P_ECO_SCAN_PERIOD_S			(P_BASE_RADIO + 7)
#define P_RADIO_RESET_PARAMS			(P_BASE_RADIO + 12)
#define P_SET_RAD_ACTIVE			(P_BASE_RADIO + 13)

/* Motion / inactivity parameters. */
#define P_MOTION_ACTIVE				(P_BASE_MOTION + 1)
#define P_MOTION_INACTIVITY_TIMEOUT_S		(P_BASE_MOTION + 2)
#define P_MOTION_RESET_PARAMS			(P_BASE_MOTION + 12)

#endif /* COMMON_INCLUDES_H_ */
