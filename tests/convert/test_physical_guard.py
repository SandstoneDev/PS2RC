"""Behavioral guards: strict evidence, one refusal screen and build-cache isolation."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import pytest
from ps2rc import config
from ps2rc.convert import build as bmod
from ps2rc.convert.pipeline import Options, runtime_fingerprint
from ps2rc.convert.steps import fingerprint

needs_host = pytest.mark.skipif(not config.have_bash(), reason="needs bash + gcc (Linux, or WSL on Windows)")

ROOT = Path(__file__).resolve().parents[2]


@needs_host
def test_strict_probe(tmp_path):
    assert (ROOT / "hle/psp/hle_environment.c").exists(), "shared strict probe not implemented"
    if sys.platform != "win32" and not shutil.which("gcc"):
        pytest.skip("host gcc required")
    harness = tmp_path / "guard.c"
    harness.write_text(r'''#include <assert.h>
#include "hle_environment.h"
static int mode;
static int answer(const char *dev, unsigned *out) {
    if (mode == 0) return -1;
    if (mode == 1) { *out = 1; return -1; }
    if (mode == 2) return 0;
    if (mode == 3) { *out = 0; return 0; }
    if (mode == 4) { *out = 2; return 0; }
    if (mode == 5 && dev[0] == 'k') return -1;
    *out = 1; return 0;
}
int main(void) {
    for (mode=0; mode<5; ++mode) assert(hle_env_probe(answer) == 0);
    mode=5; assert(hle_env_probe(answer) == 1);
    mode=6; assert(hle_env_probe(answer) == 1);
    return 0;
}
''')
    exe = tmp_path / "guard"
    def native_path(p):
        s = str(p).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:] if sys.platform == "win32" else s
    cmd = ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", native_path(ROOT/"hle/psp"), native_path(harness), native_path(ROOT/"hle/psp/hle_environment.c"), "-o", native_path(exe)]
    prefix = ["wsl", "-d", "Debian", "--"] if sys.platform == "win32" else []
    subprocess.run(prefix + cmd, check=True)
    subprocess.run(prefix + [native_path(exe)], check=True)



def test_audience_changes_build_and_object_keys():
    official = bmod.BuildOptions(audience="physical-psp")
    private = bmod.BuildOptions(audience="private-qa")
    assert official.audience == "physical-psp"
    assert fingerprint(official.to_dict()) != fingerprint(private.to_dict())
    class Tc:
        version = "test"
        def pspdev(self): return "/toolchain"
    args = ["psp-gcc", "-c", "guard.c"]
    assert bmod.object_key(args + official.audience_defines(), "dep", b"same", Tc()) != bmod.object_key(args + private.audience_defines(), "dep", b"same", Tc())
    with pytest.raises(ValueError): bmod.BuildOptions(audience="unknown")
    assert Options("disc", "out").audience is None
    assert Options("disc", "out", audience="private-qa").audience == "private-qa"


def test_runtime_fingerprint_distinguishes_audience(tmp_path):
    class Pack:
        dir = str(tmp_path / "pack")
    Path(Pack.dir).mkdir()
    assert runtime_fingerprint(str(tmp_path), Pack(), "public", "private-qa") != runtime_fingerprint(str(tmp_path), Pack(), "public", "physical-psp")


def test_audience_change_invalidates_only_runtime_objects(tmp_path):
    from ps2rc.convert.audience import invalidate_audience
    for sub in ("hle", "cpp", "gen"):
        (tmp_path/"obj"/sub).mkdir(parents=True)
        (tmp_path/"obj"/sub/"a.o").write_bytes(b"qa")
    invalidate_audience(tmp_path, "private-qa")
    for sub in ("hle", "cpp"):
        (tmp_path/"obj"/sub).mkdir(parents=True)
        (tmp_path/"obj"/sub/"a.o").write_bytes(b"qa")
    invalidate_audience(tmp_path, "private-qa")
    assert (tmp_path/"obj/hle/a.o").exists()
    invalidate_audience(tmp_path, "physical-psp")
    assert not (tmp_path/"obj/hle").exists()
    assert not (tmp_path/"obj/cpp").exists()
    assert (tmp_path/"obj/gen/a.o").read_bytes() == b"qa"


def test_compile_rejects_mismatched_preparation(tmp_path):
    from ps2rc.convert.steps import ConvertError, Progress
    class Pack:
        def get(self, key, default=None): return default
        def path(self, key): return None
    class Tc: pass
    (tmp_path/"prepare.json").write_text(json.dumps({"hle_defs": ["-DHLE_AUDIENCE_PRIVATE_QA"], "audience": "private-qa"}))
    b = bmod.Builder(str(ROOT), Pack(), str(tmp_path), Tc(), bmod.BuildOptions(), Progress(), {}, "unused")
    with pytest.raises(ConvertError, match="audience"):
        b.compile_jobs()


def test_refusal_screen_is_one_line(tmp_path):
    """the shipped header is what the packer makes, and it holds one text only"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("guard_pack", ROOT/"tools/dev/physical_guard_assets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    made = mod.package(tmp_path/"a.h")
    assert made["text"] == "FOR REAL PSP CONSOLES ONLY." and made["width"] <= 480
    text = (tmp_path/"a.h").read_text()
    assert text.count("static const unsigned char") == 1
    assert text == (ROOT/"assets/physical_guard_assets.h").read_text()


