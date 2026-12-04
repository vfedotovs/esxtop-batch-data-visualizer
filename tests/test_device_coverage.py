"""Full text and chart coverage for naa.* devices (#53)."""

import io
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from esxtop_visualizer import describe as lib
from esxtop_visualizer import devices
from esxtop_visualizer.cli import main
from esxtop_visualizer.devices import (
    counter_family,
    device_report,
    discover_devices,
    is_covered_device,
)
from tests.describe_fixtures import HOST, synthetic_capture

PNG = b"\x89PNG\r\n\x1a\n"
LATENCY = ("Average Driver MilliSec/Read", "Average Driver MilliSec/Write",
           "Average Kernel MilliSec/Command")
IOPS = ("Commands/sec", "Reads/sec", "Writes/sec")
THROUGHPUT = ("MBytes Read/sec", "MBytes Written/sec")
NAA = ("naa.6005A", "naa.6005B", "naa.6005C")
#: Covered since #47 (default prefixes naa./eui./t10.); mpx.* stays skipped.
OTHERS = ("eui.0025B5", "t10.ATA_disk")
COVERED = tuple(sorted(NAA + OTHERS))


def _col(category, counter):
    return f'"\\\\{HOST}\\{category}\\{counter}"'


def device_capture(path, counters=LATENCY + IOPS + THROUGHPUT, others=("eui.0025B5",
                   "t10.ATA_disk", "mpx.vmhba32"), empty=(), rows=12):
    """naa devices x counters, plus other-prefix devices, a VMDK and a CPU column."""
    specs = [(f"Physical Disk SCSI Device({d})", c) for d in NAA for c in counters]
    specs += [(f"Physical Disk SCSI Device({d})", "Average Driver MilliSec/Read")
              for d in others]
    specs += [("Virtual Disk(VM0:scsi0:0)", "Commands/sec"),
              ("Physical Disk SCSI Device(naa.6005A)", "Queue Depth")]
    rng = random.Random(3)
    start = datetime(2026, 11, 1, 10, 0, 0)
    lines = [",".join(['"(PDH-CSV 4.0) (UTC)(0)"'] + [_col(c, k) for c, k in specs])]
    for row in range(rows):
        stamp = (start + timedelta(seconds=2 * row)).strftime("%m/%d/%Y %H:%M:%S")
        values = []
        for category, counter in specs:
            if counter in empty:
                values.append("")
            else:
                base = 1 + NAA.index(category[-10:-1]) * 5 if "naa" in category and \
                    category[-10:-1] in NAA else 1
                values.append(f"{base + rng.random():.3f}")
        lines.append(",".join([f'"{stamp}"'] + [f'"{v}"' for v in values]))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(path)


@pytest.fixture
def capture(tmp_path):
    return device_capture(tmp_path / "devices.csv")


def _run(capture, tmp_path, **kwargs):
    return device_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "run"),
                         color=False, **kwargs)


def test_prefix_and_family_rules():
    assert is_covered_device("naa.6005A") and is_covered_device("NAA.6005A")
    assert is_covered_device("eui.1") and is_covered_device("t10.NVMe____x")
    assert not any(is_covered_device(n) for n in ("mpx.v", "nvme0"))
    assert {counter_family(c) for c in LATENCY} == {"latency"}
    assert {counter_family(c) for c in IOPS} == {"iops"}
    assert {counter_family(c) for c in THROUGHPUT} == {"throughput"}
    assert counter_family("Queue Depth") is None


def test_discovery_covers_naa_and_reports_skipped(capture):
    inventory = discover_devices(str(capture))
    assert inventory.devices == list(COVERED)
    assert inventory.skipped == ["mpx.vmhba32"]
    assert [c.counter for c in inventory.counters] == sorted(LATENCY) + sorted(IOPS) \
        + sorted(THROUGHPUT)
    assert all(len(c.pairs) == (5 if c.counter == "Average Driver MilliSec/Read" else 3)
               for c in inventory.counters)
    assert all(d in COVERED for c in inventory.counters for _col_idx, d in c.pairs)


def test_every_device_gets_stats_and_chart_per_counter(capture, tmp_path):
    result = _run(capture, tmp_path, top=0)
    run = tmp_path / "run"
    counters = LATENCY + IOPS + THROUGHPUT
    assert sorted(r.counter for r in result.results) == sorted(counters)
    for device in NAA:
        for counter in counters:
            base = counter.replace(" ", "_").replace("/", "_")
            png = run / "devices" / device / f"{base}.png"
            txt = run / "devices" / device / f"{base}.txt"
            assert png.read_bytes().startswith(PNG), (device, counter)
            text = txt.read_text()
            assert f"Instance: {device}" in text and f"Category: {counter}" in text
    # eui./t10. devices carry one counter each (Average Driver MilliSec/Read).
    assert result.charts == len(counters) * (1 + len(NAA)) + len(OTHERS)


def test_cross_device_table_and_chart(capture, tmp_path):
    _run(capture, tmp_path)
    table = (tmp_path / "run" / "devices" / "Commands_sec.txt").read_text()
    assert table.startswith("Category: Commands/sec")
    assert all(d in table for d in NAA)
    assert "eui." not in table and "mpx." not in table
    assert (tmp_path / "run" / "devices" / "Commands_sec.png").read_bytes().startswith(PNG)


def test_iops_do_not_overwrite_vmdk_files(capture, tmp_path):
    _run(capture, tmp_path)
    assert not (tmp_path / "run" / "Commands_sec.txt").exists()
    assert not (tmp_path / "run" / "Commands_sec.png").exists()


