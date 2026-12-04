"""Read/write VMDK throughput coverage (issue #52)."""

import io
from pathlib import Path

import pytest

from esxtop_visualizer.cli import main
from esxtop_visualizer.throughput import (
    classify_throughput,
    coverage_from_counters,
    is_throughput_counter,
    missing_throughput_message,
    throughput_report,
)
from tests.support.csv_builders import write_csv
from tests.describe_fixtures import synthetic_capture

matplotlib = pytest.importorskip("matplotlib")
matplotlib.use("Agg", force=True)


@pytest.mark.parametrize(
    "name,direction",
    [
        ("MBytes Read/sec", "read"),
        ("MBytes Written/sec", "write"),
        ("KBytes Read/sec", "read"),
        ("KBytes Written/sec", "write"),
        ("KBps", None),
        ("KB/sec", None),
        ("KB/s", None),
        ("MBps", None),
        ("MB/sec", None),
        ("Read KBps", "read"),
        ("Write KBps", "write"),
        ("KBps Read", "read"),
        ("KBps Write", "write"),
        ("KB/sec Read", "read"),
        ("KB/sec Write", "write"),
        ("Read Throughput", "read"),
        ("Write Throughput", "write"),
        ("MBRead/sec", "read"),
        ("MBWritten/sec", "write"),
    ],
)
def test_common_pdh_names_are_recognised(name, direction):
    match = classify_throughput(name)
    assert match is not None
    assert match.name == name
    assert match.direction == direction
    assert is_throughput_counter(name)


@pytest.mark.parametrize(
    "name",
    [
        "Reads/sec",
        "Writes/sec",
        "Commands/sec",
        "Average MilliSec/Read",
        "Average MilliSec/Write",
        "Outstanding I/Os",
        "Average Outstanding IO",
        "Used",
        "%RDY",
    ],
)
def test_iops_and_latency_are_not_throughput(name):
    assert classify_throughput(name) is None
    assert not is_throughput_counter(name)


def test_missing_directions_are_reported_explicitly():
    coverage = coverage_from_counters(["Average MilliSec/Read", "Commands/sec"])
    assert coverage.present == []
    assert coverage.missing_directions == ["read", "write"]
    message = missing_throughput_message(coverage)
    assert "No read throughput counters" in message
    assert "No write throughput counters" in message
    assert "KBps" in message
    assert "KB/sec" in message
    assert "MBytes Read/sec" in message
    assert "MBytes Written/sec" in message

    only_read = coverage_from_counters(["MBytes Read/sec", "Reads/sec"])
    assert only_read.missing_directions == ["write"]
    write_note = missing_throughput_message(only_read)
    assert "No write throughput counters" in write_note
    assert "No read throughput counters" not in write_note

    both = coverage_from_counters(["Read KBps", "Write Throughput"])
    assert both.missing_directions == []
    assert missing_throughput_message(both) is None


def _vmdk_capture(path, counters, vms=("vmA", "vmB"), disks=("scsi0:0", "scsi0:1"), rows=4):
    tails = []
    for vm in vms:
        for disk in disks:
            for counter in counters:
                tails.append("Virtual Disk(%s:%s)\\%s" % (vm, disk, counter))
        tails.append("Virtual Disk(%s)\\Average MilliSec/Read" % vm)
    tails.append("Physical Disk SCSI Device(naa.60050000)\\Average Driver MilliSec/Read")
    return write_csv(path, tails, rows=rows)


def test_fixture_with_throughput_columns_writes_stats_and_charts(tmp_path):
    csv_path = _vmdk_capture(
        tmp_path / "with.csv",
        ["Average MilliSec/Read", "MBytes Read/sec", "MBytes Written/sec"],
    )
    run_dir = tmp_path / "run"
    out, err = io.StringIO(), io.StringIO()

    result = throughput_report(str(csv_path), out, err, run_dir=str(run_dir),
                               top=0, color=False)

    text = out.getvalue()
    assert "Throughput coverage" in text
    assert "MBytes Read/sec" in text and "MBytes Written/sec" in text
    assert "No read throughput" not in text
    assert "No write throughput" not in text
    assert result.coverage.missing_directions == []

    for counter, safe in (
        ("MBytes Read/sec", "MBytes_Read_sec"),
        ("MBytes Written/sec", "MBytes_Written_sec"),
    ):
        assert (run_dir / f"{safe}.txt").is_file()
        assert (run_dir / f"{safe}.png").stat().st_size > 0
        for vm, disk in (("vmA", "scsi0_0"), ("vmA", "scsi0_1"),
                         ("vmB", "scsi0_0"), ("vmB", "scsi0_1")):
            instance = run_dir / vm / disk
            assert (instance / f"{safe}.txt").is_file()
            assert (instance / f"{safe}.png").stat().st_size > 0
        # Latency is not a throughput counter; do not write its chart here.
        assert not (run_dir / "Average_MilliSec_Read.png").exists()


