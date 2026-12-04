/*
 * C14 - boot_info.c and readout_header.c (S6, S13, Q5): reset cause
 * mapping, the boot count kept across boots, and the layout of readout
 * header v2. See 1_Specification/C_firmware_unit.md.
 */
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/byteorder.h>

#include "boot_info.h"
#include "common_include.h"
#include "fake_settings.h"
#include "minitest.h"
#include "readout_header.h"

/* Neighbours of readout_header.c, recorded here. */
static uint32_t stub_contacts;
static int stub_contacts_err;
static uint32_t stub_discarded;
static uint16_t stub_voltage = 3000;
static int stub_voltage_err;
static uint8_t stub_param_version;

int network_get_contact_count(uint32_t *count)
{
	*count = stub_contacts;
	return stub_contacts_err;
}

uint32_t network_get_discarded_contacts(void)
{
	return stub_discarded;
}

uint8_t param_set_version(void)
{
	return stub_param_version;
}

int battery_voltage_read_mv(uint16_t *voltage_mv)
{
	*voltage_mv = stub_voltage;
	return stub_voltage_err;
}

static void setup(void)
{
	fake_settings_reset();
	shim_hwinfo_reset();
	shim_bt_reset();
	shim_set_uptime_ms(0);
	stub_contacts = 0;
	stub_contacts_err = 0;
	stub_discarded = 0;
	stub_voltage = 3000;
	stub_voltage_err = 0;
	stub_param_version = 0;
}

MT_TEST(c14_reset_cause_mapping)
{
	MT_ASSERT_EQ(RESET_CAUSE_POWER_ON, boot_info_cause_from_hwinfo(0));
	MT_ASSERT_EQ(RESET_CAUSE_POWER_ON, boot_info_cause_from_hwinfo(RESET_POR));
	MT_ASSERT_EQ(RESET_CAUSE_PIN, boot_info_cause_from_hwinfo(RESET_PIN));
	MT_ASSERT_EQ(RESET_CAUSE_WATCHDOG, boot_info_cause_from_hwinfo(RESET_WATCHDOG));
	MT_ASSERT_EQ(RESET_CAUSE_SOFTWARE, boot_info_cause_from_hwinfo(RESET_SOFTWARE));
	MT_ASSERT_EQ(RESET_CAUSE_LOCKUP, boot_info_cause_from_hwinfo(RESET_CPU_LOCKUP));
	MT_ASSERT_EQ(RESET_CAUSE_BROWNOUT, boot_info_cause_from_hwinfo(RESET_BROWNOUT));
	MT_ASSERT_EQ(RESET_CAUSE_DEBUG, boot_info_cause_from_hwinfo(RESET_DEBUG));
	MT_ASSERT_EQ(RESET_CAUSE_WAKE, boot_info_cause_from_hwinfo(RESET_LOW_POWER_WAKE));
	MT_ASSERT_EQ(RESET_CAUSE_UNKNOWN, boot_info_cause_from_hwinfo(RESET_SECURITY));
	/* the most telling cause wins */
	MT_ASSERT_EQ(RESET_CAUSE_WATCHDOG, boot_info_cause_from_hwinfo(RESET_WATCHDOG | RESET_PIN));
	MT_ASSERT_EQ(RESET_CAUSE_LOCKUP, boot_info_cause_from_hwinfo(RESET_CPU_LOCKUP | RESET_SOFTWARE));
}

MT_TEST(c14_boot_count_rises_per_boot_and_cause_is_cleared)
{
	setup();
	shim_hwinfo.cause = RESET_PIN;
	MT_ASSERT_EQ(0, boot_info_init());
	MT_ASSERT_EQ(1, boot_info_count());
	MT_ASSERT_EQ(RESET_CAUSE_PIN, boot_info_reset_cause());
	MT_ASSERT_EQ(1, shim_hwinfo.clears);
	/* next boot: the stored count goes on, the cause is the new one */
	shim_hwinfo.cause = RESET_WATCHDOG;
	MT_ASSERT_EQ(0, boot_info_init());
	MT_ASSERT_EQ(2, boot_info_count());
	MT_ASSERT_EQ(RESET_CAUSE_WATCHDOG, boot_info_reset_cause());
	MT_ASSERT_EQ(0, boot_info_init());
	MT_ASSERT_EQ(3, boot_info_count());
}

