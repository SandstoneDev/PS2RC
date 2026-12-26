"""Shared PPSSPP runner for every agent: one PPSSPP at a time (file lock), boolean checks only.

    python tests/tools/ppsspp_run.py STAGE_DIR --wait-file NAME [--pattern REGEX] [--timeout S] [--app NAME]

Copies STAGE_DIR (an EBOOT.PBP plus its data files) to the PPSSPP memory stick as PSP/GAME/<app> (default: the stage
dir's name), starts PPSSPPWindows64.exe on it, waits until <app>/NAME exists and (with --pattern) contains the
regex, prints that file, then closes PPSSPP. The lock file ppsspp_run.lock in the PPSSPP folder serialises all
callers (waits up to 2 h), so parallel agents never kill each other's PPSSPP. Exit code 0 = file appeared (and
matched), 2 = timeout.
PPSSPP answers "does it run / pass", never numbers - timings and memory come from the PSP hardware.
"""
import msvcrt
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import json

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from ps2rc import config

PPSSPP_DIR = os.environ.get("PS2RC_PPSSPP_DIR") or config.tool("ppsspp_dir") or os.path.expanduser("~/PPSSPP")
EXE = os.path.join(PPSSPP_DIR, "PPSSPPWindows64.exe")
GAME = os.path.join(PPSSPP_DIR, "memstick", "PSP", "GAME")
LOCK = os.path.join(PPSSPP_DIR, "ppsspp_run.lock")


# Only the Popen handle created by this invocation is owned. A matching executable
# path (or an old PID) never grants ownership of another chat's emulator.
def kill_ppsspp(proc=None):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)


def foreign_running(executable=None):
    literal = os.path.normpath(executable or EXE).replace("'", "''")
    ps = ("$ErrorActionPreference='Stop'; $p=@(Get-CimInstance Win32_Process -Filter "
          "\"Name='PPSSPPWindows64.exe'\" | Where-Object { $_.ExecutablePath -and "
          " $_.ExecutablePath -ieq '%s' }); $p.Count" % literal)
    result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps],
                            capture_output=True, text=True, check=True)
    return int(result.stdout.strip()) != 0


def destination(base, app):
    if not re.fullmatch(r'PS2RC_[A-Za-z0-9_-]+', app):
        raise ValueError('only a simple PS2RC_* app name is allowed')
    root = os.path.realpath(base)
    path = os.path.join(root, app)
    if os.path.normcase(os.path.dirname(os.path.realpath(path))) != os.path.normcase(root):
        raise ValueError('destination escapes the PS2RC game directory')
    return path


def result_name(name):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or '..' in name or name in ('.', ''):
        raise ValueError('result must be a simple filename')
    return name


def suite_failure(destinations):
    for _, name, dst in destinations:
        path = os.path.join(dst, 'session.log')
        if os.path.isfile(path):
            with open(path, encoding='utf-8', errors='replace') as f:
                if 'CHAIN STOP:' in f.read():
                    return name
    return None


def archive_writable(dst, archive_root):
    if not os.path.isdir(dst):
        return None
    out = os.path.join(archive_root, '%s_%s' % (time.time_ns(), os.path.basename(dst)))
    os.makedirs(out)
    for name in os.listdir(dst):
        if is_read_only(name) or name == 'EBOOT.PBP' or name.lower().endswith('.prx'):
            continue
        source, target = os.path.join(dst, name), os.path.join(out, name)
        if os.path.islink(source):
            raise ValueError('refusing to archive a linked writable entry')
        if os.path.isdir(source):
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
    for root, _, files in os.walk(out):
        for name in files:
            target = os.path.join(root, name)
            source = os.path.join(dst, os.path.relpath(target, out))
            def digest(path):
                with open(path, 'rb') as f:
                    return hashlib.file_digest(f, 'sha256').digest()
            if digest(source) != digest(target):
                raise OSError('archive verification failed: ' + source)
    print('archived writable output: ' + out, flush=True)
    return out


