/* hle_aw_psp.c - PSP only. Two independent parts:
 *
 * A. Automatic test results (no photos of the screen needed). Lines of the end-of-run report are collected while
 *    the run ends (the A/B module's screen lines through hle_plat_result_line, selected log lines - main-loop time,
 *    hitch summary, A/B report, clock - through a prefix tee in hle_psp.c's log writer). At the end hle_psp.c writes
 *    them as one block into session.log and into <EBOOT dir>results_<seq>.txt (seq = the shared `run: sequence`
 *    counter), and hle_aw_shot saves the displayed frame buffer as shot_<seq>_<tag>.bmp: the final text console
 *    ("results") and, with an A/B, one game frame per variant (the in-run A/B, ab_shots). The display buffer is read
 *    through the uncached VRAM alias: the end screen is the CPU-written console (hle_ge.c's buffer T, or the boot's
 *    8888 debug screen); a GE frame shown on the display is never a GE draw target (hle_ge.c draws into P and copies
 *    into a buffer that is neither displayed nor pending), so the read races nothing. (PPSSPP's hardware backends keep
 *    GE output on the host GPU: a GE frame read this way is stale or black there - booleans only.) Card space: at most
 *    results_keep (default 20) results_*.txt and as many shot_*.bmp per folder; the oldest sequence numbers go first.
 *
 * 2026-10-20: the game bakes no clock any more (section C: the clock policy + the clock log). Of B below,
 *    only ARK's own ladder (cpu_clock_method=ark, cpu_auto, cpu_clock_at) is left; our own PLL writes (the method,
 *    the walk-back at exit / on a hot battery) are removed - they switched consoles off. No clock change on a PS Vita.
 *
 * B. cpu_clock_mhz=N (at the user's own risk; absent = nothing, the default stays at 333). The method
 *    of the PLL multiplier numerator of
 *    0xBC1000FC, written from kernel mode (kubridge kuKernelCall) one step at a time with interrupts off, RAM-only, reset
 *    by any reboot. Safety rules:
 *      - only ONCE at boot, before the watchdog / audio / Media Engine / GE / disc threads exist, no card I/O near the
 *        write (the developer's engine died when a card write met a multiplier change; ARK's ramp, which does no I/O,
 *        never did): one log line before (committed), 300 ms quiet, the ramp (one unit per step, see below),
 *        300 ms quiet, then the log lines of what happened;
 *      - only on the measured board: family B (09g, PSP-3000: msb 0x0122, den 2) in its known idle state (index 5,
 *        1:1 domains, numerator 73 = 333 MHz); everything else = refused, 333 kept;
 *      - never above numerator 88 = 401 MHz, the developer's measured ceiling (452 MHz switched the console off);
 *      - the clock is checked after the ramp by a calibrated CPU loop (scePowerGetCpuClockFrequency cannot see a PLL
 *        change): outside +-8 % of the expected value, or the register not taking the value -> straight back to 333;
 *      - every cpu_clock_log_s seconds (default 10) one log line from the watchdog: the register's MHz, the loop's MHz,
 *        battery temperature + level, the display's vblank rate; battery temperature >= cpu_clock_maxtemp (default
 *        50 C) twice in a row -> back to 333 at run time (the one run-time change: an emergency, with the log
 *        semaphore held so no session.log write runs next to it);
 *      - the exit sequence ramps back to 333 before sceKernelExitGame (the XMB would otherwise keep the overclock).
 *    cpu_clock_mhz=333 = the same instrument without any register write (the control folders). The emulator has no
 *    PLL: refused there, the instrument lines still run (booleans only).
 *
 *    The first ramp (5 numerator units per kernel call back to back,
 *    a vblank wait before each, 100 ms pauses) switched the 3008 off on the boot ramp. The ramp is now in the shape of
 *    ARK-5's ladder, the only multiplier change with 0 deaths on that console (ARK-5's sources):
 *    ONE unit per kernel call, the current value written first, ~6 ms settle, 100 us pauses, no vblank wait. Two more
 *    keys: cpu_clock_method=ark (ARK-5's own ladder through sctrlHENSetSpeed(483) - it always ends at numerator 80 =
 *    365 MHz on this board, first dipping to 55 = 251 MHz; own = the default) and cpu_clock_restore=0|1 (default 1:
 *    walk back to 333 at exit; 0 = leave it, as ARK does).
 */
#include <pspkernel.h>
#include <pspdisplay.h>
#include <psppower.h>
#include <pspiofilemgr.h>
#include "ps2rc_kcall.h"                 /* KUBridge kernel call (own import) */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "hle.h"
#include "hle_cfg.h"
#include "hle_paths_psp.h"                 /* the shared ps2rc.cfg table */
#include "hle_aw_psp.h"
#include "hle_mem_psp.h"                  /* hle_mem_seconfig (is ARK there?) */
#include "hle_clock_diag.h"

/* ================================================================== A. results */
static char res_buf[12288];
static unsigned res_len, res_lines, res_dropped;
static int res_frozen;

void hle_aw_result_add(const char *s, size_t n)
{
    if (res_frozen || !n) return;
    if (res_len + n + 2 > sizeof res_buf) { res_dropped++; return; }
    memcpy(res_buf + res_len, s, n);
    res_len += (unsigned)n;
    if (res_buf[res_len - 1] != '\n') res_buf[res_len++] = '\n';
    res_lines++;
}

void hle_plat_result_line(const char *line) { hle_aw_result_add(line, strlen(line)); }

/* the log lines that belong to the results block (whole lines from LOG / say; checked on the game thread only) */
static const char *const tee_prefix[] = {
    "main-loop real time", "hitch all", "hitch after", "AB on", "AB variant ", "AB report", "AB GE v", "AB median",
    "AB result", "AB floor", "AB REFUSED", "AB part ended", "AB shot", "x_fxskip", "ge_busy: ",
    "clock", "speed: summary", "result=", "CRASH:", "tune ("};
void hle_aw_result_tee(const char *s, size_t n)
{
    if (res_frozen || n < 6) return;
    for (unsigned i = 0; i < sizeof tee_prefix / sizeof tee_prefix[0]; i++) {
        size_t k = strlen(tee_prefix[i]);
        if (n >= k && !memcmp(s, tee_prefix[i], k)) { hle_aw_result_add(s, n); return; }
    }
}

const char *hle_aw_results(unsigned *len, unsigned *lines, unsigned *dropped)
{
    *len = res_len;
    *lines = res_lines;
    *dropped = res_dropped;
    return res_buf;
}

void hle_aw_results_freeze(void) { res_frozen = 1; }

/* keep at most `keep` files <prefix><seq>... in dir: the lowest sequence numbers are deleted first */
#define CAP_MAX 256
int hle_aw_cap_files(const char *dir, const char *prefix, const char *suffix, int keep)
{
    static struct { char name[64]; unsigned seq; } f[CAP_MAX];
    int n = 0, removed = 0;
    size_t pl = strlen(prefix), sl = strlen(suffix);
    SceUID d = sceIoDopen(dir);
    if (d < 0) return -1;
    SceIoDirent e;
    for (;;) {
        memset(&e, 0, sizeof e);                                   /* d_private must be 0 (fatms) */
        if (sceIoDread(d, &e) <= 0) break;
        const char *nm = e.d_name;
        size_t l = strlen(nm);
        if (l <= pl + sl || l >= sizeof f[0].name || strncmp(nm, prefix, pl) || strcmp(nm + l - sl, suffix)) continue;
        if (nm[pl] < '0' || nm[pl] > '9') continue;
        if (n >= CAP_MAX) break;
        snprintf(f[n].name, sizeof f[n].name, "%s", nm);
        f[n].seq = (unsigned)strtoul(nm + pl, NULL, 10);
        n++;
    }
    sceIoDclose(d);
    while (n > keep && keep >= 0) {
        int o = 0;
        for (int i = 1; i < n; i++)
            if (f[i].seq < f[o].seq || (f[i].seq == f[o].seq && strcmp(f[i].name, f[o].name) < 0)) o = i;
        char path[320];
        snprintf(path, sizeof path, "%s%s", dir, f[o].name);
        if (sceIoRemove(path) >= 0) removed++;
        f[o] = f[n - 1];
        n--;
    }
    return removed;
}

