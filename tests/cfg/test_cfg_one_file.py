"""One settings file: the game folder's. Version 0.3.0's in-game menu saved a second copy into the state folder and that
copy hid every later change made in the converter or in the game folder (hle_paths_cfg_adopt, hle_cfg.c load).
The PSP branch of the reader runs here on the host: sceIo* on a folder named "ms0:", renames refuse an existing name
as the memory stick's file system does."""
import os
import shutil
import subprocess

import pytest
from ps2rc import config

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
GAME = "ms0:/PSP/GAME/PS2RC_X/"
STATE = "ms0:/PSP/PS2RC/%s/" % ("0123456789abcdef" * 2)
BOOT = ("schema=1\ngame_id=PS2RC%3Atest\nstate_id=" + "0123456789abcdef" * 2 +
        "\ngame_name=P2RC01234567\nkey=" + "ab" * 16 + "\ntitle=test\n")

MAIN_C = r"""
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include "pspiofilemgr.h"
#include "hle_cfg.h"
#include "hle_paths_psp.h"
static int renames, fail_from;                         /* this rename and all later ones fail (0 = none) */
static int full;                                       /* 1 = the memory stick is full */
static int err(void) { return (int)(0x80010000u | (unsigned)errno); }
int sceIoOpen(const char *p, int f, int m) { int r = open(p, f, m); return r < 0 ? err() : r; }
int sceIoRead(int f, void *b, unsigned n) { return (int)read(f, b, n); }
int sceIoWrite(int f, const void *b, unsigned n) { return full ? -1 : (int)write(f, b, n); }
int sceIoClose(int f) { return close(f) ? err() : 0; }
int64_t sceIoLseek(int f, int64_t o, int w) { return lseek(f, o, w == PSP_SEEK_END ? SEEK_END : SEEK_SET); }
int sceIoMkdir(const char *p, int m) { return mkdir(p, m) ? err() : 0; }
int sceIoRemove(const char *p) { return unlink(p) ? err() : 0; }
int sceIoGetstat(const char *p, SceIoStat *o)
{
    struct stat s;
    if (stat(p, &s)) return err();
    memset(o, 0, sizeof *o); o->st_mode = s.st_mode; o->st_size = s.st_size;
    return 0;
}
int sceIoRename(const char *a, const char *b)
{
    if ((fail_from && ++renames >= fail_from) || !access(b, F_OK)) return -1;
    return rename(a, b) ? err() : 0;
}
SceUID sceKernelAllocPartitionMemory(int a, const char *n, int t, unsigned s, void *p) { return -1; }
void *sceKernelGetBlockHeadAddr(SceUID u) { return NULL; }
const char *hle_plat_disc_root(void) { return hle_paths_write_root(); }
uint32_t hle_st_crc32(const void *p, unsigned n) { return 0; }                    /* path maps only: none here */
int main(int c, char **v)
{
    if (hle_paths_init("ms0:/PSP/GAME/PS2RC_X/EBOOT.PBP") < 0) return 3;
    fail_from = atoi(v[1]); full = atoi(v[2]);
    const char *a = hle_cfg_get("a"), *b = hle_cfg_get("b"), *d = hle_cfg_get("d");
    printf("a=%s b=%s d=%s root=%s\n", a ? a : "-", b ? b : "-", d ? d : "-", hle_cfg_root());
    return 0;
}
"""


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not config.have_bash() or (os.name != "nt" and not shutil.which("gcc")):
        pytest.skip("needs bash + gcc (Linux, or WSL on Windows)")
    d = tmp_path_factory.mktemp("cfg_one")
    (d / "main.c").write_text(MAIN_C, encoding="ascii")
    (d / "pre.h").write_text("#include <fcntl.h>\n#include <stdint.h>\n#define PSP_SEEK_SET 0\n#define PSP_SEEK_END 2\n"
                             "typedef int64_t SceOff;\nconst char *hle_plat_disc_root(void);\n"
                             "int64_t sceIoLseek(int, int64_t, int);\nint sceIoRemove(const char *);\n"
                             "int sceIoRename(const char *, const char *);\n", encoding="ascii")
    r, w = config.posix_path(ROOT), config.posix_path(str(d))
    p = subprocess.run(config.bash_c_argv(
        "gcc -O1 -DHLE_PSP -DHLE_CFG_STANDALONE -include '%s/pre.h' -I'%s/tests/native_saves/controller_fake' "
        "-I'%s/hle/core' -I'%s/hle/psp' '%s/hle/core/hle_cfg.c' '%s/hle/core/hle_bundle.c' '%s/hle/psp/hle_paths_psp.c' "
        "'%s/main.c' -o '%s/t'" % (w, r, r, r, r, r, r, w, w)), capture_output=True, timeout=300)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")

    def run(case, game, state, fail_from=0, full=0, starts=1):
        """each start of the game on a memory stick with these files -> (last line, {path: text})"""
        # the folder "ms0:" cannot be made by Windows: the shell makes and lists it, inside its own temp folder
        mk = "".join("printf '%%s' '%s' > '%s%s'; " % (t, base, n)
                     for base, files in ((GAME, dict(game, **{"BOOT.CFG": BOOT})), (STATE, state)) for n, t in files.items())
        cmd = ("set -e; cd /tmp; rm -rf /tmp/ps2rc_cfg_one_%s; mkdir /tmp/ps2rc_cfg_one_%s; cd /tmp/ps2rc_cfg_one_%s; "
               "mkdir -p %s %s; %s" % (case, case, case, GAME, STATE, mk) +
               "".join("'%s/t' %d %d; " % (w, fail_from, full) for _ in range(starts)) +
               "for f in %sps2rc* %sps2rc*; do if [ -f \"$f\" ]; then echo \"@$f\"; cat \"$f\"; fi; done; cd /tmp; "
               "rm -rf /tmp/ps2rc_cfg_one_%s" % (GAME, STATE, case))
        sh = d / ("%s.sh" % case)
        sh.write_text(cmd + "\n", encoding="ascii", newline="\n")
        q = subprocess.run(config.bash_argv(str(sh)), capture_output=True, timeout=120)
        out = q.stdout.decode().replace("\r\n", "\n")
        assert q.returncode == 0, out + q.stderr.decode("utf-8", "replace")
        head, *files = out.split("@")
        return head.strip().split("\n")[-1], {f.split("\n", 1)[0]: f.split("\n", 1)[1] for f in files}
    return run