# 2026-10-05: the stage holds ~1-4 GB of read-only disc data (disc/, movies/, the ELF, the ISO metadata); copying it
# took 5-10 minutes per run. Those files are hard-linked into the memstick (same E: drive); everything else (EBOOT,
# settings, the prx, logs, memory-card files - anything the EBOOT may write) is still copied, so a write by the
# emulator can never reach the stage. Falls back to a copy when a link is impossible.
READ_ONLY_TOP = ("disc", "movies", "iso_meta.bin", "discmap.txt")


def is_read_only(top):
    """disc data or the disc's boot program (SXXX_nnn.nn)"""
    return top in READ_ONLY_TOP or re.fullmatch(r"S[A-Z]{3}_\d{3}\.\d\d", top) is not None


def stage_copy(stage, dst):
    def ignore(root, names):
        if os.path.abspath(root) != os.path.abspath(stage):
            return []
        return [n for n in names if n.startswith(('session', 'prof', 'results_', 'shot_'))
                or n in ('chain_result.txt', 'run_counter.txt', 'CRASH.TXT')]
    def copy_one(src, d):
        rel = os.path.relpath(src, stage).replace("\\", "/")
        if is_read_only(rel.split("/", 1)[0]):
            try:
                os.link(src, d)
                return d
            except OSError:
                pass
        return shutil.copy2(src, d)
    shutil.copytree(stage, dst, copy_function=copy_one, ignore=ignore)


