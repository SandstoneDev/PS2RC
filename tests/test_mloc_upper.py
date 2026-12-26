"""Opt-in upper-half MMI shuffles, independently of experimental bitwise mlocx."""
from pathlib import Path
import shlex
import struct
import subprocess

import pytest

from ps2rc import backend_c
from ps2rc import config
from ps2rc.analysis.functions import discover_functions
from ps2rc.analysis.width import argument_livein, narrowing_plan
from test_mloc_levers import generate
from r5900_enc import A0, A1, A2, AT, NOP, RA, T0, T1, T2, ZERO, addiu, i_type, image, jr, lq, sq
from test_mloc_levers import pcpyud, pextuw, qmtc2


VARIANT = "v5s4y3rxmu"
ROOT = Path(__file__).resolve().parents[1]


def test_upper_shuffle_selector_preserves_default_and_bitwise_paths():
    assert VARIANT in backend_c.V5_STEPS
    assert backend_c.V5_STEPS[VARIANT] == backend_c.V5_STEPS["v5s4y3rxm"] | {"mlocu"}
    _, (candidate, _) = generate(VARIANT)
    _, (control, _) = generate("v5s4y3rxm")
    assert "mmi_pextuw(" in control
    assert "mmi_pextuw(" not in candidate
    # PCPYUD is held back: the combined experiment changed game RAM padding/loops.
    assert "mmi_pcpyud(" in candidate
    for op in ("pand", "por", "pxor", "pnor"):
        assert "mmi_" + op + "(" in candidate
    assert "mlocx" not in backend_c.V5_STEPS[VARIANT]


def _programs():
    programs, kinds = {}, []
    aliases = [(T2, T0, T1), (T0, T0, T1), (T1, T0, T1), (T0, T0, T0),
               (ZERO, T0, T1), (T2, ZERO, T1), (T2, T0, ZERO), (T2, ZERO, ZERO)]
    for op in (pcpyud, pextuw):
        for d, s, t in aliases:
            for kind in range(3):
                address = 0x1000 + len(programs) * 0x100
                code = [lq(T0, 0, A0), lq(T1, 16, A0)]
                if kind == 1:
                    # Branch-likely: only taken path executes the delay-slot shuffle.
                    code += [i_type(0x14, A2, ZERO, 2), op(d, s, t), op(d, t, s)]
                    code += [sq(d, 0, A1), sq(T0, 16, A1)]
                elif kind == 2:
                    # Three iterations, every delay-slot SQ must remain observable and ordered.
                    code += [op(d, s, t), addiu(A2, A2, -1), i_type(0x05, A2, ZERO, -3), sq(d, 0, A1)]
                    code += [sq(d, 16, A1)]
                else:
                    code += [op(d, s, t), sq(d, 0, A1), sq(T0, 16, A1)]
                code += [qmtc2(d, 1), (0x10 << 26) | (AT << 16) | (12 << 11), jr(RA), NOP]
                programs[address] = code
                kinds.append(kind)
    return programs, kinds


def _sources(folder):
    programs, kinds = _programs()
    img = image(programs, size=0x4000)
    seeds = sorted(programs)
    funcs = discover_functions(img, [(0x1000, 0x4000)], extra_seeds=seeds)
    header = ['typedef void (*upper_fn)(R5900Ctx *);', f'#define CASE_COUNT {len(seeds)}']
    for prefix, variant in [("ref_", "v0"), ("base_", "v5s4y3rxm"), ("upper_", VARIANT)]:
        options = {} if variant == "v0" else dict(
            cache=True, fpu_fast=True, abi=True,
            narrow=narrowing_plan(img, funcs.functions, abi=True, roots=set(seeds)),
            livein=argument_livein(img, funcs.functions), v5=backend_c.V5_STEPS[variant])
        source, _ = backend_c.emit_program(img, funcs, roots=seeds, prefix=prefix, **options)
        (folder / (prefix + "rc.c")).write_text(source, encoding="ascii")
        for address in seeds:
            header.append(f'void {prefix}fn_{address:08x}(R5900Ctx *);')
        header.append('static upper_fn ' + prefix + 'functions[] = {' +
                      ','.join(f'{prefix}fn_{a:08x}' for a in seeds) + '};')
    header.append('static const unsigned case_kind[] = {' + ','.join(map(str, kinds)) + '};')
    (folder / "upper_cases.h").write_text('\n'.join(header), encoding="ascii")
    data = img.read(0x1000, 0x4000)
    (folder / "unit_image.h").write_text('#define IMAGE_BASE 0x1000\nstatic const unsigned char unit_image[] = {' +
                                         ','.join(map(str, data)) + '};\n', encoding="ascii")


def _compile(folder, name="upper", mutant=False):
    sources = [str(ROOT / 'tests/mloc_upper_main.c'), str(ROOT / 'runtime/r5900_rt.c'),
               str(folder / 'ref_rc.c'), str(folder / 'base_rc.c'), str(folder / 'upper_rc.c')]
    if mutant:
        source = (folder / 'upper_rc.c').read_text(encoding='ascii')
        assert 'uint64_t nl_ = (uint32_t)tu_' in source
        source = source.replace('uint64_t nl_ = (uint32_t)tu_',
                                'uint64_t nl_ = 1ull ^ (uint32_t)tu_', 1)
        (folder / 'mutant_rc.c').write_text(source, encoding='ascii')
        sources[-1] = str(folder / 'mutant_rc.c')
    quote = lambda p: shlex.quote(config.posix_path(p))
    cmd = 'gcc -O2 -std=gnu11 -w -fno-fast-math -frounding-math -ffp-contract=off -DRMB_CHECK ' + \
          '-I' + quote(ROOT / 'runtime') + ' -I' + quote(folder) + \
          ' -include ' + quote(ROOT / 'tests/mloc_upper_trace.h') + ' ' + \
          ' '.join(quote(p) for p in sources) + ' -lm -o ' + quote(folder / name)
    script = folder / (name + '.sh')
    script.write_text('#!/bin/sh\nset -eu\n' + cmd + '\n' + quote(folder / name) + '\n', encoding='ascii')
    return subprocess.run(config.bash_argv(script), capture_output=True, text=True)


@pytest.fixture(scope='module')
def compiled_upper(tmp_path_factory):
    if not config.have_bash():
        pytest.skip('needs bash and gcc')
    folder = tmp_path_factory.mktemp('upper_mmi')
    _sources(folder)
    return folder


@pytest.mark.wsl
def test_compiled_full_exposure_ram_and_ordered_writes(compiled_upper):
    run = _compile(compiled_upper)
    assert run.returncode == 0, run.stdout + run.stderr[-4000:]
    assert 'UPPER_OK cases=48 seeds=64 compared=3072 negatives=4' in run.stdout


@pytest.mark.wsl
def test_comparator_rejects_wrong_generated_upper_half(compiled_upper):
    run = _compile(compiled_upper, 'mutant', mutant=True)
    assert run.returncode == 21, run.stdout + run.stderr[-4000:]
    assert 'UPPER mismatch=1 seed=0 case=24' in run.stdout
