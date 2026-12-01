#ifndef NUS_H
#define NUS_H

#include <stdbool.h>

struct k_work;

int nus_service_init(void);
bool nus_is_connected(void);
/* Submits work to the NUS transfer queue (S2 watchdog probe). */
int nus_transfer_submit(struct k_work *work);

#endif
