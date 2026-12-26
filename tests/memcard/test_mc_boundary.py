"""Owned-path actual libmc regression tests; never use a user's save directory."""
from pathlib import Path
import subprocess, tempfile
import pytest
from ps2rc import config

ROOT=Path(__file__).resolve().parents[2]
WORK=Path(tempfile.mkdtemp(prefix='ps2rc_mc_'))

@pytest.mark.skipif(not config.have_bash(),reason='needs WSL gcc')
@pytest.mark.parametrize('mode',['rename_fail','delete_fail','close_fail','flush','committed','checkpoint_fault','metadata','list_fail','stat_fail','short_write','format_fail','copy_fail','callbacks','setinfo_dirty','backend_errors','format_pending','rename_writer'])
def test_checked_libmc(mode):
    # Resolve a fresh owned directory per case; no recursive deletes in this runner.
    WORK.mkdir(parents=True,exist_ok=True)
    result=subprocess.run(config.bash_argv(str(ROOT/'tests/memcard/mc_boundary.sh'),mode,config.posix_path(str(WORK))),text=True,encoding='utf-8',errors='replace',capture_output=True)
    (WORK/(mode+'.log')).write_text(result.stdout+result.stderr,encoding='utf-8')
    assert result.returncode==0,result.stdout+result.stderr
