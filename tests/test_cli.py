"""Tests for the esxtop-viz CLI (describe / list / stats / chart / all)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from esxtop_visualizer.cli import main
from tests.describe_fixtures import synthetic_capture

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"


def test_describe_yes_skips_the_prompt(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)  # reading stdin would crash

    rc = main(["describe", str(FIXTURE), "--yes", "-o", str(tmp_path), "--no-color"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "SCSI Read Latency Summary (Average MilliSec/Read)" in out
    assert (tmp_path / "col_1.data").exists()


def test_describe_honours_esxtop_noninteractive(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ESXTOP_NONINTERACTIVE", "1")
    monkeypatch.setattr(sys, "stdin", None)

    assert main(["describe", str(FIXTURE), "-o", str(tmp_path)]) == 0


def test_stats_scopes(tmp_path, capsys):
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=5)

    assert main(["stats", str(csv_path), "-o", str(tmp_path / "vm")]) == 0
    vm_out = capsys.readouterr().out
    assert main(["stats", str(csv_path), "--scope", "pdisk", "-o", str(tmp_path / "pd")]) == 0
    pdisk_out = capsys.readouterr().out
    assert main(["all", str(csv_path), "-o", str(tmp_path / "all")]) == 0
    all_out = capsys.readouterr().out

    assert "Found 7 VM VMDK stat categories." in vm_out
    assert "PHYSICAL DISK WRITE LATENCY" in pdisk_out and "SCOPE" not in pdisk_out
    assert all_out == vm_out + pdisk_out


def test_all_reports_both_and_fails_if_either_fails(tmp_path, capsys):
    rc = main(["all", str(FIXTURE), "-o", str(tmp_path)])

    captured = capsys.readouterr()
    assert rc == 1
    assert "Found 5 VM VMDK stat categories." in captured.out
    assert "Average Driver MilliSec/Write" in captured.err


def test_list_columns_and_categories(capsys):
    assert main(["list", str(FIXTURE), "--pattern", "scsi0:1", "--limit", "1"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Column 5 RAW \\\\esx01.example.com\\Virtual Disk(VM0:scsi0:1)\\Average MilliSec/Read' "]

    assert main(["list", str(FIXTURE), "--categories"]) == 0
    assert "VM0\tscsi0:0\tAverage MilliSec/Write" in capsys.readouterr().out.splitlines()


def test_chart_writes_png(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("MPLBACKEND", "Agg")

    rc = main(["chart", str(FIXTURE), "10", "-o", str(tmp_path)])

    assert rc == 0
    assert (tmp_path / "col_10.data").exists()
    assert (tmp_path / "col_10.meta").read_text() == "VM0:scsi0:0 - Average MilliSec/Write"
    assert (tmp_path / "esxtop_col_10.png").stat().st_size > 0


@pytest.mark.parametrize("argv,needle", [
    (["describe", "/no/such.csv", "--yes"], "is required"),
    (["list", "/no/such.csv"], "is required"),
    (["chart", str(FIXTURE), "999"], "out of range"),
])
def test_errors_exit_1_with_message(argv, needle, capsys, tmp_path):
    if argv[0] == "chart":
        argv = argv + ["-o", str(tmp_path)]

    assert main(argv) == 1
    assert needle in capsys.readouterr().err


def test_python_dash_m_and_console_script_entry_point(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    proc = subprocess.run([sys.executable, "-m", "esxtop_visualizer", "--help"],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0
    for command in ("describe", "list", "stats", "chart", "all"):
        assert command in proc.stdout

    text = (REPO / "pyproject.toml").read_text()
    assert 'esxtop-viz = "esxtop_visualizer.cli:main"' in text
