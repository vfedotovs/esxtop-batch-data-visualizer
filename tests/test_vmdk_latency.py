"""Per-VM, per-VMDK read and write latency charts and stats (#50 / PM-3.2)."""

import io
from pathlib import Path

import pytest

import esxtop_visualizer.extractor as extractor_module
from esxtop_visualizer.cli import main
from esxtop_visualizer.load import CaptureLoad
from esxtop_visualizer.vmdk_latency import (
    LATENCY_COUNTERS,
    READ_COUNTER,
    WRITE_COUNTER,
    latency_categories,
    write_vmdk_latency_coverage,
)
from tests.describe_fixtures import synthetic_capture

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"
PNG = b"\x89PNG\r\n\x1a\n"
HOST = "esx01.example.com"


def _two_vmdk_capture(path, *, write_on_second=True, rows=6):
    """One VM, two VMDKs, with both latency directions (or write missing on disk 1)."""
    counters = ["Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec"]
    cols = ['"(PDH-CSV 4.0) (UTC)(0)"']
    for disk in (0, 1):
        for counter in counters:
            if disk == 1 and counter == WRITE_COUNTER and not write_on_second:
                continue
            cols.append(f'"\\\\{HOST}\\Virtual Disk(web01:scsi0:{disk})\\{counter}"')
    # A physical-disk latency column must not be treated as a VMDK.
    cols.append(f'"\\\\{HOST}\\Physical Disk SCSI Device(naa.6005)\\Average Driver MilliSec/Read"')
    lines = [",".join(cols)]
    for i in range(rows):
        stamp = f'"11/01/2026 10:00:{i:02d}"'
        values = [f'"{(i + 1) * (j + 1) * 0.25:.2f}"' for j in range(len(cols) - 1)]
        lines.append(",".join([stamp] + values))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _pairs(run_dir, vm, vmdk):
    folder = run_dir / vm / vmdk.replace(":", "_")
    found = {}
    for direction, counter in (("read", READ_COUNTER), ("write", WRITE_COUNTER)):
        stem = "Average_MilliSec_" + direction.capitalize()
        found[direction] = (folder / f"{stem}.png", folder / f"{stem}.txt", counter)
    return found


def test_two_vmdk_fixture_writes_both_directions_for_each_disk(tmp_path):
    csv_path = _two_vmdk_capture(tmp_path / "two.csv")
    run_dir = tmp_path / "run"
    out = io.StringIO()

    coverage = write_vmdk_latency_coverage(str(csv_path), str(run_dir), out)

    assert coverage.missing == []
    written = {(item.instance, item.counter) for item in coverage.written}
    for disk in ("scsi0:0", "scsi0:1"):
        for counter in LATENCY_COUNTERS:
            assert ("web01:" + disk, counter) in written
    assert {item.counter for item in coverage.written} == set(LATENCY_COUNTERS)

    for vmdk in ("scsi0:0", "scsi0:1"):
        for _direction, (png, txt, counter) in _pairs(run_dir, "web01", vmdk).items():
            assert png.read_bytes().startswith(PNG) and png.stat().st_size > 1000
            text = txt.read_text()
            assert f"Category: {counter}" in text
            assert f"Instance: web01:{vmdk}" in text
            assert "Min:" in text and "Avg:" in text and "Max:" in text
            assert "n/a" not in text
    # Paths make the VM, VMDK and counter obvious.
    relative = sorted(
        p.relative_to(run_dir).as_posix()
        for p in run_dir.rglob("*")
        if p.is_file() and p.name != "index.txt"
    )
    assert relative == [
        "web01/scsi0_0/Average_MilliSec_Read.png",
        "web01/scsi0_0/Average_MilliSec_Read.txt",
        "web01/scsi0_0/Average_MilliSec_Write.png",
        "web01/scsi0_0/Average_MilliSec_Write.txt",
        "web01/scsi0_1/Average_MilliSec_Read.png",
        "web01/scsi0_1/Average_MilliSec_Read.txt",
        "web01/scsi0_1/Average_MilliSec_Write.png",
        "web01/scsi0_1/Average_MilliSec_Write.txt",
    ]
    index = (run_dir / "index.txt").read_text()
    assert "web01/scsi0_0/Average_MilliSec_Read.png" in index
    assert "Wrote 4 read/write latency charts and 4 stats files" in out.getvalue()


def test_all_command_emits_latency_charts_for_the_quickstart_two_vmdk_fixture(
        tmp_path, capsys):
    run_dir = tmp_path / "run"

    rc = main(["all", str(FIXTURE), str(run_dir), "--no-color"])

    captured = capsys.readouterr()
    # quickstart has no write-side physical-disk counter, so `all` is non-zero,
    # but the VMDK latency coverage must still be written.
    assert rc == 1
    for vmdk in ("scsi0:0", "scsi0:1"):
        for _direction, (png, txt, counter) in _pairs(run_dir, "VM0", vmdk).items():
            assert png.read_bytes().startswith(PNG) and png.stat().st_size > 1000
            assert f"Category: {counter}" in txt.read_text()
            assert f"Instance: VM0:{vmdk}" in txt.read_text()
    assert "Read/write latency: 2 VMDK instances, 0 missing a direction." in captured.out


