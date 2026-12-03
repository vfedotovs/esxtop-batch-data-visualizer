"""Unit tests for esxtop_visualizer.describe, with no bash involved."""

import io
import os
from pathlib import Path

import pytest

from esxtop_visualizer import describe as lib
from tests.describe_fixtures import edge_case_capture, strip_ansi, synthetic_capture

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "quickstart.csv"


@pytest.mark.parametrize("fmt,first,last", [
    ("us", "11/01/2026 10:00:00", "11/01/2026 10:01:18"),
    ("ms", "11/01/2026 10:00:00.123", "11/01/2026 10:01:18.123"),
    ("iso", "2026-11-01T10:00:00Z", "2026-11-01T10:01:18Z"),
])
def test_overview_comes_from_capture_overview(tmp_path, fmt, first, last):
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, timestamps=fmt)
    buffer = io.StringIO()

    lib.vm_stats_report(str(csv_path), buffer, run_dir=str(tmp_path / "run"), color=False)

    text = buffer.getvalue()
    assert "  Hostname           : esx01.example.com\n" in text
    assert "  Data points        : 40\n" in text
    assert f"  First timestamp    : {first}\n" in text
    assert f"  Last timestamp     : {last}\n" in text
    assert "  Duration           : 78 seconds (1m 18s)\n" in text


def test_overview_without_timestamps_fails(tmp_path):
    csv_path = tmp_path / "c.csv"
    csv_path.write_text('"(PDH-CSV 4.0)","\\\\h\\Virtual Disk(a)\\x"\n"yesterday","1"\n')

    with pytest.raises(lib.DescribeError, match="No data points found"):
        lib.read_overview(str(csv_path))


def test_overview_treats_an_impossible_date_as_no_timestamp(tmp_path):
    csv_path = tmp_path / "c.csv"
    csv_path.write_text('"(PDH-CSV 4.0)","\\\\h\\Virtual Disk(a)\\x"\n"13/01/2026 10:00:00","1"\n')

    with pytest.raises(lib.DescribeError, match="No data points found"):
        lib.read_overview(str(csv_path))


def test_virtual_disk_instances_split_vms_and_vmdks():
    vms, vmdks = lib.virtual_disk_instances(str(FIXTURE))

    assert vms == []
    assert vmdks == ["VirtualDisk(VM0:scsi0:0)", "VirtualDisk(VM0:scsi0:1)",
                     "VirtualDisk(VM0:scsi0:0)", "VirtualDisk(VM0:scsi0:1)"]


@pytest.mark.parametrize("path,message", [
    ("", "is required"), ("/does/not/exist.csv", "is required"),
])
def test_check_input_file_messages(path, message):
    with pytest.raises(lib.DescribeError, match=message):
        lib.check_input_file(path)


def test_check_input_file_rejects_empty(tmp_path):
    empty = tmp_path / "e.csv"
    empty.write_text("")
    with pytest.raises(lib.DescribeError, match="is empty"):
        lib.check_input_file(str(empty))


def test_sort_rows_matches_gnu_sort_semantics():
    rows = ["2.5\tb", "inf\tz", "-1\tn/a", "2.5\ta", "10\tc"]

    assert lib._sort_rows(rows, descending=True) == ["10\tc", "2.5\ta", "2.5\tb", "inf\tz", "-1\tn/a"]
    assert lib._sort_rows(rows, descending=False) == ["-1\tn/a", "inf\tz", "2.5\ta", "2.5\tb", "10\tc"]


def test_pad_counts_bytes_like_bash_printf():
    assert lib._pad("V\u00e9", 5, True) == "V\u00e9  "
    assert lib._pad("7", 4, False) == "   7"


def test_vm_stats_report_returns_tables_and_writes_only_to_run_dir(tmp_path, monkeypatch):
    out_dir = tmp_path / "out"
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    buffer = io.StringIO()

    tables = lib.vm_stats_report(str(FIXTURE), buffer, run_dir=str(out_dir), color=False)

    assert os.getcwd() == str(elsewhere)
    assert list(elsewhere.iterdir()) == []
    assert [t.counter for t in tables] == [
        "Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec",
        "MBytes Read/sec", "Reads/sec"]
    write = tables[1]
    assert [(r.column, r.name, r.average, r.maximum) for r in write.rows] == [
        (10, "VM0:scsi0:0", 10.375, 10.75), (11, "VM0:scsi0:1", 11.375, 11.75)]
    assert (out_dir / "VM0" / "scsi0_0" / "Average_MilliSec_Write.txt").read_text() == (
        "Category: Average MilliSec/Write\nInstance: VM0:scsi0:0\nColumn: 10\n"
        "Min: 10.0000\nAvg: 10.3750\nMax: 10.7500\nSamples: 4\n")
    assert not list(out_dir.rglob("col_*"))
    assert buffer.getvalue().endswith(f"\nResults written to {out_dir} (14 files)\n")
    assert "\x1b[" not in buffer.getvalue()
    assert "Found 5 VM VMDK stat categories." in buffer.getvalue()


def test_vm_stats_report_without_virtual_disks_fails(tmp_path):
    csv_path = tmp_path / "c.csv"
    csv_path.write_text('"(PDH-CSV 4.0)","\\\\h\\Memory\\Free"\n"11/01/2026 10:00:00","1"\n')

    with pytest.raises(lib.DescribeError, match="no virtual machines found"):
        lib.vm_stats_report(str(csv_path), io.StringIO(), run_dir=str(tmp_path / "run"))
    assert not (tmp_path / "run").exists()