/* the displayed frame buffer -> <dir>shot_<seq>_<tag>.bmp (24-bit, 480x272); 0 = written, < 0 = not (out = why) */
int hle_aw_shot(const char *dir, unsigned seq, const char *tag, int keep, char *out, unsigned outn)
{
    void *top = NULL;
    int bw = 0, pf = 0;
    out[0] = 0;
    if (sceDisplayGetFrameBuf(&top, &bw, &pf, PSP_DISPLAY_SETBUF_IMMEDIATE) < 0 || !top) {
        snprintf(out, outn, "no display buffer");
        return -1;
    }
    uint32_t phys = (uint32_t)(uintptr_t)top & 0x1FFFFFFFu;
    if (phys < 0x04000000u || phys >= 0x04400000u || bw < 480 || bw > 1024 || pf < 0 || pf > 3) {
        snprintf(out, outn, "display buffer %08x stride %d format %d not readable", (unsigned)(uintptr_t)top, bw, pf);
        return -2;
    }
    const int W = 480, H = 272, bpp = pf == 3 ? 4 : 2;
    if (phys + (uint32_t)(bw * H * bpp) > 0x04400000u) { snprintf(out, outn, "display buffer beyond VRAM"); return -2; }
    const volatile uint8_t *vram = (const volatile uint8_t *)(uintptr_t)(phys | 0x40000000u);   /* uncached */
    char name[96], path[320];
    snprintf(name, sizeof name, "shot_%u_%s.bmp", seq, tag);
    snprintf(path, sizeof path, "%s%s", dir, name);
    SceUID fd = sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd < 0) { snprintf(out, outn, "cannot create %s (%08x)", name, (unsigned)fd); return -3; }
    uint8_t h[54];
    uint32_t img = (uint32_t)(W * 3 * H);
    memset(h, 0, sizeof h);
    h[0] = 'B';
    h[1] = 'M';
    uint32_t v[] = {54u + img, 0, 54, 40, (uint32_t)W, (uint32_t)H};
    memcpy(h + 2, &v[0], 4);
    memcpy(h + 10, &v[2], 4);
    memcpy(h + 14, &v[3], 4);
    memcpy(h + 18, &v[4], 4);
    memcpy(h + 22, &v[5], 4);
    h[26] = 1;
    h[28] = 24;
    memcpy(h + 34, &img, 4);
    int ok = sceIoWrite(fd, h, sizeof h) == (int)sizeof h;
    static uint8_t rows[16 * 480 * 3];
    for (int y0 = H - 1; ok && y0 >= 0; y0 -= 16) {                /* BMP rows bottom-up, 16 per write */
        int k = 0;
        for (int y = y0; y > y0 - 16 && y >= 0; y--) {
            const volatile uint8_t *r = vram + (size_t)y * (size_t)bw * (size_t)bpp;
            for (int x = 0; x < W; x++) {
                unsigned R, G, B;
                if (pf == 3) {
                    uint32_t p = *(const volatile uint32_t *)(r + 4 * x);   /* ABGR: R in the low byte */
                    R = p & 255u; G = (p >> 8) & 255u; B = (p >> 16) & 255u;
                } else {
                    unsigned p = *(const volatile uint16_t *)(r + 2 * x);
                    if (pf == 0) { R = (p & 31u) << 3; G = ((p >> 5) & 63u) << 2; B = ((p >> 11) & 31u) << 3; }
                    else if (pf == 1) { R = (p & 31u) << 3; G = ((p >> 5) & 31u) << 3; B = ((p >> 10) & 31u) << 3; }
                    else { R = (p & 15u) << 4; G = ((p >> 4) & 15u) << 4; B = ((p >> 8) & 15u) << 4; }
                    R |= R >> 5; G |= G >> 6; B |= B >> 5;
                }
                rows[k++] = (uint8_t)B;
                rows[k++] = (uint8_t)G;
                rows[k++] = (uint8_t)R;
            }
        }
        ok = sceIoWrite(fd, rows, k) == k;
    }
    sceIoClose(fd);
    if (!ok) { snprintf(out, outn, "%s: write failed (card full?)", name); return -4; }
    int rm = keep > 0 ? hle_aw_cap_files(dir, "shot_", ".bmp", keep) : 0;
    snprintf(out, outn, "%s (display %08x stride %d format %d)%s", name, (unsigned)(uintptr_t)top, bw, pf,
             rm > 0 ? ", older shots deleted" : "");
    return 0;
}

/* ================================================================== B. CPU clock (cpu_clock_mhz) */
#define HW(a) (*((volatile unsigned int *)(a)))
#define CK_NUM_REST 73u                     /* family B (09g): numerator of 333 MHz */
#define CK_NUM_ARK 80u                      /* ARK-5's ladder ends at num(483) = 483*2/12 = 80 = 365 MHz */
static int ck_req;                          /* cpu_clock_mhz (0 = key absent: nothing at all) */
static int ck_diag;                         /* opt-in raw diagnostics: never change a clock */
static int ck_log_s = 10, ck_maxtemp = 50;
static int ck_ark;                          /* cpu_clock_method=ark - ARK-5's own ladder (sctrlHENSetSpeed) */
static int ck_restore = 1;                  /* cpu_clock_restore=0 leaves the PLL as it is at exit */
static int ck_ark_req = 483;                /* cpu_clock_ark_req - the value passed to sctrlHENSetSpeed */
static int ck_early;                        /* cpu_clock_early=1 - before the crash-handler module loads */
void at_sctrlHENSetSpeed(int cpu, int bus);  /* hle_mem_psp.c: SystemCtrlForUser import stub */
enum { CK_OFF, CK_STOCK, CK_OC, CK_REFUSED, CK_FALLBACK, CK_EXTERNAL };
static int ck_state = CK_OFF;
static const char *const ck_state_name[] = {"off", "333 (instrument only)", "overclocked", "refused (333 kept)",
                                            "fell back to 333", "changed outside the game"};
static int ck_emu, ck_kcall_ok, ck_board;        /* ck_board: family B in the known 333 MHz state at boot */
static unsigned ck_regs[4], ck_num_cur = CK_NUM_REST, ck_num_target;
static unsigned ck_ref_us;                  /* the CPU loop at 333 MHz (boot calibration) */
static int ck_boot_mhz, ck_min_mhz = 100000, ck_max_mhz, ck_checks, ck_temp0 = -1000, ck_temp_max = -1000, ck_temp_last;
static int ck_hot, ck_emerg_done;
static char ck_why[200];
static uint32_t ck_t0_us, ck_last_us, ck_last_vc;

void hle_aw_clock_cfg(const char *k, const char *v)
{
    if (!strcmp(k, "cpu_clock_mhz")) ck_req = atoi(v);
    else if (!strcmp(k, "cpu_clock_log_s")) ck_log_s = atoi(v) < 2 ? 2 : atoi(v);
    else if (!strcmp(k, "cpu_clock_maxtemp")) ck_maxtemp = atoi(v);
    else if (!strcmp(k, "cpu_clock_method")) ck_ark = !strcmp(v, "ark");
    else if (!strcmp(k, "cpu_clock_restore")) ck_restore = atoi(v) != 0;
    else if (!strcmp(k, "cpu_clock_ark_req")) ck_ark_req = atoi(v);
    else if (!strcmp(k, "cpu_clock_early")) ck_early = atoi(v) != 0;
}

int hle_aw_clock_on(void) { return ck_req > 0; }
int hle_aw_clock_early(void) { return ck_early; }

/* the numerator ARK-5's doOverclock ends at for sctrlHENSetSpeed(req) on this board (Compat/PSP/src/
   overclock.c: steps of 10 "MHz" from 333 while <= req, num = freq * 2 / 12 truncated): 454 -> 75 (342 MHz, the
   step an earlier in-game re-apply survived), 483 -> 80 (365 MHz); 0 = not a request ARK ladders (343..483) */
static unsigned ark_num(int req)
{
    if (req < 343 || req > 483) return 0u;
    unsigned theo = 333u + 10u * (unsigned)((req - 333) / 10);
    return theo * 2u / 12u;
}

/* KERNEL (kuKernelCall): the four PLL registers, read only */
static int k_pll_read(unsigned dst, unsigned z)
{
    (void)z;
    volatile unsigned *d = (volatile unsigned *)dst;
    d[0] = HW(0xbc100068);
    d[1] = HW(0xbc1000fc);
    d[2] = HW(0xbc200000);
    d[3] = HW(0xbc200004);
    __asm__ volatile("sync");
    return 0;
}

/* The own one-unit PLL walk and its ramp are REMOVED. Every own write of 0xBC1000FC switched a test console off
   (four different write shapes, 5 of 5 runs); the only multiplier change this runtime may still cause is
   ARK's own ladder through sctrlHENSetSpeed, and only when the player asks for it (overclock / cpu_clock_* keys). */

static int kcall2(void *fn, unsigned a1, unsigned a2, unsigned *ret)
{
    Ps2rcKCall a;
    memset(&a, 0, sizeof a);
    a.arg[0] = a1;
    a.arg[1] = a2;
    if (ps2rc_kcall(fn, &a) < 0) return 0;
    if (ret) *ret = a.ret[0];
    return 1;
}

int hle_psp_is_emulator(void);
static int is_emulator(void) { return hle_psp_is_emulator(); }

static int mhz_of(unsigned num) { return (int)((333u * num + 36u) / 73u); }

