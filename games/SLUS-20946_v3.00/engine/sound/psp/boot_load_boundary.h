/* Initial loading-screen completion: state observation only, no guest writes. */
#ifndef PS2RC_BOOT_LOAD_BOUNDARY_H
#define PS2RC_BOOT_LOAD_BOUNDARY_H
#include <stdint.h>
typedef struct { unsigned armed, ended; } BootLoadBoundary;
static inline int bm_load_boundary(BootLoadBoundary *s, int enabled, uint64_t mainloop,
                                  unsigned active, unsigned shutdown, unsigned finished, unsigned fading)
{
    if (!enabled || s->ended) return 0;
    if (mainloop) { s->ended=1; return 0; }
    if (active) s->armed=1;
    if (!s->armed || !shutdown || !finished || fading) return 0;
    s->ended=1;
    return 1;
}
#endif
