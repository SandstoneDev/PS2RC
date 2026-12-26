/* Finite developer run chain. Pure policy, also compiled by the host tests. */
#ifndef HLE_CHAIN_H
#define HLE_CHAIN_H
#include <stdint.h>
#define HLE_CHAIN_PATH 128
#define HLE_CHAIN_LABEL 32
#define HLE_CHAIN_MAX 16
#define HLE_CHAIN_ARG "--ps2rc-chain="
#define HLE_CHAIN_TOKEN 96
enum { HLE_CHAIN_SAVE, HLE_CHAIN_AUDIO, HLE_CHAIN_ME, HLE_CHAIN_GE,
       HLE_CHAIN_WORKERS, HLE_CHAIN_PROF, HLE_CHAIN_RELEASE, HLE_CHAIN_FILES,
       HLE_CHAIN_STAGES };
typedef struct {
    char next[HLE_CHAIN_PATH], label[HLE_CHAIN_LABEL];
    unsigned index, count, seconds, warmup;
    unsigned stage, seen;
    uint32_t failed_mask;
    unsigned failed_stage;
    int failed_rc;
    int invalid, failed, attempted, clock_started, clock_active, due;
    uint64_t last_us, active_us;
} HleChain;
typedef struct {
    int (*target)(const char *path, const char *label, unsigned index, unsigned count);
    int (*launch)(const char *path, const char *label, unsigned index, unsigned count);
    void (*xmb)(void);
    void (*error)(const char *why, int rc);
} HleChainOps;
void hle_chain_init(HleChain *c);
int hle_chain_set(HleChain *c, const char *key, const char *value);
int hle_chain_validate(HleChain *c, const char *current_eboot);
int hle_chain_path(const char *path);
int hle_chain_parse(HleChain *c, const char *text, unsigned size);
int hle_chain_pbp(const unsigned char *header, unsigned size, uint64_t file_size);
int hle_chain_handoff(HleChain *c, const char *token);
int hle_chain_user_stub(uint32_t first, uint32_t second);
int hle_chain_tick(HleChain *c, uint64_t now_us, int active);
int hle_chain_stage(HleChain *c, unsigned stage, int rc);
int hle_chain_finish(HleChain *c, int eligible, const HleChainOps *ops);
#endif