def isolated_profile(root, model):
    """An owned portable copy isolates SYSTEM, SAVEDATA and game state as well as GAME.
    The normal shared runner lock still serialises launches. Never reuse a user's profile.
    """
    root=os.path.realpath(root)
    if os.path.splitdrive(root)[0].upper() in ('F:', 'G:'):
        raise ValueError('QA profiles must stay on the host, not a physical PSP card')
    marker=os.path.join(root,'.ps2rc-qa-profile.json')
    expected={'owner':'PS2RC isolated functional QA','root':root,'model':model}
    if os.path.exists(root) and os.listdir(root):
        if not os.path.isfile(marker) or json.load(open(marker,encoding='utf-8')) != expected:
            raise ValueError('refusing an unowned or different-model emulator profile')
    else:
        os.makedirs(root,exist_ok=True)
        with open(marker,'x',encoding='utf-8') as f: json.dump(expected,f)
    executable=os.path.join(root,'PPSSPPWindows64.exe')
    if not os.path.exists(executable): shutil.copy2(EXE,executable)
    with open(EXE,'rb') as a,open(executable,'rb') as b:
        if hashlib.file_digest(a,'sha256').digest()!=hashlib.file_digest(b,'sha256').digest():
            raise ValueError('QA executable differs from the selected shared emulator')
    assets=os.path.join(root,'assets')
    if not os.path.exists(assets):shutil.copytree(os.path.join(PPSSPP_DIR,'assets'),assets)
    system=os.path.join(root,'memstick','PSP','SYSTEM');os.makedirs(system,exist_ok=True)
    ini=os.path.join(system,'ppsspp.ini')
    if not os.path.exists(ini):
        with open(ini,'x',encoding='utf-8') as f:
            f.write('[General]\nFirstRun = False\nAutoRun = True\nEnable Logging = True\nFileLogging = True\n'
                    'CheckForNewVersion = False\nEnableCheats = False\nEnablePlugins = False\n'
                    'PauseOnLostFocus = False\nPauseWhenMinimized = False\n'
                    'RemoteDebuggerOnStartup = True\nRemoteDebuggerLocal = True\nRemoteISOPort = 33663\n'
                    '[SystemParam]\nPSPModel = %d\nNickName = PS2RC PRIVATE QA\nEncryptSave = True\n'
                    '[CPU]\nCPUCore = 1\n[Graphics]\nGPUBackend = 0\n' % (0 if model=='fat' else 1))
    return executable,os.path.join(root,'memstick','PSP','GAME')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage')
    parser.add_argument('--wait-file', required=True)
    parser.add_argument('--pattern')
    parser.add_argument('--timeout', type=float, default=900)
    parser.add_argument('--app')
    parser.add_argument('--extra-stage', action='append', default=[])
    parser.add_argument('--wait-app')
    parser.add_argument('--archive-dir')
    parser.add_argument('--profile-root',help='owned isolated portable profile, retained for restart tests')
    parser.add_argument('--psp-model',choices=('fat','slim'),default='slim')
    parser.add_argument('--boot-image',help='owned homebrew ISO to boot instead of the staged PBP')
    parser.add_argument('--wait-state',help='32 lowercase hex bundled state identity (isolated profile only)')
    args = parser.parse_args()
    stage = os.path.abspath(args.stage)
    want, pattern, timeout = result_name(args.wait_file), args.pattern, args.timeout
    app = args.app or os.path.basename(stage.rstrip('\\/'))
    executable,cwd,game=EXE,PPSSPP_DIR,GAME
    if args.profile_root:
        executable,game=isolated_profile(args.profile_root,args.psp_model)
        cwd=os.path.dirname(executable)
    if (args.wait_state or args.boot_image) and not args.profile_root:
        raise ValueError('ISO/state QA requires an isolated profile')
    if args.wait_state and not re.fullmatch('[0-9a-f]{32}',args.wait_state):
        raise ValueError('invalid bundled state identity')
    stages = [(stage, app)] + [(os.path.abspath(p), os.path.basename(os.path.normpath(p))) for p in args.extra_stage]
    destinations = [(s, name, destination(game, name)) for s, name in stages]
    if len({os.path.normcase(d) for _, _, d in destinations}) != len(destinations):
        raise ValueError('duplicate suite destinations')
    wait_app = args.wait_app or app
    if wait_app not in {name for _, name in stages}:
        raise ValueError('wait-app must be a staged member of this suite')
    for source, _, dst in destinations:
        try:
            overlap = os.path.commonpath([source, dst]) in (source, dst)
        except ValueError:                       # different Windows volumes cannot overlap
            overlap = False
        if not os.path.isdir(source) or overlap:
            raise ValueError('invalid stage or stage/destination overlap')
    archive_root = args.archive_dir or os.path.join(os.path.dirname(stage), 'ppsspp_run_archive')
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT)
    deadline = time.time() + 7200
    while True:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if time.time() > deadline:
                print("lock timeout")
                return 3
            time.sleep(2)
    proc = None
    try:
        announced = False
        while foreign_running() or (os.path.normcase(executable)!=os.path.normcase(EXE) and foreign_running(executable)):
            if not announced:
                print('shared PPSSPP executable is in use; waiting without terminating it', flush=True)
                announced = True
            if time.time() > deadline:
                print('foreign PPSSPP wait timeout')
                return 3
            time.sleep(2)
        for source, name, dst in destinations:
            archive_writable(dst, archive_root)
            if os.path.exists(dst):
                shutil.rmtree(dst)
            stage_copy(source, dst)
        target = (os.path.join(cwd,'memstick','PSP','PS2RC',args.wait_state,want) if args.wait_state
                  else os.path.join(destination(game, wait_app), want))
        if os.path.exists(target):
            raise ValueError('stale wait result in stage')
        boot=os.path.join(destination(game,app),'EBOOT.PBP')
        if args.boot_image:
            source=os.path.realpath(args.boot_image)
            if not source.lower().endswith('.iso') or not os.path.isfile(source):raise ValueError('invalid ISO')
            image_dir=os.path.join(cwd,'ISO');os.makedirs(image_dir,exist_ok=True)
            boot=os.path.join(image_dir,app+'.iso');shutil.copy2(source,boot)
        proc = subprocess.Popen([executable, boot, '--log='+os.path.join(cwd,'qa-emulator.log')], cwd=cwd,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        ok = False
        while time.time() - t0 < timeout:
            time.sleep(2)
            failed = suite_failure(destinations)
            if failed:
                print('chain failed in ' + failed + '; stopping owned emulator', flush=True)
                break
            if os.path.exists(target):
                text = open(target, encoding="utf-8", errors="replace").read()
                if pattern is None or re.search(pattern, text):
                    time.sleep(1)
                    if suite_failure(destinations):
                        print('chain failed during completion settle; stopping owned emulator', flush=True)
                        break
                    ok = True
                    break
            if proc.poll() is not None:
                break
        if os.path.exists(target):
            print(open(target, encoding="utf-8", errors="replace").read())
        print("ppsspp_run: %s after %.0f s" % ("OK" if ok else "TIMEOUT/EXIT", time.time() - t0))
        return 0 if ok else 2
    finally:
        kill_ppsspp(proc)
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
