"""The full run: stats and a chart for every VMDK category of every VM (#49)."""

import io
import re
import subprocess
from pathlib import Path

import pytest

import esxtop_visualizer.fullrun as fullrun
from esxtop_visualizer.cli import main
from esxtop_visualizer.fullrun import Outcome, render_full_run
from esxtop_visualizer.report import safe_component
from tests.describe_fixtures import VMDK_COUNTERS, synthetic_capture

REPO = Path(__file__).resolve().parent.parent
PNG = b"\x89PNG\r\n\x1a\n"
NO_PDISK = Path(REPO / "tests" / "fixtures" / "quickstart.csv")


@pytest.fixture(autouse=True)
def _in_process(monkeypatch):
    # Monkeypatched renderers only apply in-process; the pool has its own test.
    monkeypatch.setenv("ESXTOP_CHART_WORKERS", "1")


@pytest.fixture
def capture(tmp_path):
    # 2 VMs x (3 disks + rollup) x 7 counters (the rollup has only 2 of them).
    return synthetic_capture(tmp_path / "capture.csv", vms=2, rows=30)


def _vmdk_pngs(run):
    """Charts outside devices/ (the synthetic capture also has naa.* devices, #53)."""
    return [p for p in run.rglob("*.png") if p.relative_to(run).parts[0] != "devices"]


def _all(capture, run_dir, *extra):
    return main(["all", str(capture), str(run_dir), "--no-color", *extra])


def test_every_category_of_every_vm_gets_stats_and_chart(capture, tmp_path, capsys):
    run = tmp_path / "run"

    assert _all(capture, run) == 0

    out = capsys.readouterr().out
    for counter in VMDK_COUNTERS:
        base = safe_component(counter)
        assert (run / f"{base}.txt").is_file()
        assert (run / f"{base}.png").read_bytes().startswith(PNG)
        for vm in ("VM0", "VM1"):
            for disk in range(3):
                for ext in ("txt", "png"):
                    assert (run / vm / f"scsi0_{disk}" / f"{base}.{ext}").is_file()
    for vm in ("VM0", "VM1"):
        for counter in ("Average MilliSec/Read", "Average MilliSec/Write"):
            base = safe_component(counter)
            assert (run / vm / "rollup" / f"{base}.png").is_file()
    # 7 category charts + 2 VMs x 3 disks x 7 + 2 rollups x 2 instance charts.
    assert len(_vmdk_pngs(run)) == 7 + 42 + 4
    devices = list((run / "devices").rglob("*.png"))
    assert devices and all(p.read_bytes().startswith(PNG) for p in devices)
    assert f"Charts written: {53 + len(devices)}" in out
    index = (run / "index.txt").read_text()
    assert "Average_MilliSec_Write.png" in index and "VM0/scsi0_0/Reads_sec.png" in index


def test_charts_use_the_per_run_layout_and_no_stray_files(capture, tmp_path):
    run = tmp_path / "run"
    _all(capture, run)

    assert not list(tmp_path.rglob("col_*"))
    # .md: the Markdown summary index (#54).
    assert {p.suffix for p in run.rglob("*") if p.is_file()} == {".txt", ".png", ".md"}
    assert not list(tmp_path.glob("*.png"))


def test_top_limits_instance_charts(capture, tmp_path):
    assert _all(capture, tmp_path / "run", "--top", "1") == 0

    run = tmp_path / "run"
    instance = [p for p in _vmdk_pngs(run) if p.parent != run]
    assert len(instance) == 7


def test_svg_format_and_size(capture, tmp_path):
    run = tmp_path / "run"
    assert _all(capture, run, "--top", "1", "--format", "svg", "--size", "6x3") == 0

    assert not list(run.rglob("*.png"))
    svg = (run / "Reads_sec.svg").read_text()
    assert "<svg" in svg


def test_no_charts_is_text_only(capture, tmp_path):
    assert _all(capture, tmp_path / "run", "--no-charts") == 0
    assert not list((tmp_path / "run").rglob("*.png"))


def test_lines_caps_the_category_chart(capture, tmp_path, monkeypatch):
    seen = []
    from esxtop_visualizer import category

    real = category._plot
    monkeypatch.setattr(category, "_plot", lambda p, c, rows, *a, **k: (
        seen.append(len(rows)), real(p, c, rows, *a, **k)))

    assert _all(capture, tmp_path / "run", "--top", "1", "--lines", "2") == 0
    assert seen and max(seen) == 2


