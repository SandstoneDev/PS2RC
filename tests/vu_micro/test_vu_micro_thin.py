"""Thin variants of the VU0 microcode translator: a caller that loads some VF registers again before every call and reads
one VI gets the same VI from every thin call, and SYM_thin_end leaves the registers the full program leaves."""
import os
import subprocess

import pytest

from ps2rc import config
from ps2rc.vu import micro_gen as G
from test_vu_micro_gen import ROOT, wsl_path
from vu_testlib import random_program, rnd, to_bytes

DRIVER = r"""
#include <fenv.h>
#include <stdio.h>
#include <string.h>
#include <xmmintrin.h>
#include "r5900_rt.h"
int tprog(R5900Ctx *c, uint32_t a); int tprog_thin(R5900Ctx *c, uint32_t a);
int tprog_thin_end(R5900Ctx *c, uint32_t a); int tprog_thin_check(R5900Ctx *c, uint32_t a);
static const int fresh[] = {FRESH}, keep[] = {KEEP};
static uint32_t s = SEED;
static uint32_t rnd32(void) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
static uint32_t rf(void) { uint32_t r = rnd32(); return (r & 0x807FFFFFu) | ((112u + (rnd32() >> 8) % 32u) << 23); }
int main(void)
{
    fesetround(FE_TOWARDZERO);
    _mm_setcsr((_mm_getcsr() & ~0x0040u) | 0x8000u);
    static R5900Ctx a, b, k;
    long bad = 0, chk = 0, n = 0;
    for (int run = 0; run < RUNS; run++) {
        memset(&a.vu0, 0, sizeof a.vu0);
        for (int r = 1; r < 32; r++) for (int i = 0; i < 4; i++) a.vu0.vf[r].w[i] = rf();
        a.vu0.vf[0].w[3] = 0x3f800000u;
        for (int i = 0; i < 4; i++) a.vu0.acc.w[i] = rf();
        for (int r = 1; r < 16; r++) a.vu0.vi[r] = rnd32() & 0xFFFF;
        a.vu0.vi[21] = rf(); a.vu0.vi[22] = rf(); a.vu0.vi[18] = rnd32() & 0xFFFFFF;
        b.vu0 = a.vu0; k.vu0 = a.vu0;
        for (int call = 0, m = 1 + run % 6; call < m; call++) {
            for (unsigned f = 0; f < sizeof fresh / sizeof *fresh; f++) for (int i = 0; i < 4; i++)
                a.vu0.vf[fresh[f]].w[i] = b.vu0.vf[fresh[f]].w[i] = k.vu0.vf[fresh[f]].w[i] = rf();
            if (tprog(&a, ENTRY) || tprog_thin(&b, ENTRY)) return 2;
            chk += tprog_thin_check(&k, ENTRY) != 0;
            for (unsigned v = 0; v < sizeof keep / sizeof *keep; v++) bad += a.vu0.vi[keep[v]] != b.vu0.vi[keep[v]];
            n++;
        }
        if (tprog_thin_end(&b, ENTRY)) return 2;
        for (int r = 0; r < 32; r++) for (int i = 0; i < 4; i++) if (a.vu0.vf[r].w[i] != b.vu0.vf[r].w[i]) { if (bad++ < 9) printf("vf%d.%d run %d; ", r, i, run); }
        for (int i = 0; i < 4; i++) bad += a.vu0.acc.w[i] != b.vu0.acc.w[i];
        for (int r = 0; r < 32; r++) if (a.vu0.vi[r] != b.vu0.vi[r]) { if (bad++ < 9) printf("vi%d run %d; ", r, run); }
    }
    printf("calls %ld bad %ld check %ld\n", n, bad, chk);
    return bad || chk;
}
"""


def run_thin(d, code, entry, fresh, keep, runs=20000, seed=12345):
    src, _ = G.translate(code, [entry], "tprog", "memory", [(entry, fresh, keep)])
    (d / "tprog.c").write_text(src, newline="\n")
    (d / "driver.c").write_text(DRIVER, newline="\n")
    ls = lambda v: ",".join(str(x) for x in v)                      # noqa: E731
    (d / "run.sh").write_text(
        "set -e\ncd %s\ngcc -O2 -std=gnu11 -frounding-math -ffp-contract=off -fno-math-errno -I%s -I. -DENTRY=%d "
        "-DSEED=%du -DRUNS=%d '-DFRESH=%s' '-DKEEP=%s' -o t driver.c tprog.c -lm\n./t\n"
        % (wsl_path(str(d)), wsl_path(os.path.join(ROOT, "runtime")), 8 * entry, seed, runs, ls(fresh), ls(keep)),
        newline="\n")
    p = subprocess.run(config.bash_argv(str(d / "run.sh")), env=dict(os.environ, MSYS_NO_PATHCONV="1"),
                       capture_output=True)
    return p.returncode, (p.stdout + p.stderr).decode(errors="replace")[-2000:]


@pytest.mark.wsl
@pytest.mark.parametrize("seed", [11, 12, 13, 14])
def test_thin_calls_and_end_match_the_full_program(tmp_path, seed):
    r = rnd(seed)
    for _ in range(400):                            # a program the translator accepts and that has inputs to refresh
        code = to_bytes(random_program(r, n=60))
        ex = G.Expander(G.decode_program(code))
        try:
            root = ex.expand(0)
            order = G.dataflow(ex.nodes, root)[0]
            regs = sorted({k[1] for k in G.live_in(ex.nodes, order, root) if k[0] == "vf"})
            fresh = regs[::2]
            keep = sorted({k[1] for n in ex.nodes for k in G._defs(n.m) if k[0] == "vi"})[:2]
            if not fresh or not keep:
                continue
            G.translate(code, [0], "tprog", "memory", [(0, fresh, keep)])
            break
        except G.Unsupported:
            continue
    else:
        pytest.fail("no program found")
    rc, out = run_thin(tmp_path, code, 0, fresh, keep)
    assert rc == 0, out


def test_a_register_the_program_does_not_read_is_refused():
    r = rnd(3)
    while True:
        code = to_bytes(random_program(r, n=20))
        try:
            G.translate(code, [0], "tprog")
            break
        except G.Unsupported:
            pass
    with pytest.raises(G.Unsupported):
        G.translate(code, [0], "tprog", "memory", [(0, list(range(1, 32)), [1])])