/* ================================================================== where are we running (read-only)
 * The CFW's SE configuration (sctrlSEGetConfig) tells the CFW and its CPU-clock setting for games; ARK's runtime
 * configuration (sctrlArkGetConfig) tells PSP or PS Vita. Layouts from the public ARK-4 / ARK-5 / psp-cfw-sdk sources
 * (include/systemctrl_se.h, systemctrl_ark.h): ARK SEConfig magic 0xB00B1E55, cpubus_clock at +12 (ARK-5: 0 default,
 * 1 133, 2 222, 3 333, 4 383, 5 403, 6 423, 7 443, 8 custom = custom_cpu_clock u16 at +36; ARK-4: 1 333, 2 133,
 * 3 222); Adrenaline's SEConfig starts with 0x192EFC3C 0x17BEB6AA; ARKConfig exec_mode at +144, (mode & 0x0C) == 0x08
 * = PS Vita. Nothing here writes anything. */
static int cp_env_done, cp_emu, cp_vita, cp_ark, cp_cpubus = -1, cp_custom_cpu, cp_exec_mode = -1;
static unsigned cp_semagic;
static char cp_env[200] = "not read";

static void cp_env_read(void)
{
    if (cp_env_done) return;
    cp_env_done = 1;
    cp_emu = is_emulator();
    if (cp_emu) { snprintf(cp_env, sizeof cp_env, "emulator"); return; }
    uint8_t b[256], a[256];
    int r = hle_mem_seconfig(b, sizeof b);
    uint32_t m2;
    memcpy(&cp_semagic, b, 4);
    memcpy(&m2, b + 4, 4);
    if (cp_semagic == 0x192EFC3Cu && m2 == 0x17BEB6AAu) {
        cp_vita = 1;
        snprintf(cp_env, sizeof cp_env, "Adrenaline (PS Vita) - SE config magic %08x %08x", cp_semagic, (unsigned)m2);
        return;
    }
    if (cp_semagic != 0xB00B1E55u) {
        snprintf(cp_env, sizeof cp_env, "CFW not ARK (sctrlSEGetConfig %08x, magic %08x%s)", (unsigned)r, cp_semagic,
                 b[0] == 0xA5 && b[1] == 0xA5 ? ": buffer untouched" : "");
        return;
    }
    cp_cpubus = b[12];
    cp_ark = hle_mem_arkconfig(a, sizeof a, 5) ? 5 : hle_mem_arkconfig(a, sizeof a, 4) ? 4 : 1;
    if (cp_ark == 5) cp_custom_cpu = b[36] | b[37] << 8;
    if (cp_ark != 1) {
        cp_exec_mode = a[144];
        cp_vita = (cp_exec_mode & 0x0C) == 0x08;
    }
    snprintf(cp_env, sizeof cp_env, "%s, exec_mode %d (%s), SE config cpubus_clock %d%s", cp_ark == 5 ? "ARK-5"
             : cp_ark == 4 ? "ARK-4" : "ARK (version unknown: no sctrlArkGetConfig)", cp_exec_mode,
             cp_exec_mode < 0 ? "?" : cp_vita ? "PS Vita" : (cp_exec_mode & 0x0C) == 0x04 ? "PSP" : "unknown device",
             cp_cpubus, cp_ark == 5 && cp_cpubus == 8 ? " (custom)" : "");
}

/* the CPU MHz the CFW applies to games by its own setting: 0 = none (its default: the game decides), -1 = a value we
   cannot name */
static int cp_cfw_clock(void)
{
    static const int ark5[8] = {0, 133, 222, 333, 383, 403, 423, 443}, ark4[4] = {0, 333, 133, 222};
    if (cp_cpubus <= 0) return 0;
    if (cp_ark == 5) return cp_cpubus < 8 ? ark5[cp_cpubus] : cp_cpubus == 8 && cp_custom_cpu > 0 ? cp_custom_cpu : -1;
    if (cp_ark == 4) return cp_cpubus < 4 ? ark4[cp_cpubus] : -1;
    return -1;
}

/* a register-only loop (fits in the I-cache, touches no memory): its time scales with the CPU clock alone.
   it is inline asm now - the C loop it replaces was a pure function of a constant, which gcc
   computed once outside the timed region, so every earlier clock log read "CPU loop 1 us" and the after-ramp check
   compared 333 with the target (a working 365 / 401 would have been judged FALLBACK and walked back by our own ramp
   before the next log line). */
static unsigned bench_loop(unsigned iters)
{
    __asm__ volatile(".set push\n.set noreorder\n"
                     "1: addiu %0, %0, -1\n"
                     "   bnez  %0, 1b\n"
                     "   nop\n"
                     ".set pop\n" : "+r"(iters) : : "memory");
    return iters;
}
static volatile unsigned bench_sink;
#define BENCH_ITERS 200000u                 /* ~1.8 ms at 333 MHz (az_oc measured 2 M iterations = 22.06 ms) */
static unsigned bench_us(int runs)          /* the fastest of `runs` (interrupts only make a run slower) */
{
    unsigned best = 0xFFFFFFFFu;
    for (int r = 0; r < runs; r++) {
        unsigned t0 = sceKernelGetSystemTimeLow();
        bench_sink = bench_loop(BENCH_ITERS);
        unsigned d = sceKernelGetSystemTimeLow() - t0;
        if (d && d < best) best = d;
    }
    return best;
}
static int bench_mhz(int runs)
{
    unsigned us = bench_us(runs);
    return ck_ref_us && us && us != 0xFFFFFFFFu ? (int)((333ull * ck_ref_us + us / 2u) / us) : 0;
}

static float vblank_hz(unsigned ms)
{
    unsigned v0 = sceDisplayGetVcount(), t0 = sceKernelGetSystemTimeLow();
    sceKernelDelayThread(ms * 1000u);
    unsigned v1 = sceDisplayGetVcount(), t1 = sceKernelGetSystemTimeLow();
    return t1 != t0 ? (float)(v1 - v0) * 1e6f / (float)(t1 - t0) : 0.0f;
}

static int read_regs(void)
{
    unsigned z = 0;
    if (ck_emu || !kcall2((void *)k_pll_read, (unsigned)(uintptr_t)ck_regs, 0, &z)) return 0;
    return 1;
}

/* family B (09g) in the state the developer measured: idle multiplier msb 0x0122 / den 2, ratio index 5, no apply pending,
   1:1 CPU / bus domains, numerator 73 (333 MHz) */
static int board_ok(char *why, unsigned n)
{
    unsigned ctl = ck_regs[0], mul = ck_regs[1];
    unsigned idx = ctl & 0x0fu, num = (mul >> 8) & 0xffu, den = mul & 0xffu, msb = (mul >> 16) & 0xffffu;
    if (den == 0u) { snprintf(why, n, "family C (den 0, PSP-E1000 street): no known PLL formula"); return 0; }
    if (msb != 0x0122u || den != 2u) {
        snprintf(why, n, "not the measured board (msb %04x den %u; family B / 09g PSP-3000 = msb 0122 den 2)", msb, den);
        return 0;
    }
    if ((ctl & 0x80u) || idx != 5u || ck_regs[2] != 0x01ff01ffu || ck_regs[3] != 0x01ff01ffu || num != CK_NUM_REST) {
        snprintf(why, n, "family B but not in the known 333 MHz state (index %u, apply %u, domains %08x/%08x, "
                 "numerator %u)", idx, (ctl >> 7) & 1u, ck_regs[2], ck_regs[3], num);
        return 0;
    }
    return 1;
}

/* cpu_clock_at=main|thread - ARK's sctrlHENSetSpeed(
   cpu_clock_ark_req, req / 2) at the very first line of main() (before the debug screen, threads, log) or of the game
   thread (after its FCR31 setup, before the log rotation): the bisection between the tiny test EBOOT (342 MHz lived 3
   of 3) and the game EBOOT (AZD1 died). It reads ps2rc.cfg itself (the log is not open yet), leaves a breadcrumb file
   az_preclock.txt (open / write / close + sceIoSync) before the call and again after it, measures the spin before /
   after, and the game logs the result later (hle_aw_preclock_report). Emulator: no call. */
