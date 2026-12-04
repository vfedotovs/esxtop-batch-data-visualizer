"""One CSV load per run (issue #63 / PM-P.3).

The expensive step is reading the capture. These tests count the data passes
(calls to ``extractor.extract_multiple_columns``, which tokenises every row)
and check that the text and chart paths share one, that a full run does not
make one per category, that the memory budget bounds a pass, and that sharing
changes no output.
"""

import io
import sys
from pathlib import Path

import pytest

import esxtop_visualizer.extractor as extractor_module
from esxtop_visualizer import describe as lib
from esxtop_visualizer.category import category_report
from esxtop_visualizer.cli import main
from esxtop_visualizer.extractor import NoSamplesError, extract_multiple_columns
from esxtop_visualizer.load import (
    DEFAULT_MAX_CELLS,
    CaptureLoad,
    estimate_rows,
    resolve_max_cells,
)
from tests.describe_fixtures import edge_case_capture, synthetic_capture

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

WRITE = "Average MilliSec/Write"


@pytest.fixture
def capture(tmp_path):
    return synthetic_capture(tmp_path / "c.csv", vms=3, rows=40)


@pytest.fixture
def passes(monkeypatch):
    """The column lists of every data pass, in order."""
    calls = []
    real = extractor_module.extract_multiple_columns

    def counting(filename, columns):
        calls.append(list(columns))
        return real(filename, columns)

    monkeypatch.setattr(extractor_module, "extract_multiple_columns", counting)
    return calls


def _tree(root):
    root = Path(root)
    return {str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


# -- CaptureLoad itself ----------------------------------------------------------

def test_planned_columns_load_in_the_first_pass_and_are_then_cached(capture, passes):
    load = CaptureLoad(str(capture))
    load.plan([1, 2, 3, 4])
    first = load.get([1, 2])
    again = load.get([3, 4])

    assert len(passes) == 1 and sorted(passes[0]) == [1, 2, 3, 4]
    assert load.passes == 1 and load.columns_loaded == 4
    assert set(first) == {1, 2} and set(again) == {3, 4}
    assert first[1].data == extract_multiple_columns(str(capture), [1])[1].data


def test_without_a_plan_each_group_is_its_own_pass(capture, passes):
    load = CaptureLoad(str(capture))
    load.get([1, 2])
    load.get([3])
    assert [sorted(p) for p in passes] == [[1, 2], [3]]


def test_cached_columns_are_not_read_again(capture, passes):
    load = CaptureLoad(str(capture))
    load.get([1, 2])
    load.get([2, 1])
    assert load.passes == 1


def test_release_drops_the_series_and_the_plan(capture, passes):
    load = CaptureLoad(str(capture))
    load.plan([1, 2, 3])
    load.get([1])
    load.release([1, 2])
    load.get([3])          # planned, loaded in the first pass: still cached
    assert load.passes == 1
    load.get([2])          # released: has to be read again, without 1
    assert load.passes == 2 and passes[1] == [2]


def test_plan_ignores_repeats_and_loaded_columns(capture, passes):
    load = CaptureLoad(str(capture))
    load.get([1])
    load.plan([1, 2, 2, 3])
    load.get([2])
    assert sorted(passes[1]) == [2, 3]


def test_budget_caps_the_extra_columns_of_a_pass(capture, passes):
    rows = estimate_rows(str(capture))
    load = CaptureLoad(str(capture), max_cells=rows * 3)   # room for 3 columns
    load.plan(range(1, 11))
    load.get([1])
    assert len(passes[0]) == 3
    for column in range(1, 11):
        load.get([column])
        load.release([column])
    # 10 planned columns at 3 per pass: 4 passes, the documented bound.
    assert load.passes == 4


def test_cached_series_count_against_the_budget(capture):
    rows = estimate_rows(str(capture))
    load = CaptureLoad(str(capture), max_cells=rows * 12)    # 12 columns at a time
    load.plan(range(1, 31))
    held = []
    real = extractor_module.extract_multiple_columns

    def watching(filename, columns):
        held.append(len(load._cache) + len(columns))
        return real(filename, columns)

    extractor_module.extract_multiple_columns = watching
    try:
        for start in range(1, 31, 5):
            group = list(range(start, start + 5))
            load.get(group)
            load.release(group)
    finally:
        extractor_module.extract_multiple_columns = real
    assert max(held) <= 12


def test_a_request_larger_than_the_budget_still_loads_whole(capture, passes):
    load = CaptureLoad(str(capture), max_cells=1)
    result = load.get([1, 2, 3, 4, 5])
    assert load.passes == 1 and set(result) == {1, 2, 3, 4, 5}


def test_errors_propagate_and_cache_nothing(tmp_path, passes):
    bad = tmp_path / "bad.csv"
    bad.write_text('"a","b"\n"not a time","1"\n')
    load = CaptureLoad(str(bad))
    with pytest.raises(NoSamplesError):
        load.get([1])
    with pytest.raises(NoSamplesError):
        load.get([1])
    assert load.passes == 0     # a failed pass is not a counted load
    assert len(passes) == 2


def test_estimate_rows_is_close_and_reads_two_lines(capture):
    estimate = estimate_rows(str(capture))
    assert 38 <= estimate <= 42


def test_estimate_rows_falls_back_for_a_header_only_or_missing_file(tmp_path):
    header_only = tmp_path / "h.csv"
    header_only.write_text('"a","b"\n')
    assert estimate_rows(str(header_only)) == 1000
    assert estimate_rows(str(tmp_path / "missing.csv")) == 1000


def test_default_budget_reads_a_417mb_capture_in_one_pass_and_a_1gb_one_in_three():
    # 34 516 columns x 1 600 rows is the ~417 MB benchmark capture; x 4 136
    # rows is the 1 GB one. Series are 8-byte doubles, so the budget is ~0.5 GB.
    assert 34_516 * 1_600 <= DEFAULT_MAX_CELLS
    assert -(-34_516 * 4_136 // DEFAULT_MAX_CELLS) == 3


def test_max_cells_setting(monkeypatch):
    monkeypatch.delenv("ESXTOP_LOAD_MAX_CELLS", raising=False)
    assert resolve_max_cells() == DEFAULT_MAX_CELLS
    monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", "123")
    assert resolve_max_cells() == 123
    assert resolve_max_cells(7) == 7
    for bad in ("many", "0", "-5"):
        monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", bad)
        with pytest.raises(ValueError):
            resolve_max_cells()


# -- acceptance: single category = chart + stats parse once ---------------------------

def test_category_chart_and_stats_parse_the_data_once(capture, tmp_path, passes):
    out = io.StringIO()
    res = category_report(str(capture), WRITE, out, output_dir=str(tmp_path / "o"))

    assert len(passes) == 1
    assert Path(res.chart_path).exists() and Path(res.stats_path).exists()
    assert "MIN" in out.getvalue()


def test_category_command_uses_the_one_shared_load(capture, tmp_path, passes, capsys,
                                                    monkeypatch):
    monkeypatch.setenv("ESXTOP_DEBUG_LOAD", "1")
    assert main(["category", str(capture), WRITE, "-o", str(tmp_path / "o"),
                 "--no-color"]) == 0
    assert len(passes) == 1
    assert "[load] 1 data pass over c.csv" in capsys.readouterr().err


# -- acceptance: a full run does not parse once per category --------------------------

def test_vm_report_reads_all_counters_in_one_pass(capture, tmp_path, passes):
    tables = lib.vm_stats_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "r"),
                                 color=False)
    assert len(tables) == 7            # one per VM VMDK counter ...
    assert len(passes) == 1            # ... and a single pass for all of them