def test_alias_spellings_produce_outputs(tmp_path):
    csv_path = _vmdk_capture(
        tmp_path / "alias.csv",
        ["Read KBps", "Write Throughput", "KB/sec"],
        vms=("vm1",),
        disks=("scsi0:0",),
    )
    run_dir = tmp_path / "run"
    out = io.StringIO()
    result = throughput_report(str(csv_path), out, io.StringIO(),
                               run_dir=str(run_dir), top=0, color=False)

    text = out.getvalue()
    assert "Read KBps" in text and "Write Throughput" in text
    assert "KB/sec" in text  # recognised, direction unspecified
    assert result.coverage.missing_directions == []
    assert (run_dir / "Read_KBps.png").stat().st_size > 0
    assert (run_dir / "Write_Throughput.png").stat().st_size > 0
    assert (run_dir / "KB_sec.png").stat().st_size > 0
    assert (run_dir / "vm1" / "scsi0_0" / "Read_KBps.png").is_file()
    assert (run_dir / "vm1" / "scsi0_0" / "Write_Throughput.png").is_file()


def test_missing_throughput_in_a_latency_only_capture(tmp_path):
    csv_path = _vmdk_capture(
        tmp_path / "latency.csv",
        ["Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec"],
        vms=("vm1",),
        disks=("scsi0:0",),
    )
    run_dir = tmp_path / "run"
    out = io.StringIO()
    result = throughput_report(str(csv_path), out, io.StringIO(),
                               run_dir=str(run_dir), color=False)

    text = out.getvalue()
    assert "No read throughput counters in this capture" in text
    assert "No write throughput counters in this capture" in text
    assert "KBps" in text and "KB/sec" in text
    assert result.charts == []
    assert list(run_dir.rglob("*.png")) == []


def test_all_command_includes_throughput_charts(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("MPLBACKEND", "Agg")
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=5)
    run_dir = tmp_path / "run"

    assert main(["all", str(csv_path), str(run_dir), "--no-color", "--top", "0"]) == 0

    captured = capsys.readouterr()
    assert "Throughput coverage" in captured.out
    assert "MBytes Read/sec" in captured.out
    assert "MBytes Written/sec" in captured.out
    assert "No read throughput" not in captured.out
    assert "No write throughput" not in captured.out
    assert (run_dir / "MBytes_Read_sec.png").stat().st_size > 0
    assert (run_dir / "MBytes_Written_sec.png").stat().st_size > 0
    # Per VMDK, per VM (synthetic: VM0, three disks, plus category table).
    for disk in ("scsi0_0", "scsi0_1", "scsi0_2"):
        folder = run_dir / "VM0" / disk
        assert (folder / "MBytes_Read_sec.png").stat().st_size > 0
        assert (folder / "MBytes_Written_sec.txt").is_file()
    index = (run_dir / "index.txt").read_text()
    assert "MBytes_Read_sec.png" in index
    assert "MBytes_Written_sec.png" in index


def test_all_reports_missing_write_throughput(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("MPLBACKEND", "Agg")
    csv_path = _vmdk_capture(
        tmp_path / "read_only.csv",
        ["Average MilliSec/Read", "MBytes Read/sec"],
        vms=("vm1",),
        disks=("scsi0:0",),
    )
    run_dir = tmp_path / "run"
    # No pdisk write-latency counters, so `all` still exits 1 after the
    # pdisk report fails; throughput coverage must still be printed.
    rc = main(["all", str(csv_path), str(run_dir), "--no-color"])
    captured = capsys.readouterr()
    assert rc == 1
    assert "Throughput coverage" in captured.out
    assert "MBytes Read/sec" in captured.out
    assert "No write throughput counters in this capture" in captured.out
    assert "No read throughput counters" not in captured.out
    assert (run_dir / "MBytes_Read_sec.png").stat().st_size > 0
