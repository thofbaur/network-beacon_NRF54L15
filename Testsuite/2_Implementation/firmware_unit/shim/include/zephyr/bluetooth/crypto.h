#ifndef SHIM_ZEPHYR_BLUETOOTH_CRYPTO_H
#define SHIM_ZEPHYR_BLUETOOTH_CRYPTO_H

#include <stddef.h>

/* Deterministic: byte i of call n is (n * 16 + i) & 0xff; returns
 * shim_bt.rand_err (no bytes written then).
 */
int bt_rand(void *buf, size_t len);

#endif
