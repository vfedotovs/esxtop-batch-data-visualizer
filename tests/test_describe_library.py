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

    lib.vm_stats_report(str(csv_path), buffer, output_dir=str(tmp_path), color=False)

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


def test_vm_stats_report_returns_tables_and_writes_only_to_output_dir(tmp_path, monkeypatch):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    elsewhere = tmp_path / "cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    buffer = io.StringIO()

    tables = lib.vm_stats_report(str(FIXTURE), buffer, output_dir=str(out_dir), color=False)

    assert os.getcwd() == str(elsewhere)
    assert list(elsewhere.iterdir()) == []
    assert [t.counter for t in tables] == [
        "Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec",
        "MBytes Read/sec", "Reads/sec"]
    write = tables[1]
    assert [(r.column, r.name, r.average, r.maximum) for r in write.rows] == [
        (10, "VM0:scsi0:0", 10.375, 10.75), (11, "VM0:scsi0:1", 11.375, 11.75)]
    assert (out_dir / "col_10.data").read_text().splitlines()[0] == "11/01/2026 10:00:00: 10.0"
    assert "\x1b[" not in buffer.getvalue()
    assert "Found 5 VM VMDK stat categories." in buffer.getvalue()


def test_vm_stats_report_without_virtual_disks_fails(tmp_path):
    csv_path = tmp_path / "c.csv"
    csv_path.write_text('"(PDH-CSV 4.0)","\\\\h\\Memory\\Free"\n"11/01/2026 10:00:00","1"\n')

    with pytest.raises(lib.DescribeError, match="no virtual machines found"):
        lib.vm_stats_report(str(csv_path), io.StringIO(), output_dir=str(tmp_path))


def test_pdisk_report_tables(tmp_path):
    csv_path = edge_case_capture(tmp_path / "edge.csv")
    buffer = io.StringIO()

    tables = lib.pdisk_report(str(csv_path), buffer, output_dir=str(tmp_path), color=False)

    assert [r.name for r in tables["Read"]] == ["naa.6005A", "naa.6005B"]
    # Four rows, but the repeated 10:00:02 timestamp keeps only its later
    # value and the short final row has no cell for these columns.
    assert [(r.samples, r.average) for r in tables["Read"]] == [(2, 0.0), (2, 4.0)]
    assert "Physical Disk Analysis Complete!" in buffer.getvalue()
    assert (tmp_path / "pdisk_avg_driver_ms_read__all_col_ids").exists()


def test_pdisk_report_without_devices_fails(tmp_path):
    with pytest.raises(lib.DescribeError, match="no physical disk SCSI devices"):
        lib.pdisk_report(str(_vmdk_only(tmp_path)), io.StringIO(), output_dir=str(tmp_path))


def _vmdk_only(tmp_path):
    path = tmp_path / "v.csv"
    path.write_text('"(PDH-CSV 4.0)","\\\\h\\Virtual Disk(a:scsi0:0)\\Average MilliSec/Write"\n'
                    '"11/01/2026 10:00:00","1"\n')
    return path


def test_describe_report_non_interactive(tmp_path):
    buffer = io.StringIO()

    lib.describe_report(str(FIXTURE), buffer, output_dir=str(tmp_path), color=False,
                        answer=lambda _prompt: "y")

    text = buffer.getvalue()
    assert "Continuing with script..." in text
    assert "VMDK: VM0:scsi0:0  File: col_10.data  Average: 10.3750  Max: 10.7500" in text
    assert "VMDK: VM0:scsi0:1  File: col_5.data  Average: 5.3750  Max: 5.7500" in text
    assert (tmp_path / "vdisk_avg_ms_write__all_col_ids").read_text().count("\n") == 2


def test_describe_report_stops_when_declined(tmp_path):
    buffer = io.StringIO()

    with pytest.raises(lib.DescribeError) as raised:
        lib.describe_report(str(FIXTURE), buffer, output_dir=str(tmp_path),
                            answer=lambda _prompt: "n\n")

    assert raised.value.message == ""
    assert buffer.getvalue().rstrip().endswith("Exiting.")
    assert not list(tmp_path.glob("col_*.data"))


def test_run_report_returns_partial_output_and_error(tmp_path):
    result = lib.run_report("describe-pdisk", str(FIXTURE), str(tmp_path))

    assert result.success is False
    assert "Average Driver MilliSec/Write" in result.error
    assert "PHYSICAL DISK READ LATENCY" in result.output
    assert strip_ansi(result.output) == result.output


def test_vm_stats_skip_missing_and_repeated_samples(tmp_path):
    csv_path = edge_case_capture(tmp_path / "edge.csv")

    tables = {t.counter: t for t in
              lib.vm_stats_report(str(csv_path), io.StringIO(), output_dir=str(tmp_path))}

    rows = {r.name: r for r in tables["Average MilliSec/Read"].rows}
    # -3, then -1 replaced by -2 at the repeated timestamp, then no cell.
    assert (rows["V\u00e9-\u00fc:scsi1:0"].samples, rows["V\u00e9-\u00fc:scsi1:0"].average) == (2, -2.5)
    # "", "x", "" and a missing cell: no numeric samples at all.
    assert rows["VMa:scsi0:0"].average is None
