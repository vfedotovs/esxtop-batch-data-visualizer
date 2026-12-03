"""Failure-mode tests for scripts/*.sh strict mode and empty-match guards.

These scripts used to continue after empty grep/awk matches and print empty
tables with a zero exit status. They must now fail loudly: a clear error on
stderr and a non-zero exit. Valid input is covered by a before/after check
in development; this file focuses on the failure cases.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import write_csv

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None, reason="bash is required to run scripts/*.sh"
)

REPO_ROOT = Path(__file__).parent.parent
SCRIPTS = {
    "describe_extop": REPO_ROOT / "scripts" / "describe_extop.sh",
    "describe_extop_web": REPO_ROOT / "scripts" / "describe_extop_web.sh",
    "describe_physical_disk": REPO_ROOT / "scripts" / "describe_physical_disk.sh",
}

VM_SCRIPTS = ("describe_extop", "describe_extop_web")


def run_script(script, args, cwd, stdin="y\n"):
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        input=stdin,
        timeout=300,
    )


def assert_failed_with_error(proc, *needles):
    assert proc.returncode != 0, (
        "expected a non-zero exit, got %s\nstdout:\n%s\nstderr:\n%s"
        % (proc.returncode, proc.stdout, proc.stderr)
    )
    assert proc.stderr.strip(), (
        "expected a clear error on stderr, got empty stderr\nstdout:\n%s"
        % proc.stdout
    )
    combined = (proc.stderr + "\n" + proc.stdout).lower()
    if needles:
        assert any(n.lower() in combined for n in needles), (
            "expected one of %s in output\nstderr:\n%s\nstdout:\n%s"
            % (needles, proc.stderr, proc.stdout)
        )
    assert "error" in proc.stderr.lower()


@pytest.mark.parametrize("script_name", list(SCRIPTS))
def test_missing_input_file_fails_loudly(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    missing = workdir / "does-not-exist.csv"
    proc = run_script(SCRIPTS[script_name], [str(missing)], workdir)
    assert_failed_with_error(proc, "required")


@pytest.mark.parametrize("script_name", list(SCRIPTS))
def test_empty_input_file_fails_loudly(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    empty = workdir / "empty.csv"
    empty.write_text("", encoding="utf-8")
    proc = run_script(SCRIPTS[script_name], [str(empty)], workdir)
    assert_failed_with_error(proc, "empty")


@pytest.mark.parametrize("script_name", list(SCRIPTS))
def test_missing_argument_fails_loudly(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    proc = run_script(SCRIPTS[script_name], [], workdir)
    assert_failed_with_error(proc, "required")


@pytest.mark.parametrize("script_name", VM_SCRIPTS)
def test_no_virtual_machines_fails_loudly(tmp_path, script_name, no_vmdk_csv):
    workdir = tmp_path / "run"
    workdir.mkdir()
    proc = run_script(SCRIPTS[script_name], [str(no_vmdk_csv)], workdir)
    assert_failed_with_error(
        proc,
        "no virtual machines found",
        "no virtual disks found",
        "no vm vmdk categories found",
    )
    assert "unknown_vmdk" not in proc.stdout
    assert not any(
        line.startswith("SCOPE") and "VMDK" in line
        for line in proc.stdout.splitlines()
    ), proc.stdout


def test_no_physical_disks_fails_loudly(tmp_path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(
        tmp_path / "vmdk_only.csv",
        [
            "Virtual Disk(VM0)\\Average MilliSec/Write",
            "Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write",
        ],
    )
    proc = run_script(SCRIPTS["describe_physical_disk"], [str(csv_path)], workdir)
    assert_failed_with_error(proc, "no physical disk")


def test_no_matching_latency_columns_fails_loudly(tmp_path):
    """VMs and disks exist, but the counters describe_extop.sh greps for do not."""
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(
        tmp_path / "no_latency.csv",
        [
            "Virtual Disk(VM0)\\Commands/sec",
            "Virtual Disk(VM0:scsi0:0)\\Commands/sec",
        ],
    )
    proc = run_script(SCRIPTS["describe_extop"], [str(csv_path)], workdir)
    assert_failed_with_error(proc, "no matching columns")


def test_header_only_csv_fails_loudly(tmp_path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(tmp_path / "header_only.csv", [
        "Virtual Disk(VM0)\\Average MilliSec/Write",
        "Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write",
    ], rows=0)
    proc = run_script(SCRIPTS["describe_extop_web"], [str(csv_path)], workdir)
    assert_failed_with_error(proc, "no data points found")
