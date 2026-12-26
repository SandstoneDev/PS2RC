"""Actual portable C regressions; no emulator, hardware, or personal save data."""
import importlib.util
from pathlib import Path

import pytest


@pytest.mark.parametrize('case,marker', [('codec', 'CODEC_REVIEW_PASS'),
                                        ('store', 'STORE_FAULTS_PASS'),
                                        ('bundle', 'PATH_REVIEW_FAILURES 0')])
def test_actual_c_review(case, marker, tmp_path):
    driver = Path(__file__).with_name('replay_reviews.py')
    assert driver.is_file(), 'portable replay driver is missing'
    spec = importlib.util.spec_from_file_location('native_review_replay', driver)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not module.available():
        pytest.skip('requires GNU/POSIX C compiler on Linux or in the default WSL distribution')
    result = module.replay(case, tmp_path)
    assert result['exit_code'] == 0, (tmp_path / (case + '.log')).read_text(encoding='utf-8')
    assert marker in (tmp_path / (case + '.log')).read_text(encoding='utf-8')
    assert result['sha256']