MT_TEST(c14_unreadable_reset_cause_is_unknown)
{
	setup();
	shim_hwinfo.get_err = -ENOTSUP;
	MT_ASSERT_EQ(0, boot_info_init());
	MT_ASSERT_EQ(RESET_CAUSE_UNKNOWN, boot_info_reset_cause());
	MT_ASSERT_EQ(1, boot_info_count());
}

MT_TEST(c14_header_layout)
{
	uint8_t out[1 + HEADER_V2_LEN];
	uint32_t reported = 0;
	const uint8_t *p = &out[1];
	const uint8_t address[6] = {0xC4, 0x12, 0x34, 0x56, 0x78, 0x9A};

	setup();
	shim_hwinfo.cause = RESET_WATCHDOG;
	MT_ASSERT_EQ(0, boot_info_init());
	MT_ASSERT_EQ(0, boot_info_init()); /* boot 2 */
	shim_set_uptime_ms(123456789);
	stub_contacts = 70000;
	stub_discarded = 1234;
	stub_voltage = 2950;
	stub_param_version = 7;
	/* Zephyr order: least significant byte first */
	for (int i = 0; i < 6; i++) {
		shim_bt.identity.a.val[i] = address[5 - i];
	}

	MT_ASSERT_EQ(26, sizeof(out));
	MT_ASSERT_EQ(0, readout_header_build(out, &reported));
	MT_ASSERT_EQ(DSA_NUS_FLAG_HEADER_V2, out[0]);
	MT_ASSERT_EQ(123456, sys_get_be32(&p[HEADER_V2_POS_TIMER]));
	MT_ASSERT_EQ(70000, sys_get_be24(&p[HEADER_V2_POS_CONTACTS]));
	MT_ASSERT_EQ(2950, sys_get_be16(&p[HEADER_V2_POS_VOLTAGE]));
	MT_ASSERT_EQ(2, sys_get_be16(&p[HEADER_V2_POS_BOOT_COUNT]));
	MT_ASSERT_EQ(RESET_CAUSE_POWER_ON, p[HEADER_V2_POS_RESET_CAUSE]); /* cleared after boot 1 */
	MT_ASSERT_EQ(1234, sys_get_be24(&p[HEADER_V2_POS_DISCARDED]));
	MT_ASSERT_EQ(1234, reported);
	MT_ASSERT_EQ(2, p[HEADER_V2_POS_VERSION]);
	MT_ASSERT_EQ(1, p[HEADER_V2_POS_VERSION + 1]);
	MT_ASSERT_EQ(3, p[HEADER_V2_POS_VERSION + 2]);
	MT_ASSERT_MEM_EQ(address, &p[HEADER_V2_POS_ADDRESS], 6);
	MT_ASSERT_EQ(HEADER_V2_POS_PARAM_VERSION, HEADER_V2_POS_ADDRESS + 6);
	MT_ASSERT_EQ(7, p[HEADER_V2_POS_PARAM_VERSION]);
	MT_ASSERT_EQ(HEADER_V2_LEN, HEADER_V2_POS_PARAM_VERSION + 1);
}

MT_TEST(c14_header_saturates_and_survives_a_missing_voltage)
{
	uint8_t out[1 + HEADER_V2_LEN];
	const uint8_t *p = &out[1];

	setup();
	stub_contacts = 0x01000000;
	stub_discarded = 0x02000000;
	stub_voltage_err = -EIO;
	MT_ASSERT_EQ(0, readout_header_build(out, NULL));
	MT_ASSERT_EQ(0xFFFFFF, sys_get_be24(&p[HEADER_V2_POS_CONTACTS]));
	MT_ASSERT_EQ(0xFFFFFF, sys_get_be24(&p[HEADER_V2_POS_DISCARDED]));
	MT_ASSERT_EQ(0xFFFF, sys_get_be16(&p[HEADER_V2_POS_VOLTAGE]));
}

MT_TEST(c14_no_header_without_the_contact_count)
{
	uint8_t out[1 + HEADER_V2_LEN];

	setup();
	stub_contacts_err = -EIO;
	MT_ASSERT_EQ(-EIO, readout_header_build(out, NULL));
}

MT_MAIN(
	MT_CASE(c14_reset_cause_mapping),
	MT_CASE(c14_boot_count_rises_per_boot_and_cause_is_cleared),
	MT_CASE(c14_unreadable_reset_cause_is_unknown),
	MT_CASE(c14_header_layout),
	MT_CASE(c14_header_saturates_and_survives_a_missing_voltage),
	MT_CASE(c14_no_header_without_the_contact_count))
