/* vu0_gen_glue.c - the VU0 micro program #0, translated on the player's machine by ps2rc.vu.micro_gen (--sym vu0p,
 * output {work}/gen/vu0_prog0_gen.c on the include path), under the names the HLE calls (vu0_micro.h). */
#include "vu0_micro.h"
#include "vu0_prog0_gen.c"

int rt_vu0_callms_hle(R5900Ctx *c, uint32_t addr) { return vu0p(c, addr); }
int vu0_micro_is_prog0(const void *code, uint32_t nbytes) { return vu0p_is_code(code, nbytes); }

/* ------------------------------------------------------------------ x_col109 / x_col109c
   the calls of guest_opt.toml's [[vu0_thin]] function: the thin variant of the micro program (generated; only what the
   caller reads is written back), the last call of the function completed by hle_vu0_thin_end. x_col109c=N checks every
   N-th call against the full program. Off unless the normal VU0 path is active and has verified the microcode. */
#include "hle.h"
#include "hle_fast.h"
static int vt_gen = -1, vt_opt, vt_chk;
static int vt_open;                          /* the last call was a thin one: the end has to complete it */
static uint32_t vt_addr;
static uint64_t vt_calls, vt_ends, vt_checks, vt_bad;

int hle_vu0_thin_on(void)
{
    if (vt_gen != hle_x_gen) {
        vt_gen = hle_x_gen;
        vt_chk = hle_x_opt("col109c", 0);
        vt_opt = hle_x_opt("col109", 1) != 0 && hle_x_opt("vu0", 0) == 0;
    }
    return vt_opt && hle_stat_vcallms_hle != 0 && rt_vu0_callms_hook == hle_pack_vcallms;
}

void hle_vu0_thin(R5900Ctx *c, uint32_t addr)
{
    hle_stat_vcallms_hle++;
    vt_addr = addr;
    if (vt_chk > 0 && ++vt_calls % (uint64_t)vt_chk == 0) {
        int bad = vu0p_thin_check(c, addr);
        vt_checks++;
        if (bad && vt_bad++ < 8) LOG("col109 check mismatch: call %llu, %d values\n", (unsigned long long)vt_calls, bad);
        vt_open = 0;                         /* the check leaves the full program's registers */
        return;
    }
    vt_open = 1;
    vu0p_thin(c, addr);
}

void hle_vu0_thin_end(R5900Ctx *c)
{
    if (!vt_open) return;                    /* the loop made no call */
    vt_open = 0;
    vt_ends++;
    vu0p_thin_end(c, vt_addr);
}

void hle_vu0_thin_report(void)
{
    LOG("col109: x_col109=%d x_col109c=%d: %llu functions on the thin VU0 program; check %llu calls (%llu mismatches)\n",
        vt_opt, vt_chk, (unsigned long long)vt_ends, (unsigned long long)vt_checks, (unsigned long long)vt_bad);
}