static int pc_stage = -1, pc_req, pc_done, pc_t_call, pc_t_back;
static unsigned pc_spin0, pc_spin1;
static unsigned pc_spin(void)
{
    unsigned best = 0xFFFFFFFFu;
    for (int i = 0; i < 3; i++) {
        unsigned t0 = sceKernelGetSystemTimeLow();
        bench_sink = bench_loop(2000000u);
        unsigned d = sceKernelGetSystemTimeLow() - t0;
        if (d && d < best) best = d;
    }
    return best;
}
static void pc_mark(const char *dir, const char *txt)
{
    char path[320];
    snprintf(path, sizeof path, "%saz_preclock.txt", dir);
    SceUID fd = sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0777);
    if (fd >= 0) { sceIoWrite(fd, txt, strlen(txt)); sceIoClose(fd); }
    sceIoSync("ms0:", 0);
}
static int au_cfg = -1;                    /* cpu_auto (below); > 0 = the pre-clock stays off */
void hle_aw_preclock(const char *dir, int stage, unsigned t0_us)
{
    static const char *const names[] = {"main", "thread"};
    if (ck_diag) return;
    if (pc_done || au_cfg > 0) return;
    if (pc_stage < 0) {                                            /* the first caller reads the two keys */
        pc_stage = 99;                                             /* the shared table (hle_cfg.c) */
        (void)dir;                                                 /* = hle_plat_disc_root() (hle_psp.c) */
        const char *a = hle_cfg_get("cpu_clock_at");
        if (a) pc_stage = !strncmp(a, "main", 4) ? 0 : !strncmp(a, "thread", 6) ? 1 : 99;
        const char *r = hle_cfg_get("cpu_clock_ark_req");
        pc_req = r ? atoi(r) : 0;
        if (pc_req < 343 || pc_req > 483) pc_stage = 99;
    }
    if (pc_stage != stage) return;
    pc_done = 1;
    if (is_emulator()) { pc_done = 2; return; }
    cp_env_read();                                                 /* PS Vita: never */
    if (cp_vita) { pc_done = 3; return; }
    char l[200];
    pc_spin0 = pc_spin();
    pc_t_call = (int)((sceKernelGetSystemTimeLow() - t0_us) / 1000u);
    snprintf(l, sizeof l, "pre-clock at %s: calling sctrlHENSetSpeed(%d, %d) at %d ms, spin %u us - if this is the last "
             "line, the call switched the console off\n", names[stage], pc_req, pc_req / 2, pc_t_call, pc_spin0);
    pc_mark(dir, l);
    at_sctrlHENSetSpeed(pc_req, pc_req / 2);
    pc_t_back = (int)((sceKernelGetSystemTimeLow() - t0_us) / 1000u);
    pc_spin1 = pc_spin();
    snprintf(l, sizeof l, "pre-clock at %s: returned at %d ms, spin %u us = %u MHz\n", names[stage], pc_t_back, pc_spin1,
             pc_spin1 ? (333u * pc_spin0 + pc_spin1 / 2u) / pc_spin1 : 0u);
    pc_mark(dir, l);
}
void hle_aw_preclock_report(void (*logf)(const char *line))
{
    char l[400];
    if (!pc_done) return;
    if (pc_done == 2) { logf("clock pre-clock: REFUSED - emulator\n"); return; }
    if (pc_done == 3) { snprintf(l, sizeof l, "clock pre-clock: REFUSED - PS Vita (%s)\n", cp_env); logf(l); return; }
    unsigned r[4] = {0, 0, 0, 0};
    int rd = kcall2((void *)k_pll_read, (unsigned)(uintptr_t)r, 0, NULL);
    snprintf(l, sizeof l, "clock pre-clock at %s: sctrlHENSetSpeed(%d, %d) called at %d ms, returned at %d ms; "
             "spin %u -> %u us = CPU %u MHz; PLL %s mul %08x (numerator %u = %d MHz on 09g), ctl %08x, domains %08x %08x\n",
             pc_stage == 0 ? "main" : "thread", pc_req, pc_req / 2, pc_t_call, pc_t_back, pc_spin0, pc_spin1,
             pc_spin1 ? (333u * pc_spin0 + pc_spin1 / 2u) / pc_spin1 : 0u, rd ? "read" : "NOT read", r[1],
             (r[1] >> 8) & 0xffu, mhz_of((r[1] >> 8) & 0xffu), r[0], r[2], r[3]);
    logf(l);
}

/* ================================================================== cpu_auto
 * "the overclock switches itself on where it can, and off by itself if the game crashes because of it".
 * ps2rc.cfg:  cpu_auto=0 (off, the default) | 342 | 365;  cpu_auto_reset=N (any number: changing it re-arms after an
 * automatic switch-off).  At the first line of main() (where ARK's call lived in every measured
 * run) and only when ALL hold: not the emulator; ARK present (the sctrlSEGetConfig block's magic); the PLL in
 * family B's shape (09g-like: msb 0x0122, den 2, ratio index 5, 1:1 domains, numerator 73..80) - the only board
 * family where ARK's ladder was measured (342 = sctrlHENSetSpeed(454) -> numerator 75, 365 = 483 -> 80); our own
 * register writes are never used (they switched the console off every time).
 * Crash-safe: <data dir>oc_state.txt ("state=... mhz=... cfg=... fails=... reset=...") is written + sceIoSync BEFORE the
 * call as "pending"; it becomes "ok" after 60 s of main loop, or at a clean exit (X / HOME). A boot that finds
 * "pending" (the previous run crashed or lost power while overclocked, before 60 s / a clean exit) does NOT overclock,
 * counts a failure and writes "failed"; the next boot tries again, one step lower (365 -> 342); the second failure
 * writes "disabled" (no overclock until cpu_auto changes or cpu_auto_reset changes). A power-off AFTER the clean exit
 * (exit 6/6 - it happens at 333 too, console-intrinsic) finds "ok" and is ignored. A crash report (exception) at the
 * overclock before "ok" leaves "pending" = a failure. The PLL is left as ARK leaves it at exit (ARK's next boot resets). */
static int au_reset, au_active, au_target, au_fails, au_ran, au_t_call, au_t_back;
static unsigned au_num, au_spin0, au_spin1, au_main_t0, au_ok_done, au_regs[4];
static char au_path[320], au_prev[24], au_why[260];

static int au_key(const char *key, int def)       /* the shared table (hle_cfg.c) */
{
    const char *k = hle_cfg_get(key);
    return k ? atoi(k) : def;
}

static void au_write(const char *state)
{
    char b[160];
    int n = snprintf(b, sizeof b, "state=%s mhz=%d cfg=%d fails=%d reset=%d\n", state, au_target, au_cfg, au_fails,
                     au_reset);
    SceUID fd = sceIoOpen(au_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd >= 0) { sceIoWrite(fd, b, n); sceIoClose(fd); }
    sceIoSync("ms0:", 0);
}

