"""Real C core/store/codec/controller + fake SDK; owned /tmp is never the user's PSP.

This proves control/data flow and failure handling, not savedata encryption, hardware
capacity, actual GU rendering or performance. Real utility/PPSSPP/hardware gates are separate.
"""
from pathlib import Path
import subprocess

import pytest
from ps2rc import config

SCRIPT=Path(__file__).with_name('replay.sh')
UTILITY_CASES=('save','load','init_error','init_partial_error','shutdown_error','result_error',
               'oversize','cancel_pre','cancel_active','status_error','volatile','gu_error',
               'wrong_type_idle','wrong_type_rejected')
CONTROLLER_CASES=('locator_renamed_eboot','fd_pressure','repeat_same_time_restart','blank','home_native_restart','legacy_metadata','legacy_recover','legacy_deep',
                  'fat_rounds','budget','conflict','corrupt_header','corrupt_count','corrupt_both',
                  'sdk_broken_fallback','sdk_unknown_fatal','partial_native_only','partial_native_fallback',
                  'locator_mdir_relative','locator_mdir_absolute','locator_ddir_shared','locator_ddir_relative','locator_ddir_current','locator_ddir_iso_no_base',
                  'locator_current_eboot','locator_iso_relative','locator_iso_no_base','locator_missing','locator_no_hint',
                  'locator_forbidden','locator_traversal','locator_ddir_traversal','locator_disc0',
                  'locator_truncated','locator_io','locator_authoritative',
                  'locator_overlap_namespace','locator_overlap_state','locator_overlap_casefold','locator_overlap_sibling')

def invoke(*args):
    result=subprocess.run(config.bash_argv(str(SCRIPT),*args),capture_output=True,timeout=180)
    output=(result.stdout+result.stderr).decode('utf-8','replace')
    assert result.returncode==0,output[-12000:]
    return output

@pytest.fixture(scope='session')
def native_replay(tmp_path_factory):
    if not config.have_bash(): pytest.skip('requires bash/WSL and gcc')
    output=invoke('build')
    roots=[line[5:] for line in output.splitlines() if line.startswith('WORK=')]
    assert len(roots)==1 and roots[0].startswith('/'),output
    # Cases and compiled binaries remain in the owned WSL temporary directory for diagnosis.
    logs=tmp_path_factory.mktemp('native-replay-logs')
    return roots[0],logs

@pytest.mark.parametrize('mode',UTILITY_CASES)
def test_utility_lifecycle(native_replay,mode):
    work,logs=native_replay
    output=invoke('utility',mode,work)
    (logs/f'utility_{mode}.log').write_text(output,encoding='utf-8')
    assert f'PASS {mode}' in output

@pytest.mark.parametrize('scenario',CONTROLLER_CASES)
def test_native_controller(native_replay,scenario):
    work,logs=native_replay
    output=invoke('controller',scenario,work)
    (logs/f'controller_{scenario}.log').write_text(output,encoding='utf-8')
    assert 'PASS ' in output
