"""One invocation, one category: the chart and the MIN/AVG/MAX block (#45)."""

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import esxtop_visualizer.extractor as extractor_module
from esxtop_visualizer import describe as lib
from esxtop_visualizer.cli import main
from esxtop_visualizer.category import (
    UnknownCategoryError,
    category_report,
    closest_categories,
)
from tests.describe_fixtures import synthetic_capture

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"
WRITE = "Average MilliSec/Write"
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def capture(tmp_path):
    return synthetic_capture(tmp_path / "capture.csv", vms=2, rows=30)


def _table_block(text, counter):
    """The counter's table as printed by a report: title line to footer line."""
    lines = text.splitlines()
    start = lines.index(counter)
    end = next(i for i in range(start + 2, len(lines)) if lines[i].endswith(" columns"))
    return lines[start:end + 1]


def test_one_invocation_writes_chart_and_prints_stats(capture, tmp_path, capsys):
    out_dir = tmp_path / "out"

    rc = main(["category", str(capture), WRITE, "-o", str(out_dir), "--no-color"])

    out = capsys.readouterr().out
    assert rc == 0
    png = out_dir / "Average_MilliSec_Write.png"
    assert png.read_bytes().startswith(PNG) and png.stat().st_size > 1000
    assert "MIN        AVG        MAX" in out
    assert "  8 columns" in out
    assert str(png) in out
    assert (out_dir / "Average_MilliSec_Write.txt").read_text().startswith(WRITE)
    assert sorted(p.name for p in out_dir.iterdir()) == [
        "Average_MilliSec_Write.png", "Average_MilliSec_Write.txt"]


def test_stats_match_the_stats_report_for_that_category(capture, tmp_path):
    cat_out = io.StringIO()
    res = category_report(str(capture), WRITE, cat_out, output_dir=str(tmp_path / "o"),
                          color=False)
    report_out = io.StringIO()
    lib.vm_stats_report(str(capture), report_out, run_dir=str(tmp_path / "run"), color=False)

    expected = _table_block(report_out.getvalue(), WRITE)
    assert _table_block(cat_out.getvalue(), WRITE) == expected
    # ... and so does the saved copy.
    saved = (tmp_path / "o" / "Average_MilliSec_Write.txt").read_text().splitlines()
    assert saved[:len(expected)] == expected
    assert len(res.table.rows) == 8


def test_stats_figures_match_the_stats_command_output(capture, tmp_path, capsys):
    assert main(["category", str(capture), "Commands/sec", "-o", str(tmp_path / "o"),
                 "--no-color"]) == 0
    cat = capsys.readouterr().out
    assert main(["stats", str(capture), str(tmp_path / "run"), "--no-color"]) == 0
    stats = capsys.readouterr().out
    assert _table_block(cat, "Commands/sec") == _table_block(stats, "Commands/sec")


def test_capture_is_read_once(capture, tmp_path, monkeypatch):
    calls = []
    real = extractor_module.extract_multiple_columns
    monkeypatch.setattr(extractor_module, "extract_multiple_columns",
                        lambda *a, **k: calls.append(a) or real(*a, **k))

    category_report(str(capture), WRITE, io.StringIO(), output_dir=str(tmp_path / "o"))

    assert len(calls) == 1


def test_category_name_is_matched_case_insensitively(capture, tmp_path):
    res = category_report(str(capture), "average millisec/WRITE", io.StringIO(),
                          output_dir=str(tmp_path / "o"))
    assert res.counter == WRITE