void hle_aw_auto_boot(const char *dir, unsigned t0_us)
{
    char ddir[256];
    SceUID fd;
    au_cfg = 0;
    if (ck_diag) return;
    au_cfg = au_key("cpu_auto", 0);                /* the shared table (hle_cfg.c; dir = its folder) */
    au_reset = au_key("cpu_auto_reset", 0);
    if (au_cfg == 0) return;
    au_ran = 1;
    if (au_cfg != 342 && au_cfg != 365) {
        snprintf(au_why, sizeof au_why, "cpu_auto=%d is not a supported value (0, 342, 365): off", au_cfg);
        return;
    }
    snprintf(ddir, sizeof ddir, "%s", dir);
    const char *dd = hle_cfg_get("disc_dir");
    if (dd && !hle_paths_bundle()->enabled) {
        int i = 0;
        for (; *dd && *dd != '\n' && *dd != '\r' && i < (int)sizeof ddir - 2; dd++) ddir[i++] = *dd;
        if (i && ddir[i - 1] != '/') ddir[i++] = '/';
        ddir[i] = 0;
    }
    snprintf(au_path, sizeof au_path, "%soc_state.txt", ddir);
    char st[160] = "", stname[24] = "none";
    int smhz = 0, scfg = 0, sfails = 0, sreset = 0;
    fd = sceIoOpen(au_path, PSP_O_RDONLY, 0);
    if (fd >= 0) {
        int m = sceIoRead(fd, st, sizeof st - 1);
        sceIoClose(fd);
        st[m > 0 ? m : 0] = 0;
        if (sscanf(st, "state=%23s mhz=%d cfg=%d fails=%d reset=%d", stname, &smhz, &scfg, &sfails, &sreset) < 5)
            snprintf(stname, sizeof stname, "unreadable");
    }
    snprintf(au_prev, sizeof au_prev, "%s", stname);
    au_target = au_cfg;
    if (scfg != au_cfg || sreset != au_reset || !strcmp(stname, "none") || !strcmp(stname, "unreadable")) {
        au_fails = 0;                                              /* new value / reset number / no file: armed */
        if (strcmp(stname, "none")) snprintf(au_prev, sizeof au_prev, "re-armed (was %s)", stname);
    } else {
        au_fails = sfails;
        if (!strcmp(stname, "pending")) {                          /* the previous overclocked run never got to ok */
            au_fails++;
            au_target = smhz;
            au_write(au_fails >= 2 ? "disabled" : "failed");
            snprintf(au_why, sizeof au_why, "OC skipped after a failed run (the previous run at %d MHz crashed or "
                     "lost power before 60 s of play / a clean exit): failure %d of 2%s", smhz, au_fails,
                     au_fails >= 2 ? " - overclock now DISABLED (change cpu_auto or cpu_auto_reset to retry)"
                                   : " - the next run tries again one step lower");
            return;
        }
        if (!strcmp(stname, "disabled")) {
            snprintf(au_why, sizeof au_why, "overclock DISABLED after 2 failed runs (change cpu_auto or set "
                     "cpu_auto_reset to another number to retry)");
            return;
        }
    }
    if (is_emulator()) { snprintf(au_why, sizeof au_why, "REFUSED - emulator (no PLL, no ARK)"); return; }
    uint8_t cfgb[64];
    int sr = hle_mem_seconfig(cfgb, sizeof cfgb);
    uint32_t magic = (uint32_t)cfgb[0] | (uint32_t)cfgb[1] << 8 | (uint32_t)cfgb[2] << 16 | (uint32_t)cfgb[3] << 24;
    if (sr < 0 || magic != 0xB00B1E55u) {
        snprintf(au_why, sizeof au_why, "REFUSED - ARK not detected (sctrlSEGetConfig %08x, magic %08x)", (unsigned)sr,
                 (unsigned)magic);
        return;
    }
    cp_env_read();                                                 /* PS Vita: never */
    if (cp_vita) {
        snprintf(au_why, sizeof au_why, "REFUSED - PS Vita (%s): the game never sets the clock there", cp_env);
        return;
    }
    if (cp_cfw_clock() > 333 || cp_cfw_clock() < 0) {
        snprintf(au_why, sizeof au_why, "SKIPPED - ARK's own CPU clock setting for games (%s) decides; the game does "
                 "not call anything (set ARK's game clock to Default to use overclock=%d instead)", cp_env, au_cfg);
        return;
    }
    if (!kcall2((void *)k_pll_read, (unsigned)(uintptr_t)au_regs, 0, NULL)) {
        snprintf(au_why, sizeof au_why, "REFUSED - kernel call refused (kubridge)");
        return;
    }
    unsigned mul = au_regs[1], num0 = (mul >> 8) & 0xffu;
    if ((mul >> 16) != 0x0122u || (mul & 0xffu) != 2u || (au_regs[0] & 0x8fu) != 5u || au_regs[2] != 0x01ff01ffu ||
        au_regs[3] != 0x01ff01ffu || num0 < 73u || num0 > 80u) {
        snprintf(au_why, sizeof au_why, "REFUSED - not a tested board (PLL ctl %08x mul %08x domains %08x %08x; tested: "
                 "family B / 09g PSP-3000, mul 0122nn02 with numerator 73..80)", au_regs[0], mul, au_regs[2], au_regs[3]);
        return;
    }
    if (au_fails >= 1 && au_target == 365) au_target = 342;        /* one failure: one step lower */
    int req = au_target == 365 ? 483 : 454;
    unsigned want = au_target == 365 ? 80u : 75u;
    au_write("pending");
    au_spin0 = pc_spin();
    au_t_call = (int)((sceKernelGetSystemTimeLow() - t0_us) / 1000u);
    at_sctrlHENSetSpeed(req, req / 2);
    au_t_back = (int)((sceKernelGetSystemTimeLow() - t0_us) / 1000u);
    au_spin1 = pc_spin();
    kcall2((void *)k_pll_read, (unsigned)(uintptr_t)au_regs, 0, NULL);
    au_num = (au_regs[1] >> 8) & 0xffu;
    if (au_num == want) { au_active = 1; return; }
    au_write("ok");                                                /* nothing raised: nothing to protect */
    snprintf(au_why, sizeof au_why, "ARK's ladder did not reach numerator %u (register %08x): the game runs at %d MHz",
             want, au_regs[1], mhz_of(au_num));
}

int hle_aw_auto_active(void) { return au_active ? au_target : 0; }

void hle_aw_auto_report(void (*logf)(const char *line))
{
    char l[600];
    if (!au_ran) return;
    if (au_active)
        snprintf(l, sizeof l, "clock cpu_auto=%d: ACTIVE %d MHz (%s) - sctrlHENSetSpeed(%d) at %d ms, back at "
                 "%d ms, spin %u -> %u us = CPU %u MHz, PLL numerator %u; state file %s: pending until 60 s of play or a "
                 "clean exit (previous state: %s, failures %d of 2, cpu_auto_reset=%d)\n", au_cfg, au_target,
                 au_target != au_cfg ? "one step lower after a failure" : "as asked", au_target == 365 ? 483 : 454,
                 au_t_call, au_t_back, au_spin0, au_spin1, au_spin1 ? (333u * au_spin0 + au_spin1 / 2u) / au_spin1 : 0u,
                 au_num, au_path, au_prev, au_fails, au_reset);
    else
        snprintf(l, sizeof l, "clock cpu_auto=%d: OFF this run, 333 MHz - %s (state file %s, previous state "
                 "%s, failures %d, cpu_auto_reset=%d)\n", au_cfg, au_why[0] ? au_why : "-", au_path[0] ? au_path : "-",
                 au_prev[0] ? au_prev : "-", au_fails, au_reset);
    logf(l);
}

/* watchdog, once per second: "ok" after 60 s of main loop at the overclock; returns a line length (0 = nothing) */
int hle_aw_auto_tick(char *out, unsigned n)
{
    if (!au_active || au_ok_done || !hle_mainloop_iters) return 0;
    unsigned now = sceKernelGetSystemTimeLow();
    if (!au_main_t0) { au_main_t0 = now | 1u; return 0; }
    if (now - au_main_t0 < 60000000u) return 0;
    au_ok_done = 1;
    au_write("ok");
    return snprintf(out, n, "clock cpu_auto: %d MHz stable for 60 s of play - state file: ok\n", au_target);
}

/* the exit sequence (clean = X / HOME, not a crash report / fatal error) */
int hle_aw_auto_exit(int clean, char *out, unsigned n)
{
    if (!au_active || au_ok_done) return 0;
    au_ok_done = 1;
    if (clean) {
        au_write("ok");
        return snprintf(out, n, "clock cpu_auto: clean exit at %d MHz before 60 s of play - state file: ok\n",
                        au_target);
    }
    return snprintf(out, n, "clock cpu_auto: the run ends with a crash / fatal error at %d MHz before 60 s of "
                    "play - state file left 'pending': the next boot skips the overclock and counts a failure\n",
                    au_target);
}