def test_missing_write_on_one_vmdk_is_reported_explicitly(tmp_path):
    csv_path = _two_vmdk_capture(tmp_path / "partial.csv", write_on_second=False)
    out, err = io.StringIO(), io.StringIO()

    coverage = write_vmdk_latency_coverage(
        str(csv_path), str(tmp_path / "run"), out, err)

    assert [(m.instance, m.counter) for m in coverage.missing] == [
        ("web01:scsi0:1", WRITE_COUNTER)]
    assert (tmp_path / "run" / "web01" / "scsi0_1" / "Average_MilliSec_Read.png").exists()
    assert not (tmp_path / "run" / "web01" / "scsi0_1" / "Average_MilliSec_Write.png").exists()
    assert not (tmp_path / "run" / "web01" / "scsi0_1" / "Average_MilliSec_Write.txt").exists()
    assert "web01:scsi0:1: Average MilliSec/Write" in err.getvalue()
    # Physical-disk driver latency is not claimed as a VMDK output.
    assert not (tmp_path / "run" / "devices").exists()
    assert all(item.vm == "web01" for item in coverage.written)


def test_rollup_goes_under_rollup_and_vmdks_stay_per_disk(tmp_path):
    capture = synthetic_capture(tmp_path / "c.csv", vms=1, rows=8)
    run_dir = tmp_path / "run"

    coverage = write_vmdk_latency_coverage(str(capture), str(run_dir), io.StringIO())

    vmdk_items = [item for item in coverage.written if item.vmdk]
    rollups = [item for item in coverage.written if not item.vmdk]
    assert {item.vmdk for item in vmdk_items} == {"scsi0:0", "scsi0:1", "scsi0:2"}
    assert all(item.counter in LATENCY_COUNTERS for item in coverage.written)
    assert (run_dir / "VM0" / "scsi0_0" / "Average_MilliSec_Read.png").exists()
    assert (run_dir / "VM0" / "rollup" / "Average_MilliSec_Write.png").exists()
    assert all(item.stats_path.startswith("VM0/rollup/") for item in rollups)


def test_empty_series_writes_stats_but_no_empty_chart(tmp_path):
    head = (
        '"(PDH-CSV 4.0) (UTC)(0)",'
        f'"\\\\{HOST}\\Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Read",'
        f'"\\\\{HOST}\\Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write"'
    )
    rows = [f'"11/01/2026 10:00:0{i}","",""' for i in range(3)]
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("\n".join([head] + rows) + "\n")
    run_dir = tmp_path / "run"

    coverage = write_vmdk_latency_coverage(str(csv_path), str(run_dir), io.StringIO())

    assert len(coverage.written) == 2
    assert all(item.chart_path is None and item.samples == 0 for item in coverage.written)
    assert (run_dir / "VM0" / "scsi0_0" / "Average_MilliSec_Read.txt").read_text().count("n/a") == 3
    assert list(run_dir.rglob("*.png")) == []


def test_capture_is_read_once_with_a_shared_load(tmp_path, monkeypatch):
    csv_path = _two_vmdk_capture(tmp_path / "c.csv")
    calls = []
    real = extractor_module.extract_multiple_columns
    monkeypatch.setattr(
        extractor_module, "extract_multiple_columns",
        lambda *a, **k: calls.append(a) or real(*a, **k),
    )
    load = CaptureLoad(str(csv_path))

    write_vmdk_latency_coverage(
        str(csv_path), str(tmp_path / "run"), io.StringIO(), load=load)

    assert len(calls) == 1
    assert load.passes == 1


def test_svg_format_and_size_and_ylabel(tmp_path):
    from esxtop_visualizer.visualizer import y_axis_label

    csv_path = _two_vmdk_capture(tmp_path / "c.csv")
    run_dir = tmp_path / "run"
    coverage = write_vmdk_latency_coverage(
        str(csv_path), str(run_dir), io.StringIO(), fmt="svg", size="8x4")

    svg = run_dir / coverage.written[0].chart_path
    text = svg.read_text(encoding="utf-8")
    assert "<svg" in text
    assert svg.as_posix().endswith(".svg")
    assert y_axis_label(counter=READ_COUNTER) in text or y_axis_label(counter=WRITE_COUNTER) in text
    assert 'width="576pt"' in text and 'height="288pt"' in text


def test_no_latency_counters_is_reported_and_writes_no_charts(tmp_path):
    head = (
        '"(PDH-CSV 4.0) (UTC)(0)",'
        f'"\\\\{HOST}\\Virtual Disk(VM0:scsi0:0)\\Commands/sec"'
    )
    rows = [f'"11/01/2026 10:00:0{i}","{i}.0"' for i in range(3)]
    csv_path = tmp_path / "iops-only.csv"
    csv_path.write_text("\n".join([head] + rows) + "\n")
    out = io.StringIO()

    coverage = write_vmdk_latency_coverage(str(csv_path), str(tmp_path / "run"), out)

    assert coverage.written == []
    assert "No Virtual Disk read/write latency counters" in out.getvalue()
    assert list((tmp_path / "run").rglob("*.png")) == []


def test_latency_categories_ignore_physical_disks_and_iops():
    cats = latency_categories(str(FIXTURE), include_rollups=True)
    assert {(c.vm, c.vmdk, c.counter) for c in cats} == {
        ("VM0", "scsi0:0", READ_COUNTER),
        ("VM0", "scsi0:0", WRITE_COUNTER),
        ("VM0", "scsi0:1", READ_COUNTER),
        ("VM0", "scsi0:1", WRITE_COUNTER),
    }


def test_bad_size_writes_nothing(tmp_path):
    from esxtop_visualizer import describe as lib

    csv_path = _two_vmdk_capture(tmp_path / "c.csv")
    with pytest.raises(lib.DescribeError, match="WIDTHxHEIGHT"):
        write_vmdk_latency_coverage(
            str(csv_path), str(tmp_path / "run"), io.StringIO(), size="nonsense")
    assert not (tmp_path / "run").exists()
