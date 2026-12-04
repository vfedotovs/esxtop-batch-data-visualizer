"""Helpers for the container report (scripts/describe_extop_web.sh) tests."""

import shutil
from pathlib import Path

import pytest

from tests.support.common import DESCRIBE_SCRIPT

@pytest.fixture
def run_describe(tmp_path):
    """Run scripts/describe_extop_web.sh on a CSV inside an isolated cwd."""
    import subprocess

    def _run(csv_path, cwd=None):
        bash = shutil.which("bash")
        if bash is None:  # pragma: no cover - linux CI always has bash
            pytest.skip("bash is required to run describe_extop_web.sh")
        workdir = Path(cwd) if cwd else tmp_path / "run"
        workdir.mkdir(parents=True, exist_ok=True)
        return subprocess.run(
            [bash, str(DESCRIBE_SCRIPT), str(csv_path)],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=300,
        )

    return _run
