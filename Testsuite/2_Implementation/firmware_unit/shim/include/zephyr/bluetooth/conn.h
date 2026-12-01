#ifndef SHIM_ZEPHYR_BLUETOOTH_CONN_H
#define SHIM_ZEPHYR_BLUETOOTH_CONN_H
#include "shim_common.h"

struct bt_conn;

struct bt_conn_cb {
	void (*connected)(struct bt_conn *conn, uint8_t err);
	void (*disconnected)(struct bt_conn *conn, uint8_t reason);
	void (*recycled)(void);
};

/* Real Zephyr places these in an iterable section; the host shim registers
 * them at program start, so a test can play the end of a link
 * (shim_bt_conn_recycled()). Connections themselves are covered by the
 * hardware tests.
 */
void shim_bt_conn_cb_register(const struct bt_conn_cb *cb);
/* Calls every registered recycled callback (the link has ended). */
void shim_bt_conn_recycled(void);

#define BT_CONN_CB_DEFINE(_name) \
	static const struct bt_conn_cb _name; \
	__attribute__((constructor)) static void _name##_shim_register(void) \
	{ \
		shim_bt_conn_cb_register(&_name); \
	} \
	static const struct bt_conn_cb _name
#endif
