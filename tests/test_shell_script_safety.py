"""Failure-mode tests for scripts/*.sh strict mode and empty-match guards.

These scripts used to continue after empty grep/awk matches and print empty
tables with a zero exit status. They must now fail loudly: a clear error on
stderr and a non-zero exit. Valid input must still produce a summary and
exit 0, including captures large enough that `printf | head` would SIGPIPE
under `set -o pipefail`.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import make_header, write_csv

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


def run_script(script, args, cwd, stdin="y\n", env=None):
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        input=stdin,
        timeout=300,
        env=run_env,
    )


LATENCY_COLUMNS = [
    "Virtual Disk(VM0)\\Average MilliSec/Write",
    "Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write",
    "Virtual Disk(VM0)\\Average MilliSec/Read",
    "Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Read",
]

PDISK_COLUMNS = [
    "Physical Disk SCSI Device(naa.60050abcdef)\\Average Driver MilliSec/Read",
    "Physical Disk SCSI Device(naa.60050abcdef)\\Average Driver MilliSec/Write",
]


def write_csv_with_fractional_timestamps(path, column_tails, rows):
    """Write a capture whose every data-row timestamp matches TS_GREP_RE.

    ``write_csv`` encodes the row index in the minute field with ``%02d``, so
    rows >= 100 produce cells that the describe scripts do not treat as
    timestamps. Fractional seconds stay inside the accepted pattern.
    """
    lines = [make_header(column_tails)]
    for r in range(rows):
        timestamp = '"10/03/2025 12:00:00.%06d"' % r
        values = ['"%.2f"' % (i + r) for i in range(1, len(column_tails) + 1)]
        lines.append(",".join([timestamp] + values))
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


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


@pytest.mark.parametrize("script_name", VM_SCRIPTS)
def test_header_only_csv_fails_loudly(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(tmp_path / "header_only.csv", [
        "Virtual Disk(VM0)\\Average MilliSec/Write",
        "Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write",
    ], rows=0)
    proc = run_script(SCRIPTS[script_name], [str(csv_path)], workdir)
    assert_failed_with_error(proc, "no data points found")


def test_scripts_enable_strict_mode():
    for name, script in SCRIPTS.items():
        source = script.read_text(encoding="utf-8")
        assert "set -euo pipefail" in source, name


@pytest.mark.parametrize("script_name", VM_SCRIPTS)
def test_valid_vmdk_capture_exits_zero_with_summary(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(tmp_path / "ok.csv", LATENCY_COLUMNS)
    proc = run_script(SCRIPTS[script_name], [str(csv_path)], workdir)
    assert proc.returncode == 0, "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr)
    assert "VM0" in proc.stdout
    assert "scsi0:0" in proc.stdout
    assert "Average MilliSec/Write" in proc.stdout
    assert "Average MilliSec/Read" in proc.stdout
    assert "error" not in proc.stderr.lower()


def test_valid_physical_disk_capture_exits_zero_with_summary(tmp_path):
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(tmp_path / "pdisk.csv", PDISK_COLUMNS)
    proc = run_script(SCRIPTS["describe_physical_disk"], [str(csv_path)], workdir)
    assert proc.returncode == 0, "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr)
    assert "naa.60050abcdef" in proc.stdout
    assert "Average Driver MilliSec/Read" in proc.stdout
    assert "Average Driver MilliSec/Write" in proc.stdout
    assert "error" not in proc.stderr.lower()


def test_physical_disk_no_matching_latency_columns_fails_loudly(tmp_path):
    """Devices exist, but the driver-latency counters the script greps for do not."""
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv(
        tmp_path / "pdisk_no_latency.csv",
        ["Physical Disk SCSI Device(naa.60050abcdef)\\Commands/sec"],
    )
    proc = run_script(SCRIPTS["describe_physical_disk"], [str(csv_path)], workdir)
    assert_failed_with_error(proc, "no matching columns")


@pytest.mark.parametrize("script_name", VM_SCRIPTS)
def test_many_timestamps_do_not_trip_pipefail(tmp_path, script_name):
    """A capture whose timestamp list exceeds the pipe buffer must still succeed.

    Before this fix, `printf '%s\n' "$timestamps" | head -n 1` exited 141 under
    `set -o pipefail` once the list no longer fit in the pipe buffer.
    """
    workdir = tmp_path / "run"
    workdir.mkdir()
    csv_path = write_csv_with_fractional_timestamps(
        tmp_path / "many_ts.csv", LATENCY_COLUMNS, rows=25000
    )
    proc = run_script(SCRIPTS[script_name], [str(csv_path)], workdir)
    assert proc.returncode == 0, "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr)
    assert "10/03/2025 12:00:00.000000" in proc.stdout
    assert "10/03/2025 12:00:00.024999" in proc.stdout


@pytest.mark.parametrize("script_name", list(SCRIPTS))
def test_prefers_virtual_env_python(tmp_path, script_name):
    workdir = tmp_path / "run"
    workdir.mkdir()
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    marker = tmp_path / "python_used"
    wrapper = venv_bin / "python3"
    real = sys.executable
    wrapper.write_text(
        "#!/bin/bash\nprintf 'called\\n' >> \"%s\"\nexec \"%s\" \"$@\"\n"
        % (marker, real),
        encoding="utf-8",
    )
    wrapper.chmod(0o755)

    columns = PDISK_COLUMNS if script_name == "describe_physical_disk" else LATENCY_COLUMNS
    csv_path = write_csv(tmp_path / "ok.csv", columns)
    proc = run_script(
        SCRIPTS[script_name],
        [str(csv_path)],
        workdir,
        env={"VIRTUAL_ENV": str(tmp_path / "venv")},
    )
    assert proc.returncode == 0, "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr)
    assert marker.exists() and marker.read_text(encoding="utf-8").strip(), (
        "expected VIRTUAL_ENV/bin/python3 to be invoked\nstdout:\n%s\nstderr:\n%s"
        % (proc.stdout, proc.stderr)
    )
