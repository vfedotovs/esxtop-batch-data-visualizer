"""scripts/docker_smoke.sh fails when something is wrong, and cleans up (#96).

A stub ``docker`` on ``PATH`` stands in for the daemon. The checks against the
real image run in the ``docker`` job of .github/workflows/ci.yml.
"""

import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="bash script")

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "docker_smoke.sh"
CAPTURE = REPO_ROOT / "tests" / "fixtures" / "standard_us.csv"

# Every container exits at once with code 3.
STUB = """#!/bin/bash
echo "$*" >> "$STUB_CALLS"
case "$1" in
  run) echo cid1 ;;
  ps) echo cid1 ;;
  logs) echo "container output" ;;
  inspect)
    case "$3" in
      *Running*) echo false ;;
      *ExitCode*) echo 3 ;;
    esac ;;
esac
"""


def _run(tmp_path, *args):
    """Run the script with the stub; return the result and the docker calls."""
    stub = tmp_path / "bin" / "docker"
    stub.parent.mkdir()
    stub.write_text(STUB, encoding="utf-8")
    stub.chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = dict(os.environ, STUB_CALLS=str(calls), TMPDIR=str(scratch),
               PATH=os.pathsep.join([str(stub.parent), os.environ["PATH"]]))
    result = subprocess.run([str(SCRIPT), *map(str, args)], env=env, timeout=60,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True)
    assert list(scratch.iterdir()) == []
    return result, calls.read_text(encoding="utf-8").splitlines()


def test_failed_container_fails_the_script_and_is_removed(tmp_path):
    result, calls = _run(tmp_path, "image:tag", CAPTURE)
    assert result.returncode == 1
    assert "FAIL: esxtop-viz html exited with code 3" in result.stderr
    assert "container output" in result.stderr
    assert "OK" not in result.stdout
    assert calls[-1] == "rm -f -v cid1"


@pytest.mark.parametrize("args", [(), ("image:tag",), ("image:tag", "no-such.csv")])
def test_bad_arguments_fail_before_docker_is_used(tmp_path, args):
    result, calls = _run(tmp_path, *args)
    assert result.returncode == 2
    assert result.stderr.strip()
    assert calls == []
