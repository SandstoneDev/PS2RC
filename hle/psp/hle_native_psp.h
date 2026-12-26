#ifndef HLE_NATIVE_PSP_H
#define HLE_NATIVE_PSP_H
/* Single game-thread owner. Bootstrap before volatile/guest allocation; finish
 * only after all workers, audio/ME/GE, volatile and guest memory are released. */
int hle_native_bootstrap(void);
int hle_native_finish(void);
int hle_native_busy(void);
const char *hle_native_card_root(void);
#endif
