/* Fake of the nus.c entry points used by radio.c. */
#include <stdbool.h>

#include "fake_peers.h"

int nus_service_init(void)
{
	return fake_peers.nus_init_err;
}

bool nus_is_connected(void)
{
	return fake_peers.nus_connected;
}

#include <zephyr/kernel.h>

int nus_transfer_submit(struct k_work *work)
{
	fake_peers.nus_transfer_submits++;
	if (fake_peers.nus_transfer_hung) {
		return 1; /* queued, never run */
	}
	return k_work_submit(work);
}