def test_pdisk_report_tables(tmp_path):
    csv_path = edge_case_capture(tmp_path / "edge.csv")
    buffer = io.StringIO()

    tables = lib.pdisk_report(str(csv_path), buffer, run_dir=str(tmp_path / "run"), color=False)

    assert [r.name for r in tables["Read"]] == ["naa.6005A", "naa.6005B"]
    # Four rows, but the repeated 10:00:02 timestamp keeps only its later
    # value and the short final row has no cell for these columns.
    assert [(r.samples, r.average) for r in tables["Read"]] == [(2, 0.0), (2, 4.0)]
    assert "Physical Disk Analysis Complete!" in buffer.getvalue()
    assert (tmp_path / "run" / "devices" / "naa.6005B" / "Average_Driver_MilliSec_Read.txt").exists()
    assert (tmp_path / "run" / "Average_Driver_MilliSec_Write.txt").exists()


def test_pdisk_report_without_devices_fails(tmp_path):
    with pytest.raises(lib.DescribeError, match="no physical disk SCSI devices"):
        lib.pdisk_report(str(_vmdk_only(tmp_path)), io.StringIO(), run_dir=str(tmp_path / "run"))
    assert not (tmp_path / "run").exists()


def _vmdk_only(tmp_path):
    path = tmp_path / "v.csv"
    path.write_text('"(PDH-CSV 4.0)","\\\\h\\Virtual Disk(a:scsi0:0)\\Average MilliSec/Write"\n'
                    '"11/01/2026 10:00:00","1"\n')
    return path


def test_describe_report_non_interactive(tmp_path):
    buffer = io.StringIO()

    lib.describe_report(str(FIXTURE), buffer, run_dir=str(tmp_path / "run"), color=False,
                        answer=lambda _prompt: "y")

    text = buffer.getvalue()
    assert "Continuing with script..." in text
    assert "VMDK: VM0:scsi0:0  Column: 10  Average: 10.3750  Max: 10.7500" in text
    assert "VMDK: VM0:scsi0:1  Column: 5  Average: 5.3750  Max: 5.7500" in text
    assert "Summarised 2 columns (no per-column files written)." in text
    category = (tmp_path / "run" / "Average_MilliSec_Write.txt").read_text().splitlines()
    assert [line.split()[0] for line in category[2:]] == ["VM0:scsi0:1", "VM0:scsi0:0"]
    assert not list(tmp_path.rglob("col_*"))


def test_describe_report_stops_when_declined(tmp_path):
    buffer = io.StringIO()

    with pytest.raises(lib.DescribeError) as raised:
        lib.describe_report(str(FIXTURE), buffer, run_dir=str(tmp_path / "run"),
                            answer=lambda _prompt: "n\n")

    assert raised.value.message == ""
    assert buffer.getvalue().rstrip().endswith("Exiting.")
    assert not (tmp_path / "run").exists()


def test_describe_lists_columns_without_samples_last(tmp_path):
    csv_path = edge_case_capture(tmp_path / "edge.csv")
    buffer = io.StringIO()

    lib.describe_report(str(csv_path), buffer, run_dir=str(tmp_path / "run"), color=False,
                        answer=lambda _prompt: "y")

    lines = [line for line in buffer.getvalue().splitlines()
             if line.startswith(("VMDK: ", "Warning: no numeric"))]
    first_missing = next(i for i, line in enumerate(lines) if "Average: n/a" in line)
    assert all("Average: n/a" in line or line.startswith("Warning:")
               for line in lines[first_missing:])


def test_run_dir_defaults(tmp_path, monkeypatch):
    from datetime import datetime

    now = datetime(2026, 12, 3, 21, 5, 9)
    assert lib.default_run_dir("/data/cap.v2.csv", now) == "cap.v2_report_20261203-210509"
    assert lib.default_run_dir("capture", now) == "capture_report_20261203-210509"
    monkeypatch.setenv("ESXTOP_RUN_DIR", "from-env")
    assert lib.resolve_run_dir("c.csv") == "from-env"
    assert lib.resolve_run_dir("c.csv", "given") == "given"
    monkeypatch.setenv("ESXTOP_REPORT_TOP", "3")
    assert lib.resolve_top() == 3 and lib.resolve_top(0) == 0
    monkeypatch.setenv("ESXTOP_REPORT_TOP", "x")
    with pytest.raises(lib.DescribeError, match="whole number"):
        lib.resolve_top()


def test_run_report_returns_partial_output_and_error(tmp_path):
    result = lib.run_report("describe-pdisk", str(FIXTURE), str(tmp_path / "run"))

    assert result.success is False
    assert "Average Driver MilliSec/Write" in result.error
    assert "PHYSICAL DISK READ LATENCY" in result.output
    assert strip_ansi(result.output) == result.output


def test_vm_stats_skip_missing_and_repeated_samples(tmp_path):
    csv_path = edge_case_capture(tmp_path / "edge.csv")

    tables = {t.counter: t for t in
              lib.vm_stats_report(str(csv_path), io.StringIO(), run_dir=str(tmp_path / "run"))}

    rows = {r.name: r for r in tables["Average MilliSec/Read"].rows}
    # -3, then -1 replaced by -2 at the repeated timestamp, then no cell.
    assert (rows["V\u00e9-\u00fc:scsi1:0"].samples, rows["V\u00e9-\u00fc:scsi1:0"].average) == (2, -2.5)
    # "", "x", "" and a missing cell: no numeric samples at all.
    assert rows["VMa:scsi0:0"].average is None
