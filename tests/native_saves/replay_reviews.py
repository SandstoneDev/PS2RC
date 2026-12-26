"""Replay the actual-C codec/store/bundle regressions with ASAN and UBSAN.

Run: python tests/native_saves/replay_reviews.py --out build/native-reviews
Requires GCC on Linux, or GCC in Windows' default WSL distribution. Windows
sources are copied by value to an owned ext4 temporary directory, avoiding 9p
filesystem latency. Exact source hashes, command, log and fixture archive are
written to the selected output directory. No emulator or user save is accessed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CASES = ('codec', 'store', 'bundle')


def _compiler():
    return os.environ.get('PS2RC_REVIEW_CC', 'gcc')


def available():
    if sys.platform == 'win32':
        if not shutil.which('wsl'):
            return False
        command = ['wsl', '--exec', _compiler(), '--version']
    elif sys.platform.startswith('linux'):
        if not shutil.which(_compiler()):
            return False
        command = [_compiler(), '--version']
    else:
        return False
    try:
        return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _wire(records):
    body = b''.join(struct.pack('<HH', len(a), len(b)) + a + b for a, b in records)
    return b'P2RCPATH' + struct.pack('<III', 1, len(records), zlib.crc32(body)) + body


def _maps():
    # The valid map comes from the production writer; invalid fixtures are built
    # independently so writer rejection cannot hide a runtime validation defect.
    sys.path.insert(0, str(REPO))
    from ps2rc.convert.psp_iso import encode_pathmap
    result = {'valid.bin': encode_pathmap({
        'BOOT.CFG': 'BOOT.CFG', 'disc/A': 'DATA/D0000002.BIN', 'disc/a': 'DATA/D0000003.BIN',
        'disc/Cafe': 'DATA/D0000004.BIN', 'disc/Caf\u00e9': 'DATA/D0000005.BIN'})}
    invalid = {
        'duplicate_physical': [(b'a', b'DATA/D0000001.BIN'), (b'b', b'DATA/D0000001.BIN')],
        'lower_physical': [(b'a', b'data/d0000001.bin')],
        'non83_physical': [(b'a', b'DATA/TOO_LONG_NAME.BIN')],
        'outside_alias': [(b'a', b'OTHER/NAME.BIN')],
        'fixed_alias': [(b'a', b'BOOT.CFG')],
        'invalid_utf8': [(b'disc/\xff', b'DATA/D0000001.BIN')],
        'duplicate_logical': [(b'a', b'DATA/D0000001.BIN'), (b'a', b'DATA/D0000002.BIN')],
        'physical_traversal': [(b'a', b'../ESCAPE.BIN')],
        'del_logical': [(b'disc/\x7f', b'DATA/D0000001.BIN')],
        'zero_alias': [(b'a', b'DATA/D0000000.BIN')],
        'overlong_utf8': [(b'disc/\xc0\x80', b'DATA/D0000001.BIN')],
        'surrogate_utf8': [(b'disc/\xed\xa0\x80', b'DATA/D0000001.BIN')],
        'above_unicode': [(b'disc/\xf4\x90\x80\x80', b'DATA/D0000001.BIN')],
        'truncated_utf8': [(b'disc/\xe2\x82', b'DATA/D0000001.BIN')],
    }
    result.update({name + '.bin': _wire(records) for name, records in invalid.items()})
    return result


def replay(case, output):
    if case not in CASES:
        raise ValueError('unknown review case: ' + case)
    if not available():
        raise RuntimeError('a GNU/POSIX compiler on Linux or the default WSL distribution is required')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    windows = sys.platform == 'win32'
    if windows:
        made = subprocess.run(['wsl', '--exec', 'mktemp', '-d', '/tmp/ps2rc-native-review.XXXXXXXXXX'],
                              check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        stage = made.stdout.strip()
        if not stage.startswith('/tmp/ps2rc-native-review.') or '\n' in stage:
            raise RuntimeError('unexpected WSL temporary directory')
    else:
        stage = tempfile.mkdtemp(prefix='ps2rc-native-review.')

    def run(args, **kw):
        if windows:
            args = ['wsl', '--cd', stage, '--exec'] + list(args)
        else:
            kw['cwd'] = stage
        return subprocess.run(args, **kw)

    def put(name, data):
        if windows:
            run(['tee', stage + '/' + name], input=data, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, check=True)
        else:
            Path(stage, name).write_bytes(data)

    files = [HERE / (case + '_review.c'), REPO / 'hle/core/hle_save_tree.c',
             REPO / 'hle/core/hle_save_tree.h']
    if case == 'store':
        files += [REPO / 'hle/core/hle_card_store.c', REPO / 'hle/core/hle_card_store.h']
    if case == 'bundle':
        files += [REPO / 'hle/core/hle_bundle.c', REPO / 'hle/core/hle_bundle.h']
    hashes = {}
    for path in files:
        data = path.read_bytes()
        hashes[path.name] = hashlib.sha256(data).hexdigest()
        put(path.name, data)
    fixtures = _maps() if case == 'bundle' else {}
    for name, data in fixtures.items():
        put(name, data)

    command = [_compiler(), '-std=c11', '-D_POSIX_C_SOURCE=200809L', '-g', '-O1', '-Wall',
               '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-misleading-indentation',
               '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-I.',
               case + '_review.c', 'hle_save_tree.c']
    if case != 'codec':
        command += ['hle_' + ('card_store' if case == 'store' else 'bundle') + '.c']
    if case == 'store':
        command += ['-Wl,--wrap=rename,--wrap=fsync']
    command += ['-o', 'review']
    result = run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
    log = result.stdout
    if result.returncode == 0:
        arguments = [stage + '/review']
        if case == 'bundle':
            arguments += list(fixtures)
        elif case == 'store':
            run(['mkdir', stage + '/fs'], check=True)
            arguments += [stage + '/fs']
        result = run(['env', 'ASAN_OPTIONS=abort_on_error=1:disable_coredump=1'] + arguments,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        log += result.stdout
    (output / (case + '.log')).write_text(log, encoding='utf-8')
    report = {'case': case, 'exit_code': result.returncode, 'sha256': hashes,
              'command': command, 'stage': stage, 'sanitizers': ['address', 'undefined']}
    if windows:
        archive = run(['tar', '-czf', '-', '.'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        if archive.returncode:
            raise RuntimeError('could not archive owned WSL fixture: ' + archive.stderr.decode(errors='replace'))
        (output / (case + '.tar.gz')).write_bytes(archive.stdout)
    else:
        shutil.make_archive(str(output.resolve() / case), 'gztar', root_dir=stage)
    report['archive_sha256'] = hashlib.sha256((output / (case + '.tar.gz')).read_bytes()).hexdigest()
    (output / (case + '.json')).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--case', choices=('all',) + CASES, default='all')
    args = parser.parse_args()
    out = args.out or Path(tempfile.mkdtemp(prefix='ps2rc-native-review-results.'))
    failed = False
    for case in CASES if args.case == 'all' else (args.case,):
        report = replay(case, out)
        print(case, report['exit_code'], out / (case + '.log'))
        failed |= report['exit_code'] != 0
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
