"""Tests for the esxtop-viz CLI (describe / list / stats / chart / all)."""

import os
import re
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

    run_dir = tmp_path / "run"
    rc = main(["describe", str(FIXTURE), str(run_dir), "--yes", "--no-color"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "SCSI Read Latency Summary (Average MilliSec/Read)" in out
    assert out.endswith(f"\nResults written to {run_dir} (7 files)\n")
    assert (run_dir / "VM0" / "scsi0_0" / "Average_MilliSec_Read.txt").exists()
    assert not list(tmp_path.rglob("col_*"))


def test_describe_honours_esxtop_noninteractive(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ESXTOP_NONINTERACTIVE", "1")
    monkeypatch.setattr(sys, "stdin", None)

    assert main(["describe", str(FIXTURE), str(tmp_path / "run")]) == 0


def test_stats_scopes(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=5)

    assert main(["stats", str(csv_path), "run"]) == 0
    vm_out = capsys.readouterr().out
    assert main(["stats", str(csv_path), "run", "--scope", "pdisk"]) == 0
    pdisk_out = capsys.readouterr().out
    assert main(["all", str(csv_path), "run", "--no-charts"]) == 0
    all_out = capsys.readouterr().out

    assert "Found 7 VM VMDK stat categories." in vm_out
    assert "PHYSICAL DISK WRITE LATENCY" in pdisk_out and "SCOPE" not in pdisk_out
    # The index is rewritten at the end of each report, so the file counts in
    # the "Results written" lines grow; `all` then appends the VMDK coverage
    # notes (#50-#52) and the device tables (#53). The stats and pdisk bodies
    # are otherwise the same.
    results = re.compile(r"\nResults written to run \(\d+ files\)\n")
    assert results.sub("", vm_out) in results.sub("", all_out)
    assert results.sub("", pdisk_out) in results.sub("", all_out)
    assert "VMDK coverage (latency, IOPS, throughput)" in all_out
    assert "Throughput coverage" in all_out
    assert "MBytes Read/sec" in all_out and "MBytes Written/sec" in all_out


def test_all_shares_one_default_run_dir(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ESXTOP_RUN_DIR", raising=False)
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=5)

    assert main(["all", str(csv_path)]) == 0

    run_dirs = [p.name for p in tmp_path.iterdir() if p.is_dir()]
    assert len(run_dirs) == 1 and re.fullmatch(r"c_report_\d{8}-\d{6}", run_dirs[0])
    index = (tmp_path / run_dirs[0] / "index.txt").read_text()
    assert "Average_MilliSec_Write.txt" in index and "Average_Driver_MilliSec_Read.txt" in index


def test_top_and_esxtop_report_top(tmp_path, capsys, monkeypatch):
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=2, rows=5)

    assert main(["stats", str(csv_path), str(tmp_path / "one"), "--top", "1"]) == 0
    monkeypatch.setenv("ESXTOP_REPORT_TOP", "0")
    assert main(["stats", str(csv_path), str(tmp_path / "all")]) == 0

    def instance_files(run_dir):
        return [p for p in run_dir.rglob("*.txt") if p.parent != run_dir]

    # 7 categories: one file each with --top 1; every instance with 0.
    assert len(instance_files(tmp_path / "one")) == 7
    assert len(instance_files(tmp_path / "all")) > 7 * 2


def test_negative_top_is_a_usage_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as raised:
        main(["stats", str(FIXTURE), str(tmp_path / "run"), "--top", "-1"])

    assert raised.value.code == 2
    assert not (tmp_path / "run").exists()


def test_all_reports_both_and_fails_if_either_fails(tmp_path, capsys):
    rc = main(["all", str(FIXTURE), str(tmp_path / "run")])

    captured = capsys.readouterr()
    assert rc == 1
    assert "Found 5 VM VMDK stat categories." in captured.out
    assert "Average Driver MilliSec/Write" in captured.err


def test_list_columns_and_categories(capsys):
    assert main(["list", str(FIXTURE), "--pattern", "scsi0:1", "--limit", "1"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Column 5 RAW \\\\esx01.example.com\\Virtual Disk(VM0:scsi0:1)\\Average MilliSec/Read"]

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
