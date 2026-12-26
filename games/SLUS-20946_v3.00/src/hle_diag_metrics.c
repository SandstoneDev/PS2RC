/* Event-only accumulator: wall/active clocks and display observation conservation. No PSP calls. */
#include <string.h>
#include <stdio.h>
#include "hle_diag_metrics.h"

void hdm_init(HdmState *s)
{
    memset(s, 0, sizeof *s);
    s->pending_kind = s->pending_buffer = s->last_buffer = -1;
}
void hdm_flip(HdmState *s) { s->total.flips++; }
void hdm_request(HdmState *s, int kind, int buffer, uint32_t vcount, int rc)
{
    if (kind < 0 || kind >= HDM_KINDS) return;
    s->total.attempt[kind]++;
    if (rc < 0) { s->total.error[kind]++; return; }
    s->total.accepted[kind]++;
    /* The old request may have been shown BETWEEN observations. Retire as unknown, never as proven dropped. */
    if (s->pending_seq) s->total.unobserved[s->pending_kind]++;
    s->pending_seq = ++s->serial;
    s->pending_kind = kind;
    s->pending_buffer = buffer;
    s->pending_vcount = vcount;
    s->pending_distinct = s->last_buffer >= 0 && s->last_buffer != buffer;
}
void hdm_observe(HdmState *s, uint32_t vcount, int buffer, int valid)
{
    if (!valid) { s->total.obs_invalid++; s->last_buffer = -1; return; }
    /* A later VCount plus the same pointer does NOT prove a new image. Require a stable DISTINCT pre-request
       framebuffer, then observe the requested buffer on a later field. Same-buffer / unknown-baseline requests
       remain pending and retire as unobserved_unknown if superseded. Never promote them from a later sample. */
    if (s->pending_seq && s->pending_distinct && s->pending_buffer == buffer &&
        (uint32_t)(vcount - s->pending_vcount) != 0) {
        s->total.observed[s->pending_kind]++;
        s->pending_seq = 0;
    }
    s->last_buffer = buffer;
}
void hdm_exclude(HdmState *s, int kind, int on, uint64_t now_us)
{
    if (kind != HDM_MENU && kind != HDM_MOVIE) return;
    unsigned bit = 1u << kind, before = s->exclude_mask;
    if (on) s->exclude_mask |= bit; else s->exclude_mask &= ~bit;
    if (!before && s->exclude_mask) s->exclude_start_us = now_us;
    if (before && !s->exclude_mask) s->excluded_us += now_us - s->exclude_start_us;
}
void hdm_tick(HdmState *s, uint64_t now_us, uint32_t game_ms, uint32_t step_us, uint64_t vcycles)
{
    (void)now_us;
    if (s->tick_started) {
        uint64_t flips = s->total.flips - s->tick_flips;
        s->total.ticks++;
        if (!flips) s->total.no_show++;
        if (flips > 1) s->total.multi_show++;
        uint32_t ms = game_ms - s->last_game_ms; /* uint32 guest-clock wrap is valid */
        if (ms > 0x7fffffffu) s->total.clock_reset++; else s->total.game_ms += ms;
        s->total.physics_us += step_us;
        if (vcycles >= s->last_vcycles) s->total.vcycles += vcycles - s->last_vcycles;
    }
    s->tick_started = 1;
    s->last_game_ms = game_ms;
    s->last_vcycles = vcycles;
    s->tick_flips = s->total.flips;
}
int hdm_balanced(const HdmState *s)
{
    for (int k = 0; k < HDM_KINDS; k++) {
        uint64_t pending = s->pending_seq && s->pending_kind == k;
        if (s->total.attempt[k] != s->total.accepted[k] + s->total.error[k] ||
            s->total.accepted[k] != s->total.observed[k] + s->total.unobserved[k] + pending) return 0;
    }
    return 1;
}
int hdm_snapshot(const HdmState *s, HdmCursor *c, uint64_t now_us, HdmSnapshot *w)
{
    uint64_t excluded = s->excluded_us + (s->exclude_mask ? now_us - s->exclude_start_us : 0);
    memset(w, 0, sizeof *w);
    if (c->valid) {
        w->now_us = now_us;
        w->wall_us = now_us - c->now_us;
        w->excluded_us = excluded - c->excluded_us;
        w->active_us = w->wall_us > w->excluded_us ? w->wall_us - w->excluded_us : 0;
        for (int k = 0; k < HDM_KINDS; k++) {
#define HDM_DIFF_ARRAY(a) w->delta.a[k] = s->total.a[k] - c->total.a[k]
            HDM_DIFF_ARRAY(attempt); HDM_DIFF_ARRAY(accepted); HDM_DIFF_ARRAY(error);
            HDM_DIFF_ARRAY(observed); HDM_DIFF_ARRAY(unobserved);
#undef HDM_DIFF_ARRAY
        }
#define HDM_DIFF(a) w->delta.a = s->total.a - c->total.a
        HDM_DIFF(ticks); HDM_DIFF(flips); HDM_DIFF(no_show); HDM_DIFF(multi_show); HDM_DIFF(game_ms);
        HDM_DIFF(physics_us); HDM_DIFF(vcycles); HDM_DIFF(clock_reset); HDM_DIFF(obs_invalid);
#undef HDM_DIFF
        w->pending_seq = s->pending_seq;
        w->pending_kind = s->pending_kind;
        w->balanced = hdm_balanced(s);
    }
    int ready = c->valid;
    c->valid = 1; c->now_us = now_us; c->excluded_us = excluded; c->total = s->total;
    return ready;
}
uint32_t hdm_rate10(uint64_t n, uint64_t us) { return us ? (uint32_t)(n * 10000000u / us) : 0; }
uint32_t hdm_ratio1000(uint64_t n_us, uint64_t us) { return us ? (uint32_t)(n_us * 1000u / us) : 0; }

int hdm_osd(const HdmSnapshot *w, const char *label, char *out, unsigned n)
{
    if (!label || !*label) label = "diag";
    if (!w || !w->active_us) return snprintf(out, n, "%.19s G req - obs - T -", label);
    uint32_t req = hdm_rate10(w->delta.accepted[HDM_GAME], w->active_us),
             obs = hdm_rate10(w->delta.observed[HDM_GAME], w->active_us), ticks = hdm_rate10(w->delta.ticks, w->active_us);
    return snprintf(out, n, "%.19s G req %u.%u obs %u.%u T %u.%u", label,
                    (unsigned)(req / 10), (unsigned)(req % 10), (unsigned)(obs / 10), (unsigned)(obs % 10),
                    (unsigned)(ticks / 10), (unsigned)(ticks % 10));
}

/* The same accepted-game-request / active-wall rate as the detailed OSD's req field.
   Observed buffers remain a sampled lower bound in diagnostics, not an exact LCD frame count. */
int hdm_osd_compact(const HdmSnapshot *w, char *out, unsigned n)
{
    if (!w || !w->active_us) return snprintf(out, n, "FPS --.-");
    uint32_t req = hdm_rate10(w->delta.accepted[HDM_GAME], w->active_us);
    if (req > 9999u) return snprintf(out, n, "FPS >999.9");
    return snprintf(out, n, "FPS %u.%u", (unsigned)(req / 10), (unsigned)(req % 10));
}
