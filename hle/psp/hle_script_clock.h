/* Developer scripts on the PSP. Host CLI --pad remains absolute virtual time. */
#ifndef HLE_SCRIPT_CLOCK_H
#define HLE_SCRIPT_CLOCK_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Same active clock as the finite run chain, also available without a chain:
 * starts at first mainloop; excludes known menu/movie durations only. Arbitrary
 * loading after first mainloop has no generic signal and remains included. */
uint64_t hle_plat_active_us(void);
/* script_clock=gameplay selects active seconds; absent/virtual keeps legacy
 * hle_vtime/EE_HZ. Gameplay mode returns -1 before first mainloop. No warmup is
 * subtracted: a 5-11 event begins after five active seconds, including warmup. */
double hle_plat_script_seconds(void);
const char *hle_plat_script_clock(void);
#ifdef __cplusplus
}
#endif
#endif