def test_one_failing_category_is_skipped_summarised_and_exits_non_zero(
        capture, tmp_path, capsys, monkeypatch):
    from esxtop_visualizer import category

    real = category._plot

    def flaky(path, counter, *args, **kwargs):
        if counter == "Reads/sec":
            raise RuntimeError("renderer exploded")
        return real(path, counter, *args, **kwargs)

    monkeypatch.setattr(category, "_plot", flaky)
    run = tmp_path / "run"

    rc = _all(capture, run)

    captured = capsys.readouterr()
    assert rc == 1
    assert "Failure summary: 1 failure was skipped:" in captured.err
    assert "Reads/sec [render]: renderer exploded" in captured.err
    # The failed category chart is absent (no empty file); everything else ran.
    assert not (run / "Reads_sec.png").exists()
    assert (run / "Writes_sec.png").exists()
    assert (run / "VM0" / "scsi0_0" / "Reads_sec.png").exists()
    assert len(_vmdk_pngs(run)) == 52
    assert (run / "index.txt").is_file()


def test_extraction_failure_skips_the_category(capture, tmp_path, capsys, monkeypatch):
    from esxtop_visualizer.load import CaptureLoad

    real = CaptureLoad.get

    run = tmp_path / "run"
    jobs = fullrun.vmdk_jobs(str(capture))
    bad = next(j for j in jobs if j.category == "Commands/sec")
    bad_columns = {c for c, _ in bad.pairs}

    def failing_get(self, columns):
        if set(columns) == bad_columns:
            raise fullrun.NoSamplesError("no samples parsed")
        return real(self, columns)

    monkeypatch.setattr(CaptureLoad, "get", failing_get)

    rc = _all(capture, run)

    err = capsys.readouterr().err
    assert rc == 1
    assert "Commands/sec [extract]: no samples parsed" in err
    assert not (run / "Commands_sec.png").exists()
    assert (run / "Writes_sec.png").exists()


def test_category_without_numeric_samples_is_not_drawn(tmp_path, capsys):
    path = tmp_path / "c.csv"
    header = ['"(PDH-CSV 4.0) (UTC)(0)"',
              '"\\\\h\\Virtual Disk(VMa:scsi0:0)\\Average MilliSec/Write"',
              '"\\\\h\\Virtual Disk(VMa:scsi0:0)\\Reads/sec"']
    rows = [f'"11/01/2026 10:00:{s:02d}","{s}.5","x"' for s in range(5)]
    path.write_text("\n".join([",".join(header)] + rows) + "\n")
    run = tmp_path / "run"
    out, err = io.StringIO(), io.StringIO()

    result = render_full_run(str(path), str(run), out, err)

    assert not result.ok and result.categories == 2
    assert "Reads/sec" in err.getvalue() and "nothing to chart" in err.getvalue()
    assert (run / "Average_MilliSec_Write.png").exists()
    assert not (run / "Reads_sec.png").exists()
    assert not (run / "VMa" / "scsi0_0" / "Reads_sec.png").exists()


def test_extension_points_select_executor_and_sources(capture, tmp_path, monkeypatch):
    run = tmp_path / "run"
    batches = []

    def spy_executor(tasks):
        tasks = list(tasks)
        batches.append([t.label for t in tasks])
        return fullrun.serial_executor(tasks)

    result = render_full_run(
        str(capture), str(run), io.StringIO(), top=1,
        select=lambda job: job.category == "Reads/sec", executor=spy_executor)

    assert result.ok and result.categories == 1
    assert len(batches) == 1 and batches[0][0] == "Reads/sec"
    assert sorted(result.charts) == sorted(
        str(p.relative_to(run)) for p in run.rglob("*.png"))

    extra = []
    monkeypatch.setattr(fullrun, "SOURCES", [fullrun.vmdk_jobs, lambda path: (
        extra.append(path) or [])])
    assert len(fullrun.collect_jobs(str(capture))) == 7 and extra


def test_executor_error_outcome_is_a_failure(capture, tmp_path):
    def broken(tasks):
        return [Outcome(t.label, error=OSError("disk full")) for t in tasks]

    result = render_full_run(str(capture), str(tmp_path / "run"), io.StringIO(),
                             top=1, executor=broken)

    assert not result.ok and result.charts == []
    assert "disk full" in result.failures.summary_lines()[1]


def test_bad_size_is_a_usage_error_before_any_chart(capture, tmp_path, capsys):
    rc = _all(capture, tmp_path / "run", "--size", "banana")

    assert rc == 1
    assert "size" in capsys.readouterr().err
    assert not list((tmp_path / "run").rglob("*.png"))


