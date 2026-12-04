"""Percentiles, latency threshold flags and CSV/JSON export (#48)."""

import csv
import io
import json

import pytest

from esxtop_visualizer import describe as lib
from esxtop_visualizer.cli import main
from esxtop_visualizer.stats_export import (
    CSV_FIELDS,
    FullStats,
    SummaryCollector,
    Thresholds,
    full_stats,
    percentile,
)
from tests.describe_fixtures import synthetic_capture


# ---- percentiles on a known fixture ------------------------------------

def test_percentile_linear_interpolation_matches_numpy_definition():
    values = [1.0, 2.0, 3.0, 4.0]
    assert percentile(values, 0) == 1.0
    assert percentile(values, 50) == 2.5
    assert percentile(values, 100) == 4.0
    assert percentile(values, 95) == pytest.approx(3.85)
    assert percentile([7.0], 99) == 7.0


def test_percentile_rejects_empty_and_out_of_range():
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1.0], 101)


def test_full_stats_on_one_to_hundred():
    stats = full_stats(range(1, 101))
    assert stats == FullStats(100, 1.0, 50.5, 100.0, pytest.approx(50.5),
                              pytest.approx(95.05), pytest.approx(99.01))


def test_full_stats_ignores_missing_nan_and_unsorted_input():
    stats = full_stats([None, 9.0, float("nan"), 1.0, 5.0, None])
    assert (stats.count, stats.minimum, stats.maximum, stats.p50) == (3, 1.0, 9.0, 5.0)
    assert stats.average == 5.0


def test_full_stats_no_samples_is_none():
    assert full_stats([None, float("nan")]) is None
    assert full_stats([]) is None


# ---- thresholds ---------------------------------------------------------

def _stats(p95=0.0, avg=0.0, maximum=0.0):
    return FullStats(10, 0.0, avg, maximum, 0.0, p95, p95)


def test_thresholds_flag_strictly_above_limits_on_p95_by_default():
    t = Thresholds()
    assert (t.warn_ms, t.crit_ms, t.stat) == (20.0, 50.0, "p95")
    assert t.flag(_stats(p95=20.0)) == ""
    assert t.flag(_stats(p95=20.01)) == "WARN"
    assert t.flag(_stats(p95=50.0)) == "WARN"
    assert t.flag(_stats(p95=50.01)) == "CRIT"
    assert t.flag(None) == ""


def test_thresholds_statistic_is_selectable_and_validated():
    assert Thresholds(stat="max").flag(_stats(p95=1.0, maximum=60.0)) == "CRIT"
    assert Thresholds(stat="avg").flag(_stats(avg=25.0)) == "WARN"
    with pytest.raises(ValueError):
        Thresholds(stat="median")
    with pytest.raises(ValueError):
        Thresholds(warn_ms=30, crit_ms=10)


# ---- reports -------------------------------------------------------------

@pytest.fixture
def capture(tmp_path):
    return synthetic_capture(tmp_path / "c.csv", vms=2, rows=30)


def test_default_reports_are_unchanged_without_extended(tmp_path, capture):
    out = io.StringIO()
    lib.vm_stats_report(str(capture), out, run_dir=str(tmp_path / "r"), color=False)
    assert "P95" not in out.getvalue() and "SCOPE" in out.getvalue()
    assert not (tmp_path / "r" / "summary.csv").exists()


def test_vm_report_extended_table_has_percentiles_and_flags(tmp_path, capture):
    collector = SummaryCollector(Thresholds(warn_ms=5, crit_ms=15, stat="max"), ("csv",))
    out = io.StringIO()
    lib.vm_stats_report(str(capture), out, run_dir=str(tmp_path / "r"), color=False,
                        extended=collector)
    text = out.getvalue()
    for heading in ("COUNT", "MIN", "AVG", "P50", "P95", "P99", "MAX", "FLAG"):
        assert heading in text
    assert "WARN !" in text or "CRIT !!" in text
    # throughput/IOPS counters are not latencies, so they never get a flag
    assert {r.flag for r in collector.rows if "MilliSec" not in r.category} == {""}


def test_pdisk_report_reaches_parity_with_vmdk(tmp_path, capture):
    collector = SummaryCollector(Thresholds(), ("csv", "json"))
    out = io.StringIO()
    tables = lib.pdisk_report(str(capture), out, run_dir=str(tmp_path / "r"), color=False,
                              extended=collector)
    text = out.getvalue()
    assert "P99" in text and "naa.60050000" in text
    assert {r.scope for r in collector.rows} == {"device"}
    assert all(r.stats and r.stats.count == 30 for r in collector.rows)
    assert set(tables) == {"Read", "Write"}


# ---- export schema smoke check ------------------------------------------

def test_cli_exports_csv_and_json_with_the_same_rows(tmp_path, capture, capsys):
    run = tmp_path / "run"
    rc = main(["all", str(capture), str(run), "--no-color", "--warn-ms", "5",
               "--crit-ms", "12", "--export", "csv,json"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "P95" in out and "Results written" in out

    with open(run / "summary.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    document = json.loads((run / "summary.json").read_text(encoding="utf-8"))

    assert tuple(rows[0]) == CSV_FIELDS
    assert document["thresholds"] == {"warn_ms": 5.0, "crit_ms": 12.0, "stat": "p95"}
    assert len(document["rows"]) == len(rows) > 0
    assert {r["scope"] for r in rows} == {"vm", "vmdk", "device"}
    for csv_row, json_row in zip(rows, document["rows"]):
        assert set(json_row) == set(CSV_FIELDS)
        assert csv_row["instance"] == json_row["instance"]
        assert int(csv_row["count"]) == json_row["count"] == 30
        for key in ("min", "avg", "max", "p50", "p95", "p99"):
            assert float(csv_row[key]) == pytest.approx(json_row[key])
        assert json_row["min"] <= json_row["p50"] <= json_row["p95"] <= json_row["p99"] \
            <= json_row["max"]
        assert csv_row["flag"] == json_row["flag"]
    # the run index lists the export files
    assert "summary.csv" in (run / "index.txt").read_text(encoding="utf-8")


def test_export_marks_a_column_without_samples_as_null(tmp_path):
    collector = SummaryCollector(None, ("csv", "json"))
    collector.add("Average MilliSec/Read", lambda _n: "vmdk", {3: "VM:scsi0:0"},
                  {3: [None, float("nan")]}, "x")
    collector.write(str(tmp_path))
    row = json.loads((tmp_path / "summary.json").read_text())["rows"][0]
    assert row["count"] == 0 and row["p95"] is None and row["flag"] == ""
    assert (tmp_path / "summary.csv").read_text().splitlines()[1] == \
        "vmdk,Average MilliSec/Read,VM:scsi0:0,3,0,,,,,,,"


def test_unknown_export_format_is_an_error(tmp_path, capture, capsys):
    assert main(["stats", str(capture), str(tmp_path / "r"), "--export", "xml"]) == 1
    assert "unknown export format" in capsys.readouterr().err


def test_percentiles_flag_alone_writes_no_export_files(tmp_path, capture, capsys):
    run = tmp_path / "run"
    assert main(["stats", str(capture), str(run), "--percentiles", "--no-color"]) == 0
    assert "P50" in capsys.readouterr().out
    assert not (run / "summary.csv").exists() and not (run / "summary.json").exists()
