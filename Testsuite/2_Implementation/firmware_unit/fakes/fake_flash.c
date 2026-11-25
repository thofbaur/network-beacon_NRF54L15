#include <errno.h>
#include <string.h>

#include <zephyr/drivers/flash.h>

#include "fake_flash.h"

static uint8_t mem[FAKE_FLASH_SIZE];
static uint16_t line_writes[FAKE_FLASH_SIZE / FAKE_FLASH_LINE];
static int writes;
static size_t bytes_written;
static int erases;
static int read_err;
static int write_err;
static int cut_after = -1;
static size_t cut_torn;
static bool power_cut;

void fake_flash_reset_all(void)
{
	memset(mem, 0xFF, sizeof(mem));
	memset(line_writes, 0, sizeof(line_writes));
	writes = 0;
	bytes_written = 0;
	erases = 0;
	read_err = 0;
	write_err = 0;
	cut_after = -1;
	cut_torn = 0;
	power_cut = false;
}

void fake_flash_cut_power_after(int writes_before_cut, size_t torn_bytes)
{
	cut_after = writes_before_cut;
	cut_torn = torn_bytes;
	power_cut = false;
}

void fake_flash_power_cycle(void)
{
	cut_after = -1;
	power_cut = false;
}

bool fake_flash_power_is_cut(void)
{
	return power_cut;
}

void fake_flash_set_read_error(int err)
{
	read_err = err;
}

void fake_flash_set_write_error(int err)
{
	write_err = err;
}

uint8_t *fake_flash_mem(off_t offset)
{
	return &mem[offset];
}

int fake_flash_write_count(void)
{
	return writes;
}

size_t fake_flash_bytes_written(void)
{
	return bytes_written;
}

int fake_flash_erase_count(void)
{
	return erases;
}

int fake_flash_max_line_writes(off_t offset, size_t size)
{
	int most = 0;

	for (size_t line = (size_t)offset / FAKE_FLASH_LINE;
	     line < ((size_t)offset + size + FAKE_FLASH_LINE - 1U) / FAKE_FLASH_LINE;
	     line++) {
		if (line_writes[line] > most) {
			most = line_writes[line];
		}
	}
	return most;
}

static bool in_range(off_t offset, size_t len)
{
	return offset >= 0 && (size_t)offset <= sizeof(mem) &&
	       len <= sizeof(mem) - (size_t)offset;
}

static void store(off_t offset, const uint8_t *data, size_t len)
{
	memcpy(&mem[offset], data, len);
	for (size_t line = (size_t)offset / FAKE_FLASH_LINE;
	     line < ((size_t)offset + len + FAKE_FLASH_LINE - 1U) / FAKE_FLASH_LINE;
	     line++) {
		line_writes[line]++;
	}
	bytes_written += len;
}

int flash_read(const struct device *dev, off_t offset, void *data, size_t len)
{
	(void)dev;
	if (read_err) {
		return read_err;
	}
	if (!in_range(offset, len)) {
		return -EINVAL;
	}
	memcpy(data, &mem[offset], len);
	return 0;
}

int flash_write(const struct device *dev, off_t offset, const void *data,
		size_t len)
{
	(void)dev;
	if (!in_range(offset, len) || (offset % FAKE_FLASH_LINE) != 0 ||
	    (len % FAKE_FLASH_LINE) != 0) {
		return -EINVAL;
	}
	if (power_cut) {
		return -EIO;
	}
	if (write_err) {
		return write_err;
	}
	if (cut_after == 0) {
		power_cut = true;
		cut_after = -1;
		store(offset, data, cut_torn < len ? cut_torn : len);
		return -EIO;
	}
	if (cut_after > 0) {
		cut_after--;
	}
	writes++;
	store(offset, data, len);
	return 0;
}

int flash_erase(const struct device *dev, off_t offset, size_t size)
{
	static const uint8_t ff[FAKE_FLASH_LINE] = {
		0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
		0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF,
	};

	(void)dev;
	erases++;
	if (!in_range(offset, size)) {
		return -EINVAL;
	}
	for (size_t done = 0; done < size; done += FAKE_FLASH_LINE) {
		store(offset + (off_t)done, ff,
		      size - done < FAKE_FLASH_LINE ? size - done : FAKE_FLASH_LINE);
	}
	return 0;
}