OLD = "a=folder\nb=folder\n"
MENU = "a=menu\nb=menu\n"


def test_game_folder_is_the_only_file(runner):
    line, files = runner("plain", {"ps2rc.cfg": OLD, "ps2rc_dev.cfg": "d=dev\n"}, {})
    assert line == "a=folder b=folder d=dev root=" + GAME
    assert set(files) == {GAME + "ps2rc.cfg", GAME + "ps2rc_dev.cfg"}


def test_menu_copy_moves_into_the_game_folder_once(runner):
    line, files = runner("adopt", {"ps2rc.cfg": OLD}, {"ps2rc.cfg": MENU}, starts=2)
    assert line == "a=menu b=menu d=- root=" + GAME
    assert files == {GAME + "ps2rc.cfg": MENU, GAME + "ps2rc.cfg.bak": OLD, STATE + "ps2rc.cfg.moved": MENU}


def test_later_changes_in_the_game_folder_win(runner):
    """the reported fault: the converter's new values had no effect after a save in the menu"""
    line, files = runner("later", {"ps2rc.cfg": OLD}, {"ps2rc.cfg.moved": MENU, "ps2rc.cfg.bak": MENU})
    assert line.startswith("a=folder b=folder") and files[GAME + "ps2rc.cfg"] == OLD


def test_developer_file_moves_too(runner):
    line, files = runner("dev", {"ps2rc.cfg": OLD, "ps2rc_dev.cfg": "d=old\n"}, {"ps2rc_dev.cfg": "d=menu\n"})
    assert line == "a=folder b=folder d=menu root=" + GAME


@pytest.mark.parametrize("fail_from,full", [(0, 1), (1, 0), (2, 0), (3, 0)])
def test_failed_move_loses_nothing(runner, fail_from, full):
    line, files = runner("fail%d%d" % (fail_from, full), {"ps2rc.cfg": OLD}, {"ps2rc.cfg": MENU}, fail_from, full)
    assert line.startswith("a=menu b=menu")                    # what was in effect stays in effect
    texts = list(files.values())
    assert MENU in texts and OLD in texts
