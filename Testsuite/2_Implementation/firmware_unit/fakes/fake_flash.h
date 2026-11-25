/*
 * In-RAM fake of the nRF54L RRAM behind the flash API (flash_read,
 * flash_write, flash_erase). One byte array spans the whole address space,
 * so partitions are addressed by their real offsets and survive simulated
 * reboots (re-initialising the firmware's store structs), as RRAM does.
 * Like RRAM it needs no erase before a write; writes must be aligned to the
 * 16-byte write unit. Each 16-byte line counts its writes (wear).
 */
#ifndef FAKE_FLASH_H
#define FAKE_FLASH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define FAKE_FLASH_SIZE 0x180000U
#define FAKE_FLASH_LINE 16U

/* Fill everything with 0xFF, clear counters and fault injection. */
void fake_flash_reset_all(void);

/* Power-cut simulation: the next `writes_before_cut` writes succeed; the
 * one after that stores only its first `torn_bytes` bytes and fails with
 * -EIO, as does every later write until fake_flash_power_cycle() ("the
 * device rebooted"). Negative = disabled.
 */
void fake_flash_cut_power_after(int writes_before_cut, size_t torn_bytes);
void fake_flash_power_cycle(void);
bool fake_flash_power_is_cut(void);

/* Persistent I/O errors until reset with 0. */
void fake_flash_set_read_error(int err);
void fake_flash_set_write_error(int err);

/* Raw access for crafting or inspecting stored data. */
uint8_t *fake_flash_mem(off_t offset);

int fake_flash_write_count(void);
size_t fake_flash_bytes_written(void);
int fake_flash_erase_count(void);
/* Most writes any 16-byte line in [offset, offset + size) has seen. */
int fake_flash_max_line_writes(off_t offset, size_t size);

#endif /* FAKE_FLASH_H */
