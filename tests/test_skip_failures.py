"""Log and skip a failing category; exit non-zero with a summary (#57 / PM-3.11)."""

import io
from pathlib import Path

import pytest

import esxtop_visualizer.category as category_module
from esxtop_visualizer.category import UnknownCategoryError, category_report
from esxtop_visualizer.describe import DescribeError
from esxtop_visualizer.failures import (
    FAILED_EXIT_CODE,
    STAGE_EXTRACT,
    STAGE_RENDER,
    STAGE_UNKNOWN,
    FailureLog,
    classify_stage,
    discard_outputs,
    format_skip,
    no_new_files,
    render_category_batch,
    reverting_outputs,
    run_each,
)
from tests.support.common import HOST
from tests.support.csv_builders import make_header

WRITE = "Average MilliSec/Write"
READ = "Average MilliSec/Read"
IOPS = "Commands/sec"
PNG = b"\x89PNG\r\n\x1a\n"


def _row(second, *values):
    cells = ['"10/03/2025 12:00:%02d"' % second]
    for value in values:
        cells.append('""' if value is None else '"%.2f"' % value)
    return ",".join(cells)


def broken_category_csv(tmp_path, name="capture.csv"):
    """Two good VM VMDK categories and one with no numeric samples.

    ``Average MilliSec/Read`` is the deliberately broken category: it is
    present in the header, so discovery finds it, but every cell is empty.
    """
    tails = [
        "Virtual Disk(vm1:scsi0:0)\\%s" % WRITE,
        "Virtual Disk(vm1:scsi0:0)\\%s" % READ,
        "Virtual Disk(vm1:scsi0:0)\\%s" % IOPS,
        "Virtual Disk(vm2:scsi0:0)\\%s" % WRITE,
        "Virtual Disk(vm2:scsi0:0)\\%s" % READ,
        "Virtual Disk(vm2:scsi0:0)\\%s" % IOPS,
    ]
    lines = [make_header(tails, host=HOST)]
    # (write_vm1, read_vm1, iops_vm1, write_vm2, read_vm2, iops_vm2)
    lines.append(_row(0, 1.5, None, 10.0, 2.5, None, 20.0))
    lines.append(_row(1, 1.6, None, 11.0, 2.6, None, 21.0))
    lines.append(_row(2, 1.7, None, 12.0, 2.7, None, 22.0))
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def capture(tmp_path):
    return broken_category_csv(tmp_path)


# -- FailureLog --------------------------------------------------------------

def test_empty_log_is_success():
    log = FailureLog()
    assert not log and len(log) == 0
    assert log.exit_code() == 0
    assert log.summary() == "Failure summary: 0 failures were skipped:"


def test_record_accepts_an_exception_and_a_reason_string():
    log = FailureLog()
    log.record("A", DescribeError("no numeric samples for 'A'; nothing to chart"))
    log.record("B", "renderer exploded", stage=STAGE_RENDER)

    assert log and log.exit_code() == FAILED_EXIT_CODE == 1
    assert [f.label for f in log.failures] == ["A", "B"]
    assert log.failures[0].stage == STAGE_EXTRACT
    assert log.failures[1].stage == STAGE_RENDER
    text = log.summary(completed=3)
    assert "Failure summary: 2 failures (3 categories completed):" in text
    assert "  - A [extract]: no numeric samples for 'A'; nothing to chart" in text
    assert "  - B [render]: renderer exploded" in text


def test_classify_stage_for_unknown_extract_and_render(tmp_path):
    csv = broken_category_csv(tmp_path)
    with pytest.raises(UnknownCategoryError) as unknown:
        category_report(str(csv), "no-such-counter", io.StringIO(),
                        output_dir=str(tmp_path / "x"))
    assert classify_stage(unknown.value) == STAGE_UNKNOWN
    assert classify_stage(DescribeError("no numeric samples for 'X'; nothing to chart")) == (
        STAGE_EXTRACT)
    assert classify_stage(RuntimeError("savefig failed")) == STAGE_RENDER


# -- run_each / batch over a fixture with one broken category ----------------

def test_one_failing_category_is_logged_and_skipped_others_complete(capture, tmp_path):
    out, err = io.StringIO(), io.StringIO()
    out_dir = tmp_path / "out"

    results, log = render_category_batch(
        str(capture), [WRITE, READ, IOPS], out, err,
        output_dir=str(out_dir), color=False,
    )

    assert [r.counter for r in results] == [WRITE, IOPS]
    assert log.exit_code() == 1
    assert len(log) == 1
    assert log.failures[0].label == READ
    assert log.failures[0].stage == STAGE_EXTRACT
    assert "nothing to chart" in log.failures[0].reason

    logged = err.getvalue()
    assert f"Warning: skipped '{READ}' (extract):" in logged
    assert "nothing to chart" in logged
    assert "Failure summary: 1 failure (2 categories completed):" in logged
    assert f"  - {READ} [extract]:" in logged

    write_png = out_dir / "Average_MilliSec_Write.png"
    iops_png = out_dir / "Commands_sec.png"
    assert write_png.read_bytes().startswith(PNG) and write_png.stat().st_size > 100
    assert iops_png.read_bytes().startswith(PNG)
    assert (out_dir / "Average_MilliSec_Write.txt").stat().st_size > 0
    assert (out_dir / "Commands_sec.txt").stat().st_size > 0