def test_pdisk_report_reads_both_directions_in_one_pass(capture, tmp_path, passes):
    lib.pdisk_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "r"), color=False)
    assert len(passes) == 1


def test_describe_report_reads_write_and_read_in_one_pass(capture, tmp_path, passes):
    lib.describe_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "r"),
                        color=False, answer=lambda _prompt: "y")
    assert len(passes) == 1


def test_stats_both_scopes_share_one_pass(capture, tmp_path, passes, capsys, monkeypatch):
    monkeypatch.setenv("ESXTOP_DEBUG_LOAD", "1")
    assert main(["stats", str(capture), str(tmp_path / "r"), "--scope", "both",
                 "--no-color"]) == 0
    assert len(passes) == 1
    assert "[load] 1 data pass over c.csv" in capsys.readouterr().err


def test_debug_line_is_off_by_default(capture, tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ESXTOP_DEBUG_LOAD", raising=False)
    assert main(["stats", str(capture), str(tmp_path / "r"), "--no-color"]) == 0
    assert "[load]" not in capsys.readouterr().err


def test_web_both_reports_share_one_pass(capture, tmp_path, passes):
    pytest.importorskip("flask")
    import app as web_app

    result = web_app.run_analysis(str(capture), "both", str(tmp_path / "o"))
    assert result["success"], result["errors"]
    assert len(passes) == 1


def test_run_report_twice_with_one_load_shares_the_pass(capture, tmp_path, passes):
    load = CaptureLoad(str(capture))
    lib.plan_report_columns(load, ["describe", "describe-pdisk"])
    for name in ("describe", "describe-pdisk"):
        assert lib.run_report(name, str(capture), str(tmp_path / "r"), load=load).success
    assert len(passes) == 1


def test_a_small_budget_bounds_the_passes_by_the_documented_formula(capture, tmp_path, passes):
    rows = estimate_rows(str(capture))
    vm_columns = sum(len(pairs) for _c, pairs in lib.vm_counter_columns(str(capture)))
    per_pass = 40
    load = CaptureLoad(str(capture), max_cells=rows * per_pass)
    lib.vm_stats_report(str(capture), io.StringIO(), run_dir=str(tmp_path / "r"),
                        color=False, load=load)
    # Groups are asked for in plan order, so every pass is full: the bound is
    # ceil(planned columns / columns per pass) -- here 2, not one per counter (7).
    assert len(passes) == -(-vm_columns // per_pass) == 2


def test_an_unreadable_header_plans_nothing(tmp_path, passes):
    empty = tmp_path / "e.csv"
    empty.write_text("\n")
    load = CaptureLoad(str(empty))
    lib.plan_report_columns(load, ["describe", "describe-pdisk"])
    assert load.passes == 0


# -- sharing changes no output ---------------------------------------------------------

@pytest.mark.parametrize("scope", ["vm", "pdisk", "both"])
def test_shared_load_output_matches_a_load_per_group(tmp_path, capsys, monkeypatch, scope):
    """max_cells=1 never shares a column across groups: the pre-#63 behaviour."""
    capture = synthetic_capture(tmp_path / "c.csv", vms=2, rows=30)
    results = {}
    for label, cells in (("shared", None), ("separate", "1")):
        if cells:
            monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", cells)
        else:
            monkeypatch.delenv("ESXTOP_LOAD_MAX_CELLS", raising=False)
        run = tmp_path / label
        assert main(["stats", str(capture), str(run), "--scope", scope, "--no-color"]) == 0
        out = capsys.readouterr().out.replace(str(run), "RUN")
        results[label] = (out, _tree(run))
    assert results["shared"] == results["separate"]


def test_shared_load_describe_matches_a_load_per_group(tmp_path, capsys, monkeypatch):
    capture = synthetic_capture(tmp_path / "c.csv", vms=2, rows=30)
    results = {}
    for label, cells in (("shared", None), ("separate", "1")):
        if cells:
            monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", cells)
        else:
            monkeypatch.delenv("ESXTOP_LOAD_MAX_CELLS", raising=False)
        run = tmp_path / label
        assert main(["describe", "--yes", str(capture), str(run), "--no-color"]) == 0
        results[label] = (capsys.readouterr().out.replace(str(run), "RUN"), _tree(run))
    assert results["shared"] == results["separate"]


def test_shared_load_keeps_the_duplicate_timestamp_warning(tmp_path, monkeypatch):
    capture = edge_case_capture(tmp_path / "edge.csv")
    err = io.StringIO()
    lib.vm_stats_report(str(capture), io.StringIO(), err, run_dir=str(tmp_path / "r"),
                        color=False)
    assert "repeat an earlier timestamp" in err.getvalue()


def test_invalid_budget_setting_is_a_clean_error(capture, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", "lots")
    assert main(["stats", str(capture), str(tmp_path / "r"), "--no-color"]) == 1
    assert "ESXTOP_LOAD_MAX_CELLS" in capsys.readouterr().err


# -- the figures come from the stored values, not from re-formatted timestamps -------------

def test_latency_rows_do_not_format_a_timestamp_per_sample(monkeypatch):
    from datetime import datetime, timedelta

    from esxtop_visualizer.extractor import TimeSeriesData, numeric_samples, series_stats

    series = TimeSeriesData()
    start = datetime(2026, 11, 1, 10, 0, 0)
    for i, value in enumerate([2.0, None, 4.0, float("nan"), 6.0]):
        series.add_point(start + timedelta(seconds=i), value)
    expected = series_stats(series)
    assert numeric_samples(series) == [2.0, 4.0, 6.0]

    def forbidden(_moment):
        raise AssertionError("a timestamp was formatted to compute statistics")

    monkeypatch.setattr(extractor_module, "format_timestamp", forbidden)
    assert numeric_samples(series) == [2.0, 4.0, 6.0]
    assert series_stats(series) == expected
    row = lib._stats_row(7, "vmdk", series)

    assert (row.column, row.name, row.samples) == (7, "vmdk", 3)
    assert (row.minimum, row.average, row.maximum) == (
        expected.minimum, expected.average, expected.maximum)


def test_latency_row_for_a_series_without_numbers_is_no_data():
    from esxtop_visualizer.extractor import TimeSeriesData

    series = TimeSeriesData()
    series.add_point("11/01/2026 10:00:00", None)
    row = lib._stats_row(3, "x", series)
    assert (row.samples, row.minimum, row.average, row.maximum) == (0, None, None, None)