/* logf: hle_psp.c's say() (session.log line committed at once at boot + the screen) */
void hle_aw_clock_boot(void (*logf)(const char *line))
{
    char l[560];
    if (ck_diag) return;
    if (ck_req <= 0) return;
    ck_t0_us = ck_last_us = sceKernelGetSystemTimeLow();
    ck_last_vc = sceDisplayGetVcount();
    ck_emu = is_emulator();
    ck_temp0 = ck_temp_max = ck_temp_last = scePowerGetBatteryTemp();
    bench_us(3);                                                   /* warm the I-cache */
    ck_ref_us = bench_us(9);
    ck_boot_mhz = 333;
    float vb0 = vblank_hz(500);
    ck_kcall_ok = read_regs();
    snprintf(l, sizeof l, "clock: cpu_clock_mhz=%d cpu_clock_method=%s cpu_clock_restore=%d cpu_clock_log_s=%d "
             "cpu_clock_maxtemp=%d; now: scePower "
             "cpu %d / bus %d MHz, CPU loop %u us (= the 333 MHz reference), vblank %.2f Hz, battery %d C %d %%; PLL "
             "registers %s ctl %08x mul %08x cpu %08x bus %08x\n", ck_req, ck_ark ? "ark" : "own", ck_restore,
             ck_log_s, ck_maxtemp,
             scePowerGetCpuClockFrequencyInt(), scePowerGetBusClockFrequencyInt(), ck_ref_us, (double)vb0, ck_temp0,
             scePowerGetBatteryLifePercent(), ck_emu ? "not read (emulator)" : ck_kcall_ok ? "read:" : "NOT readable "
             "(kuKernelCall refused - kubridge missing?)", ck_regs[0], ck_regs[1], ck_regs[2], ck_regs[3]);
    logf(l);
    char bw[200] = "";
    ck_board = !ck_emu && ck_kcall_ok && board_ok(bw, sizeof bw);
    if (ck_req <= 333) {
        ck_state = CK_STOCK;
        snprintf(l, sizeof l, "clock: 333 MHz kept (control: instrument only, no register written); board: "
                 "%s\n", ck_board ? "family B (09g) in the known 333 MHz state" : bw[0] ? bw : "not checked");
        logf(l);
        return;
    }
    ck_state = CK_REFUSED;
    cp_env_read();                                                 /* PS Vita / ARK's own setting */
    if (ck_emu) snprintf(ck_why, sizeof ck_why, "emulator (PPSSPP has no PLL)");
    else if (cp_vita) snprintf(ck_why, sizeof ck_why, "PS Vita (%s): the game never sets the clock there", cp_env);
    else if (!ck_ark) snprintf(ck_why, sizeof ck_why, "cpu_clock_method=own is disabled: own PLL writes switched the "
                               "console off every time; only cpu_clock_method=ark remains");
    else if (!ck_kcall_ok) snprintf(ck_why, sizeof ck_why, "kernel call refused");
    else if (!ck_board) snprintf(ck_why, sizeof ck_why, "%s", bw);
    else if (ck_ark) {                                             /* ARK's ladder ends at 80 whatever we ask */
        if (ck_req <= 333) snprintf(ck_why, sizeof ck_why, "%d MHz is not above 333", ck_req);
        else if (!ark_num(ck_ark_req) || ark_num(ck_ark_req) > CK_NUM_ARK)
            snprintf(ck_why, sizeof ck_why, "cpu_clock_ark_req=%d is not a request ARK-5 ladders (343..483)", ck_ark_req);
        else ck_num_target = ark_num(ck_ark_req);                  /* 483 -> 80, 454 -> 75 */
    }
    if (!ck_num_target) {
        snprintf(l, sizeof l, "clock: REFUSED - %s; the game runs at 333 MHz\n", ck_why);
        logf(l);
        return;
    }
    snprintf(l, sizeof l, "clock: ARK-5 ladder: sctrlHENSetSpeed(%d, %d) -> ARK writes numerator 55 "
                 "(251 MHz), then climbs to %u = %d MHz in its own steps (the ladder with 0 deaths on this 3008); %s; no "
                 "card I/O until it is done - if this is the last line, the ladder switched the console off\n",
                 ck_ark_req, ck_ark_req / 2, ck_num_target, mhz_of(ck_num_target), ck_early
                 ? "EARLY - before the crash-handler module, the volatile partition, audio, ME, GE"
                 : "after the crash-handler module");
    logf(l);
    sceKernelDelayThread(300000);                                  /* the card driver's background work ends */
    unsigned got = 0;
    int ok;
    at_sctrlHENSetSpeed(ck_ark_req, ck_ark_req / 2);               /* ARK's overclockHandler: currFreq < req <= 483 */
    ok = read_regs();
    got = ck_num_cur = ok ? (ck_regs[1] >> 8) & 0xffu : 0u;
    if (ok && (ck_regs[1] >> 16) != 0x0122u) ok = 0, ck_num_cur = 0;
    sceKernelDelayThread(300000);
    int mhz = bench_mhz(9), want = mhz_of(ck_num_target);
    float vb1 = vblank_hz(500);
    int dev = want ? (mhz - want) * 1000 / want : 0;              /* per mille */
    int rd = read_regs();
    unsigned reg_num = (ck_regs[1] >> 8) & 0xffu;
    ck_boot_mhz = mhz;
    if (ok && rd && reg_num == ck_num_target && dev > -80 && dev < 80) {
        ck_state = CK_OC;
        snprintf(l, sizeof l, "clock: OVERCLOCKED - register numerator %u = %d MHz, CPU loop %d MHz (%+d.%d %% "
                 "vs expected), vblank %.2f Hz, scePower still says %d MHz (it cannot see the PLL)\n", reg_num, want, mhz,
                 dev / 10, (dev < 0 ? -dev : dev) % 10, (double)vb1, scePowerGetCpuClockFrequencyInt());
        logf(l);
        return;
    }
    snprintf(ck_why, sizeof ck_why, "%s: ramp %s (numerator now %u, register %s %u), CPU loop %d MHz vs %d expected",
             !ok ? "the register did not take a step" : !rd ? "register not readable after the ramp"
             : reg_num != ck_num_target ? "register mismatch" : "CPU loop outside +-8 %",
             ok ? "done" : "STOPPED", got, rd ? "reads" : "unread", reg_num, mhz, want);
    ck_state = CK_FALLBACK;                                        /* no own walk-back any more */
    ck_boot_mhz = bench_mhz(9);
    snprintf(l, sizeof l, "clock: NOT VERIFIED - %s; left as ARK set it (numerator %u, CPU loop %d MHz; own PLL "
             "writes are disabled, nothing walks it back)\n", ck_why, ck_num_cur, ck_boot_mhz);
    logf(l);
}

/* watchdog thread, once per second. Returns the length of a line for session.log (0 = nothing); *emergency = 1 asks
   the caller to run hle_aw_clock_down with the log semaphore held */
int hle_aw_clock_tick(char *out, unsigned n, int *emergency)
{
    *emergency = 0;
    if (ck_diag || ck_req <= 0) return 0;
    uint32_t now = sceKernelGetSystemTimeLow();
    if (now - ck_last_us < (uint32_t)ck_log_s * 1000000u) return 0;
    unsigned vc = sceDisplayGetVcount();
    float vb = now != ck_last_us ? (float)(vc - ck_last_vc) * 1e6f / (float)(now - ck_last_us) : 0.0f;
    ck_last_us = now;
    ck_last_vc = vc;
    int mhz = bench_mhz(3), temp = scePowerGetBatteryTemp(), pct = scePowerGetBatteryLifePercent();
    int rd = ck_board && read_regs();                             /* the measured board only (read-only call) */
    unsigned num = rd ? (ck_regs[1] >> 8) & 0xffu : 0u;
    ck_checks++;
    if (mhz > 0 && mhz < ck_min_mhz) ck_min_mhz = mhz;
    if (mhz > ck_max_mhz) ck_max_mhz = mhz;
    if (temp > ck_temp_max) ck_temp_max = temp;
    ck_temp_last = temp;
    const char *note = "";
    if (rd && num != ck_num_cur && ck_state != CK_EXTERNAL) {
        ck_state = CK_EXTERNAL;                                    /* e.g. sleep / resume reprogrammed the PLL */
        note = " - the PLL numerator CHANGED outside the game (sleep / resume?): not re-applied";
    }
    if (ck_state == CK_OC && temp >= ck_maxtemp) {
        if (++ck_hot >= 2 && !ck_emerg_done) { *emergency = 1; note = " - battery too hot twice: back to 333 now"; }
    } else ck_hot = 0;
    return snprintf(out, n, "clock t=%u s: register %s%u = %d MHz, CPU loop %d MHz, battery %d C %d %%, "
                    "vblank %.2f Hz, state %s%s\n", (unsigned)((now - ck_t0_us) / 1000000u), rd ? "numerator " : "",
                    num, rd ? mhz_of(num) : 0, mhz, temp, pct, (double)vb, ck_state_name[ck_state], note);
}

/* back to 333 (emergency at run time, or the exit sequence): returns a line for the log */
int hle_aw_clock_down(const char *who, char *out, unsigned n)
{
    if (ck_diag || ck_req <= 0) return 0;
    int rd = ck_kcall_ok && !ck_emu && read_regs();
    unsigned num = rd ? (ck_regs[1] >> 8) & 0xffu : ck_num_cur;
    if (!rd || num == CK_NUM_REST || (ck_regs[1] >> 16) != 0x0122u)
        return snprintf(out, n, "clock %s: nothing to restore (%s, numerator %u)\n", who,
                        rd ? "register at 333 or not the measured board" : "register not read", num);
    /* The walk back was our own PLL write (the path that switched consoles off) - removed. ARK keeps its
       clock until sleep / power off / the next game; cpu_clock_restore no longer does anything. */
    ck_num_cur = num;
    ck_emerg_done = 1;
    return snprintf(out, n, "clock %s: numerator %u = %d MHz left as ARK set it (own PLL writes are disabled; "
                    "cpu_clock_restore=%d has no effect)%s\n", who, num, mhz_of(num), ck_restore,
                    strcmp(who, "at exit") ? " - the game cannot lower it: let the console cool down" : "");
}

void hle_aw_clock_report(void)
{
    if (ck_diag || ck_req <= 0) return;
    LOG("clock: summary - asked %d MHz, state %s%s%s; after the boot ramp the CPU loop read %d MHz; %d "
        "checks during the run: CPU loop min %d / max %d MHz; battery %d C at the start, max %d, last %d\n", ck_req,
        ck_state_name[ck_state], ck_why[0] ? " - " : "", ck_why, ck_boot_mhz, ck_checks,
        ck_checks ? ck_min_mhz : 0, ck_max_mhz, ck_temp0, ck_temp_max, ck_temp_last);
}