def test_asset_content_change_invalidates_official_objects(tmp_path):
    from ps2rc.convert.audience import invalidate_audience
    assets = tmp_path / "art.h"
    assets.write_bytes(b"first")
    invalidate_audience(tmp_path, "physical-psp", assets)
    (tmp_path/"obj/hle").mkdir(parents=True)
    (tmp_path/"obj/hle/a.o").write_bytes(b"first")
    assets.write_bytes(b"second")
    invalidate_audience(tmp_path, "physical-psp", assets)
    assert not (tmp_path/"obj/hle/a.o").exists()


def test_official_packaging_rejects_qa_or_legacy_runtime():
    from ps2rc.convert.audience import verify_runtime_audience
    from ps2rc.convert.steps import ConvertError
    with pytest.raises(ConvertError, match="physical"):
        verify_runtime_audience(b"legacy or QA ELF", "physical-psp")
    verify_runtime_audience(b"ELF\0PS2RC_PHYSICAL_PSP_GUARD_V1\0", "physical-psp")
    verify_runtime_audience(b"QA ELF", "private-qa")


@needs_host
def test_explicit_blocked_nicknames_are_exact_bounded_and_successful(tmp_path):
    assert (ROOT/"hle/psp/hle_environment.h").read_text().find("hle_env_nickname_blocked") >= 0, "nickname rule missing"
    harness = tmp_path / "nickname.c"
    harness.write_text(r'''#include <assert.h>
#include <string.h>
#include "hle_environment.h"
int main(void) {
    const char *yes[] = {"IGAMES", "igames", "IgAmEs", "PPSSPP", "ppsspp", "PpSsPp"};
    const char *no[] = {"", "PSP", "xIGAMES", "IGAMESx", " IGAMES", "IGAMES ", "PPSSPP123", "IGAME", "IGAMES PSP"};
    for (unsigned i=0; i<sizeof yes/sizeof *yes; ++i) assert(hle_env_nickname_blocked(0, yes[i], strlen(yes[i])+1));
    for (unsigned i=0; i<sizeof no/sizeof *no; ++i) assert(!hle_env_nickname_blocked(0, no[i], strlen(no[i])+1));
    assert(!hle_env_nickname_blocked(-1, "IGAMES", 7));
    assert(!hle_env_nickname_blocked(-1, "PPSSPP", 7));
    assert(!hle_env_nickname_blocked(0, "IGAMES", 6));
    assert(!hle_env_nickname_blocked(0, "PPSSPP", 0));
    assert(!hle_env_nickname_blocked(0, 0, 128));
    char unterminated[128]; memset(unterminated, 'x', sizeof unterminated);
    memcpy(unterminated, "IGAMES", 6);
    assert(!hle_env_nickname_blocked(0, unterminated, sizeof unterminated));
    return 0;
}
''')
    exe = tmp_path / "nickname"
    def native_path(p):
        s = str(p).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:] if sys.platform == "win32" else s
    prefix = ["wsl", "-d", "Debian", "--"] if sys.platform == "win32" else []
    subprocess.run(prefix + ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", native_path(ROOT/"hle/psp"), native_path(harness), native_path(ROOT/"hle/psp/hle_environment.c"), "-o", native_path(exe)], check=True)
    subprocess.run(prefix + [native_path(exe)], check=True)


@needs_host
def test_shell_resolves_pack_before_requiring_port_artwork(tmp_path):
    script = tmp_path/"mk/build.sh"
    script.parent.mkdir()
    script.write_bytes((ROOT/"mk/build.sh").read_bytes())
    def native_path(p):
        s = str(p).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:] if sys.platform == "win32" else s
    prefix = ["wsl", "-d", "Debian", "--"] if sys.platform == "win32" else []
    cmd = ["env", "-u", "AUDIENCE", "GUARD_ASSETS="+native_path(tmp_path/"missing.h"), "bash", native_path(script)]
    done = subprocess.run(prefix+cmd, capture_output=True, text=True)
    assert done.returncode == 2 and "physical PSP release assets missing" not in done.stderr
    assert "pack.py" in done.stderr and not (tmp_path/"obj").exists()


@needs_host
def test_shell_host_default_does_not_require_psp_artwork(tmp_path):
    script = tmp_path/"mk/build.sh"
    script.parent.mkdir()
    script.write_bytes((ROOT/"mk/build.sh").read_bytes())
    def native_path(p):
        s = str(p).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:] if sys.platform == "win32" else s
    prefix = ["wsl", "-d", "Debian", "--"] if sys.platform == "win32" else []
    done = subprocess.run(prefix + ["env", "-u", "AUDIENCE", "-u", "GUARD_ASSETS", "bash", native_path(script), "host"], capture_output=True, text=True)
    assert "physical PSP release assets missing" not in done.stderr
    assert "pack.py" in done.stderr  # Passed target-specific asset preflight; synthetic repo has no pack tool.
