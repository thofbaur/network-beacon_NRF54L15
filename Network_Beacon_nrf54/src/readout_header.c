#include <errno.h>
#include <string.h>

#include <app_version.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>

#include "battery_voltage.h"
#include "boot_info.h"
#include "network.h"
#include "param_set.h"
#include "readout_header.h"

#define COUNT_24_MAX 0x00ffffffU

static void put_identity_address(uint8_t *out)
{
	bt_addr_le_t addrs[CONFIG_BT_ID_MAX];
	size_t count = ARRAY_SIZE(addrs);

	bt_id_get(addrs, &count);
	if (count == 0U) {
		memset(out, 0, sizeof(addrs[0].a.val));
		return;
	}
	/* Zephyr keeps the address least significant byte first; the header
	 * carries it as written (AA:BB:...): most significant byte first. */
	for (size_t i = 0; i < sizeof(addrs[0].a.val); i++) {
		out[i] = addrs[0].a.val[sizeof(addrs[0].a.val) - 1U - i];
	}
}

int readout_header_build(uint8_t out[1 + HEADER_V2_LEN], uint32_t *discarded_out)
{
	uint8_t *p = &out[1];
	uint16_t voltage_mv = UINT16_MAX;
	uint32_t contact_count;
	uint32_t discarded;
	int err;

	err = battery_voltage_read_mv(&voltage_mv);
	if (err) {
		printk("Battery voltage unavailable (err %d)\n", err);
		voltage_mv = UINT16_MAX;
	}
	err = network_get_contact_count(&contact_count);
	if (err) {
		printk("Contact count unavailable (err %d)\n", err);
		return err;
	}
	discarded = MIN(network_get_discarded_contacts(), COUNT_24_MAX);

	out[0] = DSA_NUS_FLAG_HEADER_V2;
	sys_put_be32((uint32_t)k_uptime_seconds(), &p[HEADER_V2_POS_TIMER]);
	sys_put_be24(MIN(contact_count, COUNT_24_MAX), &p[HEADER_V2_POS_CONTACTS]);
	sys_put_be16(voltage_mv, &p[HEADER_V2_POS_VOLTAGE]);
	sys_put_be16(boot_info_count(), &p[HEADER_V2_POS_BOOT_COUNT]);
	p[HEADER_V2_POS_RESET_CAUSE] = boot_info_reset_cause();
	sys_put_be24(discarded, &p[HEADER_V2_POS_DISCARDED]);
	p[HEADER_V2_POS_VERSION] = APP_VERSION_MAJOR;
	p[HEADER_V2_POS_VERSION + 1] = APP_VERSION_MINOR;
	p[HEADER_V2_POS_VERSION + 2] = APP_PATCHLEVEL;
	put_identity_address(&p[HEADER_V2_POS_ADDRESS]);
	/* Sets are complete (defaults, then the set): with the firmware
	 * version this is the beacon's whole settings state (Q8). */
	p[HEADER_V2_POS_PARAM_VERSION] = param_set_version();
	if (discarded_out) {
		*discarded_out = discarded;
	}
	return 0;
}
