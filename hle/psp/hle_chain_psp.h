#ifndef HLE_CHAIN_PSP_H
#define HLE_CHAIN_PSP_H
#include "hle_chain.h"
extern const HleChainOps hle_chain_psp_ops;
/* Error sink is the platform's screen + a separately reopened/closed error-only log append. */
void hle_chain_psp_error(const char *why, int rc);
int hle_chain_psp_cancelled(void);
#endif
