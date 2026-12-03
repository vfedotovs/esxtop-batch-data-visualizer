"""VMDK read/write commands/s (IOPS) coverage (issue #51)."""

import io
from pathlib import Path

import pytest

from esxtop_visualizer import describe as lib
from esxtop_visualizer.category import category_report
from esxtop_visualizer.cli import main
from esxtop_visualizer.iops import (
    EXPECTED_IOPS_COUNTERS,
    canonical_iops_name,
    iops_coverage,
    iops_report,
    is_iops_counter,
)
from tests.support.csv_builders import NOISE_COLUMNS, vmdk_column_tails, write_csv

PNG = b"\x89PNG\r\n\x1a\n"

LATENCY = ("Average MilliSec/Read", "Average MilliSec/Write")
IOPS = ("Commands/sec", "Reads/sec", "Writes/sec")
LAYOUT = {"web": ["scsi0:0", "scsi0:1"], "db": ["scsi0:0"]}


def _capture(path, counters, layout=LAYOUT, rows=5, extra=None):
    tails, _expected = vmdk_column_tails(layout, list(counters))
    tails = tails + list(extra or NOISE_COLUMNS)
    return write_csv(path, tails, rows=rows)


def _iops_run(csv_path, run_dir, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    result = iops_report(str(csv_path), out, err, run_dir=str(run_dir),
                         color=False, top=0, **kwargs)
    return result, out.getvalue(), err.getvalue()


@pytest.mark.parametrize(
    "name, canonical",
    [
        ("Commands/sec", "Commands/sec"),
        ("commands/sec", "Commands/sec"),
        ("Commands/s", "Commands/sec"),
        ("commands per second", "Commands/sec"),
        ("Number of Commands/sec", "Commands/sec"),
        ("IOPS", "Commands/sec"),
        ("Reads/sec", "Reads/sec"),
        ("reads/sec", "Reads/sec"),
        ("Read Commands/sec", "Reads/sec"),
        ("reads per second", "Reads/sec"),
        ("Writes/sec", "Writes/sec"),
        ("Write Commands/sec", "Writes/sec"),
        ("write iops", "Writes/sec"),
    ],
)
def test_common_pdh_names_are_recognised(name, canonical):
    assert canonical_iops_name(name) == canonical
    assert is_iops_counter(name)


@pytest.mark.parametrize(
    "name",
    [
        "Average MilliSec/Read",
        "Average MilliSec/Write",
        "MBytes Read/sec",
        "MBytes Written/sec",
        "KB/sec",
        "KBps",
        "Read KBps",
        "Write KB/sec",
        "Average Outstanding IO",
        "% Ready",
        "",
    ],
)
def test_latency_and_throughput_are_not_iops(name):
    assert canonical_iops_name(name) is None
    assert not is_iops_counter(name)


def test_fixture_with_latency_and_iops_produces_both_families(tmp_path):
    csv_path = _capture(tmp_path / "both.csv", LATENCY + IOPS)
    run_dir = tmp_path / "run"

    stats_out = io.StringIO()
    lib.vm_stats_report(str(csv_path), stats_out, run_dir=str(run_dir), color=False)
    result, iops_out, _err = _iops_run(csv_path, run_dir)
    category_report(
        str(csv_path), "Average MilliSec/Read", io.StringIO(),
        output_dir=str(run_dir), color=False, lines=0,
    )

    assert result.coverage.missing == []
    assert "All expected IOPS counters are present" in iops_out
    for counter in IOPS:
        stem = counter.replace("/", "_")
        category_txt = run_dir / f"{stem}.txt"
        category_png = run_dir / f"{stem}.png"
        assert category_txt.is_file(), category_txt
        assert "MIN" in category_txt.read_text() or "Min:" in category_txt.read_text()
        assert category_png.read_bytes().startswith(PNG)
        assert category_png.stat().st_size > 500

    # Per VMDK, per VM IOPS files for both directions and total commands/s.
    for vm, disks in LAYOUT.items():
        for disk in disks:
            for counter in IOPS:
                stem = counter.replace("/", "_")
                base = run_dir / vm / disk.replace(":", "_") / stem
                assert base.with_suffix(".txt").is_file(), base
                png = base.with_suffix(".png")
                assert png.read_bytes().startswith(PNG), png
        for counter in IOPS:
            stem = counter.replace("/", "_")
            rollup = run_dir / vm / "rollup" / stem
            assert rollup.with_suffix(".txt").is_file(), rollup
            assert rollup.with_suffix(".png").read_bytes().startswith(PNG)

    # Latency family is also present from the same fixture: stats tables plus
    # a chart written for read latency (write-latency charts are issue #50).
    assert (run_dir / "Average_MilliSec_Read.txt").is_file()
    assert (run_dir / "Average_MilliSec_Write.txt").is_file()
    read_png = run_dir / "Average_MilliSec_Read.png"
    assert read_png.read_bytes().startswith(PNG)
    assert "Average MilliSec/Read" in stats_out.getvalue()
    assert "Commands/sec" in stats_out.getvalue()


def test_missing_iops_counters_are_reported_explicitly(tmp_path):
    csv_path = _capture(tmp_path / "latency_only.csv", LATENCY)
    run_dir = tmp_path / "run"
    result, out, _err = _iops_run(csv_path, run_dir)

    assert result.coverage.present == []
    assert result.coverage.missing == list(EXPECTED_IOPS_COUNTERS)
    assert result.chart_paths == []
    assert "Missing IOPS counters (not present in this capture): " \
           "Commands/sec, Reads/sec, Writes/sec" in out
    assert "No IOPS charts or stats written." in out
    assert list(run_dir.rglob("*.png")) == []


def test_partial_iops_reports_the_missing_counter(tmp_path):
    csv_path = _capture(tmp_path / "partial.csv", LATENCY + ("Commands/sec", "Reads/sec"))
    result, out, _err = _iops_run(csv_path, tmp_path / "run")

    assert set(result.coverage.present) == {"Commands/sec", "Reads/sec"}
    assert result.coverage.missing == ["Writes/sec"]
    assert "Missing IOPS counters (not present in this capture): Writes/sec" in out
    assert (tmp_path / "run" / "Commands_sec.png").is_file()
    assert (tmp_path / "run" / "Reads_sec.png").is_file()
    assert not (tmp_path / "run" / "Writes_sec.png").exists()


def test_iops_aliases_count_as_the_canonical_counter(tmp_path):
    csv_path = _capture(
        tmp_path / "aliases.csv",
        LATENCY + ("Read Commands/sec", "Write Commands/sec", "commands per second"),
        extra=[],
    )
    coverage = iops_coverage(str(csv_path))
    assert set(coverage.canonical.values()) == set(EXPECTED_IOPS_COUNTERS)
    assert coverage.missing == []
    result, out, _err = _iops_run(csv_path, tmp_path / "run")
    assert "All expected IOPS counters are present" in out
    assert (tmp_path / "run" / "Read_Commands_sec.png").is_file()
    assert (tmp_path / "run" / "Write_Commands_sec.png").is_file()
    assert (tmp_path / "run" / "commands_per_second.png").is_file()
    assert result.tables


def test_physical_disk_commands_are_not_treated_as_vmdk_iops(tmp_path):
    csv_path = write_csv(
        tmp_path / "pdisk.csv",
        [
            "Virtual Disk(web:scsi0:0)\\Average MilliSec/Read",
            "Physical Disk SCSI Device(naa.6005)\\Commands/sec",
            "Physical Disk SCSI Device(naa.6005)\\Reads/sec",
        ],
    )
    coverage = iops_coverage(str(csv_path))
    assert coverage.present == []
    assert coverage.missing == list(EXPECTED_IOPS_COUNTERS)


def test_iops_table_matches_the_stats_report(tmp_path):
    csv_path = _capture(tmp_path / "cap.csv", LATENCY + IOPS)
    result, iops_out, _err = _iops_run(csv_path, tmp_path / "iops")
    stats_out = io.StringIO()
    lib.vm_stats_report(str(csv_path), stats_out, run_dir=str(tmp_path / "stats"),
                        color=False)

    def block(text, counter):
        lines = text.splitlines()
        start = lines.index(counter)
        end = next(i for i in range(start + 2, len(lines)) if lines[i].endswith(" columns"))
        return lines[start:end + 1]

    for counter in IOPS:
        assert block(iops_out, counter) == block(stats_out.getvalue(), counter)
    assert len(result.tables) == 3


def test_cli_iops_writes_the_run_directory(tmp_path, capsys):
    csv_path = _capture(tmp_path / "cap.csv", LATENCY + IOPS)
    run_dir = tmp_path / "run"

    rc = main(["iops", str(csv_path), str(run_dir), "--no-color", "--top", "0"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "All expected IOPS counters are present" in out
    assert (run_dir / "Writes_sec.png").read_bytes().startswith(PNG)
    assert (run_dir / "web" / "scsi0_1" / "Reads_sec.png").is_file()
    assert (run_dir / "index.txt").is_file()
    assert "IOPS results written to" in out


def test_cli_iops_reports_missing_counters(tmp_path, capsys):
    csv_path = _capture(tmp_path / "latency.csv", LATENCY)
    rc = main(["iops", str(csv_path), str(tmp_path / "run"), "--no-color"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Missing IOPS counters (not present in this capture): " \
           "Commands/sec, Reads/sec, Writes/sec" in out
    assert "No IOPS charts or stats written." in out
