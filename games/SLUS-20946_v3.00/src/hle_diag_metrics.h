/* Optional diagnostic counters. Observations are sampled buffer visibility, never exact LCD latch counts. */
#ifndef HLE_DIAG_METRICS_H
#define HLE_DIAG_METRICS_H
#include <stdint.h>
enum { HDM_GAME, HDM_MENU, HDM_MOVIE, HDM_KINDS };
typedef struct {
    uint64_t attempt[HDM_KINDS], accepted[HDM_KINDS], error[HDM_KINDS];
    uint64_t observed[HDM_KINDS], unobserved[HDM_KINDS];
    uint64_t ticks, flips, no_show, multi_show, game_ms, physics_us, vcycles, clock_reset, obs_invalid;
} HdmCounts;
typedef struct {
    HdmCounts total;
    uint64_t serial, pending_seq, excluded_us, exclude_start_us, tick_flips, last_vcycles;
    uint32_t pending_vcount, last_game_ms;
    int pending_kind, pending_buffer, pending_distinct, last_buffer, tick_started;
    unsigned exclude_mask;
} HdmState;
typedef struct { HdmCounts total; uint64_t now_us, excluded_us; int valid; } HdmCursor;
typedef struct {
    HdmCounts delta;
    uint64_t now_us, wall_us, active_us, excluded_us, pending_seq;
    int pending_kind, balanced;
} HdmSnapshot;
void hdm_init(HdmState *s);
void hdm_flip(HdmState *s);
void hdm_request(HdmState *s, int kind, int buffer, uint32_t vcount, int rc);
void hdm_observe(HdmState *s, uint32_t vcount, int buffer, int valid);
void hdm_exclude(HdmState *s, int kind, int on, uint64_t now_us);
void hdm_tick(HdmState *s, uint64_t now_us, uint32_t game_ms, uint32_t step_us, uint64_t vcycles);
int hdm_snapshot(const HdmState *s, HdmCursor *c, uint64_t now_us, HdmSnapshot *w);
int hdm_balanced(const HdmState *s);
uint32_t hdm_rate10(uint64_t n, uint64_t us);
uint32_t hdm_ratio1000(uint64_t n_us, uint64_t us);
int hdm_osd(const HdmSnapshot *w, const char *label, char *out, unsigned n);
int hdm_osd_compact(const HdmSnapshot *w, char *out, unsigned n);
/* Runtime adapter in hle_bl.c; config is read on the game thread before GE workers start. */
extern int hle_diag_metrics_on;
void hle_diag_metrics_init(void);
void hle_diag_metrics_flip(void);
void hle_diag_metrics_request(int kind, int buffer, uint32_t vcount, int rc);
void hle_diag_metrics_observe(uint32_t vcount, int buffer, int valid);
void hle_diag_metrics_exclude(int kind, int on);
int hle_diag_metrics_osd(char *out, unsigned n);
#endif
