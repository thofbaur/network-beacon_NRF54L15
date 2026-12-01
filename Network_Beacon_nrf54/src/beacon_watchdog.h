#ifndef BEACON_WATCHDOG_H_
#define BEACON_WATCHDOG_H_

#include <stdbool.h>

/* S2: hardware watchdog, running in sleep, paused only while a debugger
 * halts the CPU. Fed from the system work queue every
 * CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS, and only when
 * - the storage work queue and the NUS transfer queue have run the probe
 *   work item posted in an earlier round, and
 * - advertising runs (or a connection is up), checked in two consecutive
 *   rounds before it counts as failed.
 * A hang of any of the three queues, or advertising that does not come
 * back, ends in a watchdog reset after CONFIG_DSA_WATCHDOG_TIMEOUT_MS.
 */
int beacon_watchdog_init(void);

/* One feed round (the periodic work item's body); returns true if the
 * watchdog was fed. Exposed for the unit tests. */
bool beacon_watchdog_round(void);

#endif /* BEACON_WATCHDOG_H_ */
