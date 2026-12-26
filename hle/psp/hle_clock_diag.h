/* Raw diagnostic units, shared by the PSP probe and its host regression gate. */
#ifndef HLE_CLOCK_DIAG_H
#define HLE_CLOCK_DIAG_H
#include <stdint.h>
#include <stdio.h>

typedef struct {
    uint32_t elapsed_us, sys_cycles, cpu_cycles, sleep_cycles;
    int available;
} ClockDiagDelta;

static inline unsigned clock_diag_run(unsigned n, unsigned (*loop)(unsigned))
{
    /* The decrement/branch asm has no entry test: N=0 must never enter it. */
    return n ? loop(n) : 0;
}

static inline void clock_diag_delta(ClockDiagDelta *d, uint32_t t0, uint32_t t1,
                                   const uint32_t a[20], const uint32_t b[20], int available)
{
    d->elapsed_us = t1 - t0;       /* modulo 2^32; probe windows are much shorter than one wrap */
    d->available = available;
    d->sys_cycles = available ? b[1] - a[1] : 0;
    d->cpu_cycles = available ? b[2] - a[2] : 0;
    d->sleep_cycles = available ? b[7] - a[7] : 0;
}

static inline int clock_diag_format(char *out, unsigned n, const char *kind, unsigned iters,
                                    const ClockDiagDelta *d)
{
    if (!d->available)
        return snprintf(out, n, "clock diag probe kind=%s N=%u elapsed_us=%u counters=unavailable excluded=1\n",
                        kind, iters, (unsigned)d->elapsed_us);
    return snprintf(out, n, "clock diag probe kind=%s N=%u elapsed_us=%u counters=raw d_sys=%u d_cpu=%u "
                    "d_sleep=%u excluded=1\n", kind, iters, (unsigned)d->elapsed_us,
                    (unsigned)d->sys_cycles, (unsigned)d->cpu_cycles, (unsigned)d->sleep_cycles);
}
#endif
