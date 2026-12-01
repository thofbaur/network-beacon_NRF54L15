# SPDX-License-Identifier: Apache-2.0

cmake_minimum_required(VERSION 3.20.0)

list(APPEND EXTRA_CONF_FILE
    "${CMAKE_CURRENT_SOURCE_DIR}/dsa.conf"
    "${CMAKE_CURRENT_SOURCE_DIR}/dsa_runtime.conf"
)

# Fleet key for parameter sets (Release 2.0, Q10): fleet_key.conf is
# git-ignored and holds CONFIG_DSA_FLEET_KEY. Put first, so a test build's
# own key (an EXTRA_CONF_FILE on the command line) overrides it.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/fleet_key.conf")
    list(PREPEND EXTRA_CONF_FILE "${CMAKE_CURRENT_SOURCE_DIR}/fleet_key.conf")
endif()

# The onboard ADXL367 (motion.c) only exists on the nrf54l15tag board. Its
# interrupt GPIO isn't wired by the board's own devicetree, so add it here
# explicitly rather than relying on boards/<board>.overlay auto-discovery,
# which Zephyr caches at first configure and won't re-check afterward.
if(BOARD STREQUAL "nrf54l15tag/nrf54l15/cpuapp/ns" OR
   BOARD STREQUAL "nrf54l15tag/nrf54l15/cpuapp")
    list(APPEND EXTRA_DTC_OVERLAY_FILE
        "${CMAKE_CURRENT_SOURCE_DIR}/boards/nrf54l15tag_nrf54l15_cpuapp_ns.overlay"
    )
endif()

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(scan_adv)

if(NOT CONFIG_DSA_FLEET_KEY MATCHES "^[0-9A-Fa-f]+$" OR
   NOT CONFIG_DSA_FLEET_KEY MATCHES "^................................$")
    message(FATAL_ERROR "CONFIG_DSA_FLEET_KEY must be 32 hex digits: put "
        "CONFIG_DSA_FLEET_KEY=\"<key>\" into Network_Beacon_nrf54/fleet_key.conf "
        "(git-ignored, see Production_HowTo.md) or pass a test key conf.")
endif()

target_include_directories(app PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../shared)

target_sources(app PRIVATE
	src/battery_voltage.c
	src/boot_info.c
	src/command_auth.c
	src/device.c
	src/eco_log.c
	src/eco_log_storage.c
	src/flash_ring_store.c
	src/led.c
	src/main.c
	src/motion.c
	src/network.c
	src/network_storage.c
	src/nus.c
	src/param_set.c
	src/param_storage.c
	src/radio.c
	src/radio_ids.c
	src/ram_log_ring.c
	src/readout_header.c
	src/self_report.c
	src/self_report_storage.c
	src/storage_work_queue.c
)

target_sources_ifdef(CONFIG_DSA_WATCHDOG app PRIVATE
	src/beacon_watchdog.c
)

target_sources_ifdef(CONFIG_DSA_DEV_VALIDATION app PRIVATE
	src/development_validation.c
)

zephyr_library_include_directories(${ZEPHYR_BASE}/samples/bluetooth)
