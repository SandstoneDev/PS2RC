"""prepare_gen --guest-opt: speed edits of single translated functions (synthetic units; no game code)."""
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREP = os.path.join(REPO, "ps2rc", "pipeline", "prepare_gen.py")

UNIT = """#include "r5900_rt.h"
void fn_08800000(R5900Ctx *c)
{
    int32_t r4 = (int32_t)c->r[4].d[0];
    rt_sw(c, 1u, (uint32_t)r4);
}
void fn_08801000(R5900Ctx *c)
{
    int t_; int32_t r5 = 1;
    t_ = (rt_lb(c, c->r[28].w[0] + 40) != 0); if (t_) goto L_08801040;
    r5 = 2; rt_sw(c, 2u, 7u);
L_08801020:;
    r5 = 3;
L_08801040:;
    fn_08900000(c);
    c->r[2].d[0] = (uint64_t)r5;
    return;
}
void fn_08802000(R5900Ctx *c)
{
    int i;
    for (i = 0; i < 2; i++) {
    c->vu0.vf[5].w[0] = 1u;
    c->vu0.vf[5].w[1] = 1u;
    c->vu0.vf[5].w[2] = 1u;
    c->vu0.vf[5].w[3] = 1u;
    rt_vu0_callms(c, 0x08802010u, 0x40u);
    if (vu0_cfc2(c, 1)) break;
    }
    return;
}
void fn_08803000(R5900Ctx *c)
{
    int32_t r1 = 0, r2 = 0;
    rmbx_sw(c, m_, (uint32_t)((uint64_t)(int64_t)r1), -100, (uint32_t)r2);
    r2 = (int32_t)rmbx_lw(c, m_, (uint32_t)((uint64_t)(int64_t)r1), -96);
    rmbx_sw(c, m_, (uint32_t)((uint64_t)(int64_t)r1), -92, 5u);
    return;
}
"""
OTHER = """#include "r5900_rt.h"
void fn_08900000(R5900Ctx *c)
{
    rt_sw(c, 3u, 9u);
}
"""
RULES = {
    "early": '[[early_out]]\nfn = 0x08800000\nkey = "k1"\nzero_words = [["gp", 16]]\n',
    "clone": '[[path_clone]]\nfn = 0x08801000\nkey = "k2"\nskip_to = 0x08801040\nguard = ["gp", 40]\n'
             'inline = [0x08900000]\n',
    "thin": '[[vu0_thin]]\nfn = 0x08802000\nentry = 0x40\ncalls = 1\nfresh = [5]\nkeep_vi = [1]\n',
    "edit": '[[edit]]\nfn = 0x08803000\ndecl = "    int d_;\\n"\n[[edit.seq]]\nfirst = -100\nlast = -92\nops = 3\n'
            'base = "r1"\n[[edit.subs]]\nfind = "r2 = 0;"\nwith = "r2 = 1;"\n',
}


def run(tmp, rules):
    gen, out = os.path.join(tmp, "gen"), os.path.join(tmp, "out")
    os.makedirs(gen, exist_ok=True)
    for n, t in (("main_000.c", UNIT), ("main_001.c", OTHER)):
        with open(os.path.join(gen, n), "w", newline="\n") as f:
            f.write(t)
    for n, t in (("hooks.def", "/* none */\n"), ("g.toml", rules)):
        with open(os.path.join(tmp, n), "w") as f:
            f.write(t)
    r = subprocess.run([sys.executable, PREP, gen, os.path.join(tmp, "hooks.def"), out, "--guest-opt",
                        os.path.join(tmp, "g.toml")], capture_output=True, text=True)
    return r, open(os.path.join(out, "main_000.c")).read() if r.returncode == 0 else ""


def fn(text, name):
    i = text.index("%s(R5900Ctx *c)\n{" % name)
    return text[i:text.index("\n}\n", i)]


def test_all_edits_in_one_run(tmp_path):
    r, t = run(str(tmp_path), "".join(RULES.values()))
    assert r.returncode == 0, r.stderr
    assert "4 function edits" in r.stdout
    e = fn(t, "fn_08800000")
    assert 'hle_x_opt("k1", 1)' in e and "rt_sw(c, c->r[28].w[0] + (uint32_t)(16), 0); return;" in e
    assert e.index("k1") < e.index("int32_t r4")
    full, path, wrap = fn(t, "fn_08801000__full"), fn(t, "fn_08801000__path"), fn(t, "void fn_08801000")
    assert "r5 = 3" in full and "fn_08900000(c);" in full
    assert "r5 = 3" not in path and "r5 = 2" not in path and "fn_08900000__in_08801000(c);" in path
    assert "static inline __attribute__((always_inline)) void fn_08900000__in_08801000(R5900Ctx *c)" in t
    assert 'hle_x_opt("k2", 1)' in wrap and "fn_08801000__path(c); return;" in wrap
    v = fn(t, "fn_08802000")
    assert "if (thin_) hle_vu0_thin(c, 0x40u); else rt_vu0_callms(c, 0x08802010u, 0x40u);" in v
    assert v.index("hle_vu0_thin_end(c);\n    return;") > 0
    d = fn(t, "fn_08803000")
    assert ", -100, (uint32_t)r2, 1, 0);" in d and ", -92, 5u, 0, 1);" in d and "SQR(" in d and "r2 = 1;" in d


@pytest.mark.parametrize("name,a,b", [
    ("early", "0x08800000", "0x08800008"),              # no such function
    ("clone", "skip_to = 0x08801040", "skip_to = 0x08801020"),
    ("thin", "calls = 1", "calls = 2"),
    ("thin", "fresh = [5]", "fresh = [5, 6]"),          # not loaded before the call
    ("thin", "keep_vi = [1]", "keep_vi = [2]"),         # the function reads another register
    ("edit", "ops = 3", "ops = 2"),
    ("edit", 'find = "r2 = 0;"', 'find = "r9 = 0;"'),
])
def test_anything_unexpected_stops_the_build(tmp_path, name, a, b):
    assert a in RULES[name]
    r, _ = run(str(tmp_path), RULES[name].replace(a, b))
    assert r.returncode != 0 and "fn_" in r.stderr or "not found" in r.stderr


def test_unknown_table_is_refused(tmp_path):
    r, _ = run(str(tmp_path), "[[speed]]\nfn = 1\n")
    assert r.returncode != 0