def test_colliding_instance_names_do_not_overwrite_each_other():
    taken = {}
    assert fullrun._unique("a/b.png", taken) == "a/b.png"
    assert fullrun._unique("a/b.png", taken) == "a/b-2.png"


def test_text_failure_in_one_scope_still_charts_and_exits_non_zero(tmp_path, capsys):
    # quickstart.csv has VM VMDK counters but no usable physical disk table.
    run = tmp_path / "run"
    rc = main(["all", str(NO_PDISK), str(run), "--no-color"])

    assert rc == 1
    assert list(run.rglob("*.png"))


def test_make_full_run_target_runs_the_cli(capture, tmp_path):
    run = tmp_path / "run"
    proc = subprocess.run(
        ["make", "-n", "full-run", f"CSV_FILE={capture}", f"RUN_DIR={run}", "SIZE=8x4",
         "FORMAT=svg"], cwd=REPO, capture_output=True, text=True)

    assert proc.returncode == 0
    assert re.search(r"esxtop-viz all .*capture\.csv.* --format svg --size 8x4", proc.stdout)


def test_worker_pool_draws_the_same_charts_as_in_process(capture, tmp_path, monkeypatch):
    serial, pooled = tmp_path / "serial", tmp_path / "pooled"
    one = render_full_run(str(capture), str(serial), io.StringIO(), top=2, workers=1)
    monkeypatch.delenv("ESXTOP_CHART_WORKERS")
    two = render_full_run(str(capture), str(pooled), io.StringIO(), top=2, workers=2)

    assert one.ok and two.ok and two.workers == 2
    assert sorted(one.charts) == sorted(two.charts)
    assert sorted(str(p.relative_to(pooled)) for p in pooled.rglob("*.png")) == sorted(
        str(p.relative_to(serial)) for p in serial.rglob("*.png"))
    assert all(p.read_bytes().startswith(PNG) for p in pooled.rglob("*.png"))


def test_worker_failure_is_logged_as_a_render_failure(capture, tmp_path):
    def failing(tasks):
        return [Outcome(t.label, error=fullrun._RenderError("OSError: disk full"))
                for t in tasks]

    result = render_full_run(str(capture), str(tmp_path / "run"), io.StringIO(),
                             top=0, executor=failing)

    assert result.failures.exit_code() == 1
    assert all(f.stage == "render" for f in result.failures.failures)


def test_bad_worker_count_is_a_usage_error(capture, tmp_path, capsys):
    rc = _all(capture, tmp_path / "run", "--workers", "0")

    assert rc == 1
    assert "workers" in capsys.readouterr().err
    assert not list((tmp_path / "run").rglob("*.png"))


def test_device_charts_and_tables_share_the_run_and_never_collide(capture, tmp_path):
    run = tmp_path / "run"
    assert _all(capture, run, "--top", "1") == 0

    # Device charts live under devices/, so a counter VMDKs and devices share
    # (Commands/sec) could never overwrite the VMDK chart.
    table = run / "devices" / "Average_Driver_MilliSec_Write.txt"
    assert table.read_text().startswith("Category: Average Driver MilliSec/Write")
    assert (run / "devices" / "Average_Driver_MilliSec_Write.png").is_file()
    assert not (run / "Average_Driver_MilliSec_Write.png").exists()
    per_device = [p for p in (run / "devices").glob("*/*.png")]
    assert per_device and all(p.with_suffix(".txt").is_file() for p in per_device)


def test_no_charts_still_writes_device_tables(capture, tmp_path):
    run = tmp_path / "run"
    assert _all(capture, run, "--no-charts") == 0
    assert not list(run.rglob("*.png"))
    assert (run / "devices" / "Average_Driver_MilliSec_Read.txt").is_file()


def test_coverage_notes_name_missing_families(tmp_path):
    path = tmp_path / "c.csv"
    header = ['"(PDH-CSV 4.0) (UTC)(0)"',
              '"\\\\h\\Virtual Disk(VMa:scsi0:0)\\Average MilliSec/Read"']
    rows = [f'"11/01/2026 10:00:{s:02d}","{s}.5"' for s in range(5)]
    path.write_text("\n".join([",".join(header)] + rows) + "\n")
    out, err = io.StringIO(), io.StringIO()

    fullrun.coverage_notes(str(path), out, err)

    assert "VMa:scsi0:0: Average MilliSec/Write" in err.getvalue()
    assert "Missing IOPS counters (not present in this capture): " in out.getvalue()
    assert "No read throughput counters" in out.getvalue()