def test_lines_limits_the_chart_not_the_table(capture, tmp_path, capsys):
    out_dir = tmp_path / "o"
    rc = main(["category", str(capture), WRITE, "-o", str(out_dir), "--lines", "2",
               "--no-color"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "(2 of 8 instances)" in out
    assert "  8 columns" in out

    rc = main(["category", str(capture), WRITE, "-o", str(out_dir), "--lines", "0",
               "--no-color"])
    assert rc == 0
    assert "(8 of 8 instances)" in capsys.readouterr().out


def test_default_output_is_the_current_directory(capture, tmp_path, monkeypatch, capsys):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert main(["category", str(capture), WRITE]) == 0
    assert (work / "Average_MilliSec_Write.png").exists()


def test_fixture_from_the_quick_start(tmp_path, capsys):
    rc = main(["category", str(FIXTURE), "Average MilliSec/Read", "-o", str(tmp_path / "o")])
    assert rc == 0
    assert (tmp_path / "o" / "Average_MilliSec_Read.png").read_bytes().startswith(PNG)


# -- unknown category --------------------------------------------------------

def test_unknown_category_exits_nonzero_names_closest_and_writes_nothing(
        capture, tmp_path, capsys):
    out_dir = tmp_path / "out"

    rc = main(["category", str(capture), "Average MilliSec/Writ", "-o", str(out_dir)])

    captured = capsys.readouterr()
    assert rc == 2
    assert "unknown category 'Average MilliSec/Writ'" in captured.err
    assert f"'{WRITE}'" in captured.err
    assert captured.out == ""
    assert not out_dir.exists()  # no empty chart, not even the directory


def test_unknown_category_far_from_everything_lists_what_exists(capture, tmp_path, capsys):
    rc = main(["category", str(capture), "zzzz", "-o", str(tmp_path / "o")])
    err = capsys.readouterr().err
    assert rc == 2
    assert "available categories:" in err and "'Commands/sec'" in err
    assert not (tmp_path / "o").exists()


def test_unknown_category_error_type(capture, tmp_path):
    with pytest.raises(UnknownCategoryError) as caught:
        category_report(str(capture), "nope", io.StringIO(), output_dir=str(tmp_path))
    assert caught.value.exit_code == 2
    assert list(tmp_path.glob("*.png")) == []


def test_closest_categories_prefers_substring_hits():
    names = ["Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec"]
    assert closest_categories("Write", names)[0] == "Average MilliSec/Write"
    assert closest_categories("MilliSec/Wrte", names)[0] == "Average MilliSec/Write"


def test_category_with_only_empty_values_writes_no_chart(tmp_path, capsys):
    head = ('"(PDH-CSV 4.0) (UTC)(0)","\\\\h\\Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write"')
    rows = ['"11/01/2026 10:00:0%d",""' % i for i in range(3)]
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("\n".join([head] + rows) + "\n")
    out_dir = tmp_path / "out"

    rc = main(["category", str(csv_path), WRITE, "-o", str(out_dir)])

    captured = capsys.readouterr()
    assert rc == 1
    assert "nothing to chart" in captured.err
    assert "n/a" in captured.out  # reported explicitly in the table
    assert not out_dir.exists()


def test_missing_capture_and_negative_lines(capture, tmp_path, capsys):
    assert main(["category", str(tmp_path / "nope.csv"), WRITE]) == 1
    assert "Error:" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["category", str(capture), WRITE, "--lines", "-1"])


# -- make target -------------------------------------------------------------

@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_make_category_target_is_wired_to_the_cli():
    result = subprocess.run(
        ["make", "-n", "category", "CSV_FILE=cap.csv", "CATEGORY=Commands/sec",
         "OUT_DIR=charts"],
        cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0
    assert './scripts/esxtop-viz category "cap.csv" "Commands/sec" --output-dir "charts"' \
        in result.stdout


def test_readme_and_help_document_category():
    assert "esxtop-viz category" in (REPO / "README.md").read_text()
    assert "make category" in (REPO / "Makefile").read_text()
    result = subprocess.run(
        [sys.executable, "-m", "esxtop_visualizer", "category", "--help"],
        cwd=REPO, capture_output=True, text=True,
        env={**os.environ, "PYTHONPATH": str(REPO / "src")})
    assert result.returncode == 0 and "--lines" in result.stdout


def test_category_chart_uses_polished_ylabel_format_and_size(capture, tmp_path):
    from esxtop_visualizer.visualizer import y_axis_label

    out = tmp_path / "svg"
    res = category_report(str(capture), WRITE, io.StringIO(), output_dir=str(out),
                          fmt="svg", size="8x4")
    assert res.chart_path.endswith(".svg")
    text = open(res.chart_path, encoding="utf-8").read()
    assert "<svg" in text
    assert y_axis_label(counter=WRITE) in text
    assert y_axis_label(counter=WRITE) != WRITE  # the unit is appended
    assert 'width="576pt"' in text and 'height="288pt"' in text  # 8x4 in


def test_category_rejects_bad_size_and_creates_nothing(capture, tmp_path):
    with pytest.raises(lib.DescribeError, match="WIDTHxHEIGHT"):
        category_report(str(capture), WRITE, io.StringIO(), output_dir=str(tmp_path / "o"),
                        size="nonsense")
    assert not (tmp_path / "o").exists()