def test_failed_or_unknown_category_writes_no_empty_chart(capture, tmp_path):
    out_dir = tmp_path / "out"
    err = io.StringIO()

    results, log = render_category_batch(
        str(capture), [WRITE, READ, "no-such-counter", IOPS],
        io.StringIO(), err, output_dir=str(out_dir), color=False,
    )

    assert [r.counter for r in results] == [WRITE, IOPS]
    assert [f.label for f in log.failures] == [READ, "no-such-counter"]
    assert log.failures[1].stage == STAGE_UNKNOWN
    assert log.exit_code() == 1
    assert "unknown category 'no-such-counter'" in err.getvalue()

    names = sorted(p.name for p in out_dir.iterdir())
    assert names == [
        "Average_MilliSec_Write.png", "Average_MilliSec_Write.txt",
        "Commands_sec.png", "Commands_sec.txt",
    ]
    for path in out_dir.iterdir():
        assert path.stat().st_size > 0


def test_render_failure_discards_a_partial_chart(capture, tmp_path, monkeypatch):
    real_plot = category_module._plot

    def boom(path, counter, *args, **kwargs):
        Path(path).write_bytes(b"")
        if counter == WRITE:
            raise RuntimeError("renderer exploded")
        return real_plot(path, counter, *args, **kwargs)

    monkeypatch.setattr(category_module, "_plot", boom)
    out_dir = tmp_path / "out"
    err = io.StringIO()

    results, log = render_category_batch(
        str(capture), [WRITE, IOPS], io.StringIO(), err,
        output_dir=str(out_dir), color=False,
    )

    assert [r.counter for r in results] == [IOPS]
    assert log.exit_code() == 1
    assert log.failures[0].label == WRITE
    assert log.failures[0].stage == STAGE_RENDER
    assert "renderer exploded" in err.getvalue()
    assert "Failure summary:" in err.getvalue()
    assert not (out_dir / "Average_MilliSec_Write.png").exists()
    assert not (out_dir / "Average_MilliSec_Write.txt").exists()
    assert (out_dir / "Commands_sec.png").read_bytes().startswith(PNG)


def test_all_categories_succeeding_exits_zero_and_prints_no_summary(capture, tmp_path):
    err = io.StringIO()
    results, log = render_category_batch(
        str(capture), [WRITE, IOPS], io.StringIO(), err,
        output_dir=str(tmp_path / "out"), color=False,
    )

    assert len(results) == 2
    assert log.exit_code() == 0 and not log
    assert "Failure summary" not in err.getvalue()
    assert "skipped" not in err.getvalue()


def test_batch_defaults_to_every_discovered_category(capture, tmp_path):
    results, log = render_category_batch(
        str(capture), None, io.StringIO(), io.StringIO(),
        output_dir=str(tmp_path / "out"), color=False,
    )
    assert {r.counter for r in results} == {WRITE, IOPS}
    assert [f.label for f in log.failures] == [READ]


def test_run_each_lets_keyboardinterrupt_abort_the_run():
    log = FailureLog()
    seen = []

    def process(name):
        seen.append(name)
        if name == "b":
            raise KeyboardInterrupt
        return name

    with pytest.raises(KeyboardInterrupt):
        run_each(["a", "b", "c"], process, log)
    assert seen == ["a", "b"]
    assert not log


# -- output cleanup helpers --------------------------------------------------

def test_reverting_outputs_keeps_files_on_success_and_drops_them_on_failure(tmp_path):
    kept = tmp_path / "kept.png"
    with reverting_outputs(str(kept)):
        kept.write_bytes(PNG)
    assert kept.read_bytes() == PNG

    gone = tmp_path / "gone.png"
    with pytest.raises(RuntimeError):
        with reverting_outputs(str(gone)):
            gone.write_bytes(b"")
            raise RuntimeError("boom")
    assert not gone.exists()


def test_discard_outputs_ignores_missing_paths(tmp_path):
    discard_outputs(None, str(tmp_path / "missing.png"))


def test_no_new_files_does_not_remove_earlier_categories(tmp_path):
    earlier = tmp_path / "earlier.png"
    earlier.write_bytes(PNG)
    with pytest.raises(RuntimeError):
        with no_new_files(str(tmp_path)):
            (tmp_path / "partial.png").write_bytes(b"")
            raise RuntimeError("boom")
    assert earlier.read_bytes() == PNG
    assert not (tmp_path / "partial.png").exists()


def test_format_skip_line_is_explicit():
    log = FailureLog()
    failure = log.record("X", "no numeric samples", stage=STAGE_EXTRACT)
    assert format_skip(failure) == "Warning: skipped 'X' (extract): no numeric samples"