/* ================================================================== C. clock policy + clock log
 * The game no longer bakes a clock. Builds <= 53 called scePowerSetClockFrequency(333, 333, 166) at the start of every
 * run. Now, at the same place (main(), before the debug screen and the threads), hle_aw_clock_policy decides:
 *   - an overclock the player asked for (overclock / cpu_clock_at) already ran: ARK's ladder owns the clock -> no call;
 *   - cpu_clock_base=off: never any call;  PS Vita (Adrenaline, or ARK in Vita mode): never any call;
 *   - cpu_clock_base=333: the old behaviour (one scePowerSetClockFrequency(333, 333, 166));
 *   - default cpu_clock_base=auto: the emulator keeps the old call (PPSSPP times the emulated CPU by it, nothing on the
 *     hardware); the CFW has its own CPU-clock setting for games (ARK's menu, SE config cpubus_clock != 0) -> no call,
 *     the CFW decides (it applies its setting at the end of the boot and, for an overclock, turns the scePower clock
 *     setters into no-ops: ARK-5 SystemControl/src/cpuclock.c, Compat/PSP/src/overclock.c); no CFW setting and the
 *     system left the CPU below 333 (a game starts at 222 / bus 111; PPSSPP's Core/HLE/scePower.cpp models the
 *     same) -> ONE scePowerSetClockFrequency(333, 333, 166): Sony's own maximum, guaranteed on every PSP, never
 *     an overclock; already at 333 or more -> no call.
 * Clock log (clock_log=0 turns it off): one sample at the first line of main(), one after the policy, one after the
 * crash-handler module loads (a module start is where ARK applies its setting), then from the watchdog at 1, 2, 3, 5,
 * 10, 20 s and 60 s after the start, and at exit. A sample = scePower's CPU / bus MHz (it cannot see a PLL change made
 * by ARK's ladder), ARK-5's own sctrlHENGetSpeed (the frequency its ladder climbed to), the PLL registers read in
 * kernel mode (ARK on a PSP only; read-only) and a CPU loop timed in user mode (~MHz; calibrated on a PSP-3000:
 * 2 000 000 iterations = 22.064 ms at 333 MHz). */
static int cp_base, cp_log = 1, cp_called, cp_call_rc, cp_cur0, cp_have_cfg;
static unsigned cp_t0;
static char cp_act[300];
typedef struct {
    const char *tag;
    unsigned t_ms;
    int cpu, bus, hen, pll, spin;
    unsigned ctl, mul, cpu_gear, bus_gear, sample_us, vcount;
} CpSample;
static CpSample cp_s[3], cp_last;
static int cp_ns, cp_have_last, cp_wi;
static unsigned cp_diag_next = 1;
static const char *const cp_base_name[] = {"auto", "333", "off"};

int hle_psp_diag_hw_raw(uint32_t raw[20]);       /* existing armed perf block; no zone profiling */
int cw_sctrlHENGetVersion(void);               /* user exports: ARK-5 minor / micro versions */
int cw_sctrlHENGetMinorVersion(void);

static int cp_spin_mhz(void)                         /* best of 3 x 500 000 iterations, ~5.5 ms each at 333 MHz */
{
    unsigned best = 0xFFFFFFFFu;
    for (int i = 0; i < 3; i++) {
        unsigned t0 = sceKernelGetSystemTimeLow();
        bench_sink = bench_loop(500000u);
        unsigned d = sceKernelGetSystemTimeLow() - t0;
        if (d && d < best) best = d;
    }
    return best && best != 0xFFFFFFFFu ? (int)((2500000u + best / 2u) / best) : 0;
}

static void cp_take(CpSample *s, const char *tag, int spin)
{
    s->tag = tag;
    s->t_ms = (sceKernelGetSystemTimeLow() - cp_t0) / 1000u;
    s->cpu = scePowerGetCpuClockFrequencyInt();
    s->bus = scePowerGetBusClockFrequencyInt();
    s->hen = cp_ark == 5 ? hle_mem_hen_speed() : -1;
    s->pll = 0;
    s->ctl = s->mul = 0;
    s->cpu_gear = s->bus_gear = 0;
    s->sample_us = ck_diag ? sceKernelGetSystemTimeLow() : 0;
    s->vcount = ck_diag ? sceDisplayGetVcount() : 0;
    if (!cp_emu && !cp_vita && cp_ark) {                          /* kubridge is ARK's; a PSP only */
        unsigned r[4] = {0, 0, 0, 0};
        if (kcall2((void *)k_pll_read, (unsigned)(uintptr_t)r, 0, NULL)) {
            s->pll = 1; s->ctl = r[0]; s->mul = r[1]; s->cpu_gear = r[2]; s->bus_gear = r[3];
        }
    }
    s->spin = spin && !ck_diag ? cp_spin_mhz() : 0;
}

static int cp_fmt(char *out, unsigned n, const CpSample *s)
{
    if (ck_diag)
        return snprintf(out, n, "clock diag snapshot tag=%s system_us=%u vcount=%u reported_cpu=%d reported_bus=%d "
                        "reported_HEN=%d pll=%s ctl=%08x mul=%08x CPUgear=%08x BUSgear=%08x changed=%d\n",
                        s->tag, s->sample_us, s->vcount, s->cpu, s->bus, s->hen, s->pll ? "raw" : "unavailable",
                        s->ctl, s->mul, s->cpu_gear, s->bus_gear,
                        cp_have_last && (s->ctl != cp_last.ctl || s->mul != cp_last.mul ||
                                        s->cpu_gear != cp_last.cpu_gear || s->bus_gear != cp_last.bus_gear));
    char h[48] = "", p[112] = "", c[32] = "", d[96] = "";
    if (s->hen != -1) snprintf(h, sizeof h, ", ARK-5 sctrlHENGetSpeed %d", s->hen);
    if (s->pll) {
        unsigned num = (s->mul >> 8) & 0xffu;
        int fam_b = (s->mul >> 16) == 0x0122u && (s->mul & 0xffu) == 2u;
        int k = snprintf(p, sizeof p, ", PLL ctl %08x mul %08x", s->ctl, s->mul);
        if (fam_b && k > 0 && k < (int)sizeof p)
            snprintf(p + k, sizeof p - (unsigned)k, " (09g numerator %u = %d MHz)", num, mhz_of(num));
    } else if (cp_emu) snprintf(p, sizeof p, ", PLL not read (emulator)");
    else if (cp_vita) snprintf(p, sizeof p, ", PLL not read (PS Vita)");
    else if (!cp_ark) snprintf(p, sizeof p, ", PLL not read (not ARK)");
    else snprintf(p, sizeof p, ", PLL not read (kuKernelCall refused)");
    if (s->spin) snprintf(c, sizeof c, ", CPU loop ~%d MHz", s->spin);
    if (cp_have_last && (s->cpu != cp_last.cpu || s->bus != cp_last.bus || s->hen != cp_last.hen ||
                         (s->pll && cp_last.pll && s->mul != cp_last.mul)))
        snprintf(d, sizeof d, " - CHANGED since %s (t=%u.%02u s)", cp_last.tag, cp_last.t_ms / 1000u,
                 (cp_last.t_ms % 1000u) / 10u);
    return snprintf(out, n, "clock %s t=%u.%02u s: scePower cpu %d / bus %d MHz%s%s%s%s\n", s->tag, s->t_ms / 1000u,
                    (s->t_ms % 1000u) / 10u, s->cpu, s->bus, h, p, c, d);
}

/* main(), the first line: before cpu_auto / cpu_clock_at */
void hle_aw_clock_entry(unsigned t0_us)
{
    cp_t0 = t0_us;
    const char *diag = hle_cfg_get("diag_clock");
    ck_diag = diag && !strcmp(diag, "1");
    const char *k = hle_cfg_get("clock_log");
    cp_log = ck_diag || !(k && atoi(k) == 0);
    k = hle_cfg_get("cpu_clock_base");
    cp_have_cfg = k != NULL;
    cp_base = !k ? 0 : !strncmp(k, "333", 3) ? 1 : (!strncmp(k, "off", 3) || !strcmp(k, "0")) ? 2 : 0;
    cp_env_read();
    if (cp_log) cp_take(&cp_s[cp_ns++], "main entry", 1);
}

/* main(), where builds <= 53 called scePowerSetClockFrequency(333, 333, 166) */
void hle_aw_clock_policy(void)
{
    int cur = cp_cur0 = scePowerGetCpuClockFrequencyInt(), cfw = cp_cfw_clock(), want = 0;
    if (ck_diag)
        snprintf(cp_act, sizeof cp_act, "diag_clock=1: clock setters disabled");
    else if (hle_aw_auto_active() || pc_done == 1)
        snprintf(cp_act, sizeof cp_act, "an overclock the player asked for already ran (%s): ARK's ladder owns the "
                 "clock", hle_aw_auto_active() ? "overclock" : "cpu_clock_at");
    else if (cp_base == 2) snprintf(cp_act, sizeof cp_act, "cpu_clock_base=off: the game never sets the clock");
    else if (cp_vita) snprintf(cp_act, sizeof cp_act, "PS Vita: the game never sets the clock there");
    else if (cp_base == 1)
        want = 1, snprintf(cp_act, sizeof cp_act, "cpu_clock_base=333: 333 at every start, as builds <= 53 did");
    else if (cp_emu)
        want = 1, snprintf(cp_act, sizeof cp_act, "emulator: 333 as before (PPSSPP times the emulated CPU by it)");
    else if (cfw)
        snprintf(cp_act, sizeof cp_act, "the CFW's own CPU clock setting for games decides (%d%s): the game does not "
                 "touch it", cfw, cfw > 0 ? " MHz" : " = a value this build cannot name");
    else if (cur >= 333)
        snprintf(cp_act, sizeof cp_act, "no CFW clock setting, the CPU already runs at %d MHz: nothing to do", cur);
    else
        want = 1, snprintf(cp_act, sizeof cp_act, "no CFW clock setting and the system left %d MHz: raised to 333 "
                           "(Sony's own maximum, guaranteed on every PSP - not an overclock)", cur);
    if (want) { cp_called = 1; cp_call_rc = scePowerSetClockFrequency(333, 333, 166); }
    if (cp_log) cp_take(&cp_s[cp_ns++], "after the boot policy", 0);
}