def test_top_limits_per_device_files_but_table_lists_all(capture, tmp_path):
    _run(capture, tmp_path, top=1, lines=2)
    run = tmp_path / "run" / "devices"
    counter = "Average_Kernel_MilliSec_Command"
    per_device = [d for d in NAA if (run / d / f"{counter}.png").exists()]
    assert per_device == ["naa.6005C"]  # highest average
    assert (run / "naa.6005C" / f"{counter}.txt").exists()
    assert all(d in (run / f"{counter}.txt").read_text() for d in NAA)


def test_non_naa_devices_are_reported_not_claimed(capture, tmp_path):
    out = io.StringIO()
    device_report(str(capture), out, run_dir=str(tmp_path / "run"), color=False)
    text = out.getvalue()
    assert "Skipped 1 physical disk devices that are not naa.*/eui.*/t10.*" in text
    assert "ESXTOP_PDISK_PREFIXES" in text
    run = tmp_path / "run" / "devices"
    assert sorted(p.name for p in run.iterdir() if p.is_dir()) == list(COVERED)


def test_latency_files_match_the_pdisk_report(capture, tmp_path):
    lib.pdisk_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "old"),
                     top=0, color=False)
    _run(capture, tmp_path, top=0)
    for device in NAA:
        for counter in ("Average_Driver_MilliSec_Read", "Average_Driver_MilliSec_Write"):
            name = Path("devices") / device / f"{counter}.txt"
            assert (tmp_path / "run" / name).read_text() == (tmp_path / "old" / name).read_text()


def test_only_counters_present_are_produced(tmp_path):
    cap = device_capture(tmp_path / "lat.csv", counters=LATENCY[:2], others=())
    result = _run(cap, tmp_path)
    assert [r.family for r in result.results] == ["latency", "latency"]
    assert not list((tmp_path / "run" / "devices").glob("Commands*"))


def test_counter_without_samples_is_skipped_with_a_warning(tmp_path):
    cap = device_capture(tmp_path / "e.csv", empty=("Reads/sec",))
    err = io.StringIO()
    result = device_report(str(cap), io.StringIO(), err, run_dir=str(tmp_path / "run"),
                           color=False)
    assert "Reads/sec" not in [r.counter for r in result.results]
    assert "'Reads/sec' has no numeric samples on any device" in err.getvalue()
    assert not (tmp_path / "run" / "devices" / "Reads_sec.png").exists()


def test_svg_format_and_size(capture, tmp_path):
    _run(capture, tmp_path, fmt="svg", size="6x3", top=1)
    svg = tmp_path / "run" / "devices" / "naa.6005C" / "Commands_sec.svg"
    assert "<svg" in svg.read_text()[:400]


def test_no_naa_devices_is_an_error_and_writes_nothing(tmp_path):
    cap = synthetic_capture(tmp_path / "vm.csv", vms=1, rows=5)
    text = cap.read_text().replace("naa.", "mpx.")
    cap.write_text(text)
    with pytest.raises(lib.DescribeError, match=r"no physical disk devices \(naa"):
        _run(cap, tmp_path)
    assert not (tmp_path / "run").exists()


def test_no_in_scope_counters_is_an_error(tmp_path):
    cap = device_capture(tmp_path / "q.csv", counters=("Queue Depth",), others=())
    with pytest.raises(lib.DescribeError, match="no latency, IOPS or throughput"):
        _run(cap, tmp_path)
    assert not (tmp_path / "run").exists()


def test_reads_each_counter_set_in_one_pass(capture, tmp_path):
    load = lib.CaptureLoad(str(capture))
    device_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "run"),
                  color=False, load=load)
    assert load.passes == 1


def test_bad_arguments(capture, tmp_path):
    with pytest.raises(lib.DescribeError, match="chart lines"):
        _run(capture, tmp_path, lines=-1)
    with pytest.raises(lib.DescribeError):
        _run(capture, tmp_path, size="nonsense")


def test_cli_devices_command(capture, tmp_path, capsys):
    run = tmp_path / "cli"
    rc = main(["devices", str(capture), str(run), "--top", "2", "--no-color"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Physical Disk Device Coverage (naa.*/eui.*/t10.*)" in out
    assert (run / "devices" / "naa.6005C" / "MBytes_Read_sec.png").exists()
    assert "devices/" in (run / "index.txt").read_text()


def test_cli_devices_without_naa_exits_1(tmp_path, capsys):
    cap = tmp_path / "vm.csv"
    synthetic_capture(cap, vms=1, rows=4)
    cap.write_text(cap.read_text().replace("naa.", "mpx."))
    assert main(["devices", str(cap), str(tmp_path / "r"), "--no-color"]) == 1
    assert "no physical disk devices" in capsys.readouterr().err


def test_default_prefixes_follow_the_pdisk_report(monkeypatch):
    # One rule for the pdisk tables (#47) and device coverage (#53).
    assert devices.device_prefixes() == lib.DEFAULT_PDISK_PREFIXES == ("naa.", "eui.", "t10.")
    monkeypatch.setenv(lib.PDISK_PREFIXES_ENV, "naa.")
    assert devices.device_prefixes() == ("naa.",)
    assert not is_covered_device("eui.1")


def test_nvme_device_category_is_covered(tmp_path):
    cap = device_capture(tmp_path / "n.csv", others=())
    cap.write_text(cap.read_text().replace(
        "Physical Disk SCSI Device(naa.6005A)", "Physical Disk NVMe Device(t10.NVMe____A)"))
    inventory = discover_devices(str(cap))
    assert "t10.NVMe____A" in inventory.devices