/* after session.log is open (game thread) */
void hle_aw_clock_policy_report(void (*logf)(const char *line))
{
    char l[700];
    char oc[32] = "the game's overclock off";
    if (hle_aw_auto_active()) snprintf(oc, sizeof oc, "the game's overclock %d MHz", hle_aw_auto_active());
    if (ck_diag)
        snprintf(l, sizeof l, "clock diag policy diag_clock=1 setters=disabled reported_cpu=%d where=%s; "
                 "absolute_CPU_frequency=unresolved\n", cp_cur0, cp_env);
    else snprintf(l, sizeof l, "clock policy: cpu_clock_base=%s%s, %s -> %s%s; %s (the "
             "system's clock at the policy: %d MHz); where: %s\n", cp_base_name[cp_base], cp_have_cfg ? "" : " (default)",
             oc, cp_called ? "ONE scePowerSetClockFrequency(333, 333, 166)" : "NO clock call",
             cp_called && cp_call_rc < 0 ? " (FAILED)" : "", cp_act, cp_cur0, cp_env);
    logf(l);
    if (cp_called && cp_call_rc < 0) {
        snprintf(l, sizeof l, "clock policy: scePowerSetClockFrequency returned %08x\n", (unsigned)cp_call_rc);
        logf(l);
    }
    for (int i = 0; i < cp_ns; i++) {
        cp_fmt(l, sizeof l, &cp_s[i]);
        logf(l);
        cp_last = cp_s[i];
        cp_have_last = 1;
    }
}

/* one sample + its line now (after the crash-handler module: a module start is where ARK applies its setting) */
void hle_aw_clock_mark(const char *tag, void (*logf)(const char *line))
{
    if (!cp_log) return;
    CpSample s;
    char l[400];
    cp_take(&s, tag, 1);
    cp_fmt(l, sizeof l, &s);
    logf(l);
    cp_last = s;
    cp_have_last = 1;
}

/* watchdog, once per second: a sample at 1, 2, 3, 5, 10, 20 s (with the CPU loop) and 60 s (without) after the start */
int hle_aw_clock_watch(char *out, unsigned n)
{
    if (ck_diag) {
        unsigned t = (sceKernelGetSystemTimeLow() - cp_t0) / 1000000u;
        if (t < cp_diag_next) return 0;
        cp_diag_next = (t / 10u + 1u) * 10u;
        CpSample s;
        cp_take(&s, "periodic", 0);            /* no gameplay spin; keep watching after sixty seconds */
        int r = cp_fmt(out, n, &s);
        cp_last = s;
        cp_have_last = 1;
        return r;
    }
    static const unsigned at_s[] = {1, 2, 3, 5, 10, 20, 60};
    static const char *const tag[] = {"watch 1 s", "watch 2 s", "watch 3 s", "watch 5 s", "watch 10 s", "watch 20 s",
                                      "watch 60 s"};
    const int nat = (int)(sizeof at_s / sizeof at_s[0]);
    if (!cp_log || cp_wi >= nat) return 0;
    unsigned t = (sceKernelGetSystemTimeLow() - cp_t0) / 1000000u;
    if (t < at_s[cp_wi]) return 0;
    while (cp_wi + 1 < nat && t >= at_s[cp_wi + 1]) cp_wi++;      /* the watchdog started late: skip missed ones */
    CpSample s;
    cp_take(&s, tag[cp_wi], at_s[cp_wi] <= 20u);
    cp_wi++;
    int r = cp_fmt(out, n, &s);
    cp_last = s;
    cp_have_last = 1;
    return r;
}

/* the exit sequence: one light sample (no CPU loop) */
int hle_aw_clock_exit_line(char *out, unsigned n)
{
    if (!cp_log) return 0;
    CpSample s;
    cp_take(&s, "at exit", 0);
    int r = cp_fmt(out, n, &s);
    cp_last = s;
    cp_have_last = 1;
    return r;
}

/* All long probes run once before steady-state measurement. No logging/card
   I/O occurs between their counter snapshots. Values remain raw, including
   empty windows and failed counter reads; no benchmark calibration is used. */
static void cp_diag_window(char *out, unsigned size, const char *kind, unsigned iters, int mode)
{
    uint32_t a[20] = {0}, b[20] = {0};
    unsigned first_lo = sceKernelGetSystemTimeLow();
    int ok0 = hle_psp_diag_hw_raw(a);
    unsigned t0 = sceKernelGetSystemTimeLow();
    unsigned total = 0;
    if (mode == 2) sceKernelDelayThread(150000u);
    else if (mode == 1) {
        do {
            bench_sink = clock_diag_run(500000u, bench_loop);
            total += 500000u;
        } while ((unsigned)(sceKernelGetSystemTimeLow() - t0) < 150000u);
    } else {
        bench_sink = clock_diag_run(iters, bench_loop);
        total = iters;
    }
    unsigned t1 = sceKernelGetSystemTimeLow();
    int ok1 = hle_psp_diag_hw_raw(b);
    unsigned last_hi = sceKernelGetSystemTimeLow();
    ClockDiagDelta d;
    clock_diag_delta(&d, t0, t1, a, b, ok0 && ok1);
    int k = clock_diag_format(out, size, kind, total, &d);
    if (k > 0 && (unsigned)k < size) {
        /* Bounds retain the reader cost: the hardware snapshots fall inside
           [first_lo,t0] and [t1,last_hi], not exactly at the timer boundaries. */
        snprintf(out + k - 1, size - (unsigned)k + 1,
                 " first_lo=%u first_hi=%u last_lo=%u last_hi=%u sink=%u\n",
                 first_lo, t0, t1, last_hi, bench_sink);
    }
}

void hle_aw_clock_diag_probe(void (*logf)(const char *line))
{
    static int done;
    if (!ck_diag || done) return;
    done = 1;
    logf("clock diag phase=begin excluded=1 raw_units=us/cycles RTC_API_independent=0 external_wall_required=1\n");
    if (cp_emu || cp_vita) {
        logf("clock diag probes=unavailable reason=emulator_or_Vita excluded=1\n");
        logf("clock diag phase=end excluded=1 absolute_CPU_frequency=unresolved\n");
        return;
    }
    char line[512];
    if (cp_ark == 5) {
        int minor = cw_sctrlHENGetVersion(), micro = cw_sctrlHENGetMinorVersion();
        if (minor >= 0 && minor < 100 && micro >= 0 && micro < 100)
            snprintf(line, sizeof line, "clock diag ARK_version=5.%d.%d source=HEN_version_API "
                     "provider_binary_hash=unavailable excluded=1\n", minor, micro);
        else snprintf(line, sizeof line, "clock diag ARK_version=unavailable HEN_version_raw=%08x "
                      "HEN_minor_raw=%08x excluded=1\n", (unsigned)minor, (unsigned)micro);
    } else snprintf(line, sizeof line, "clock diag ARK_version=unavailable reason=not_ARK5 excluded=1\n");
    logf(line);
    uint32_t readiness[20] = {0};
    logf(hle_psp_diag_hw_raw(readiness)
         ? "clock diag counter_reader=ready source=existing_perf_block required_prof_hw=1 excluded=1\n"
         : "clock diag counter_reader=unavailable reason=prof_hw_off_or_block_not_ready_or_read_failed "
           "see_hardware_counters_status=1 excluded=1\n");
    CpSample before, after;
    cp_take(&before, "probe-before", 0);
    cp_fmt(line, sizeof line, &before);
    logf(line);
    /* Buffer every result until all probes finish: no card writes in timed windows. */
    char rows[15][512];
    unsigned row = 0;
    static const unsigned iters[] = {0u, 500000u, 2000000u, 8000000u};
    for (unsigned i = 0; i < sizeof iters / sizeof iters[0]; i++)
        for (int repeat = 0; repeat < 3; repeat++)
            cp_diag_window(rows[row++], sizeof rows[0], "spin", iters[i], 0);
    cp_diag_window(rows[row++], sizeof rows[0], "empty", 0, 0);
    cp_diag_window(rows[row++], sizeof rows[0], "busy", 0, 1);
    cp_diag_window(rows[row++], sizeof rows[0], "idle", 0, 2);
    cp_take(&after, "probe-after", 0);
    for (unsigned i = 0; i < row; i++) logf(rows[i]);
    cp_last = before;
    cp_have_last = 1;
    cp_fmt(line, sizeof line, &after);
    logf(line);
    cp_last = after;
    logf("clock diag phase=end excluded=1 absolute_CPU_frequency=unresolved\n");
}
