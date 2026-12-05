"""The interactive HTML report (#75): ``all --html`` and ``esxtop-viz html``."""

import json
import re
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("plotly")

import esxtop_visualizer.html_report as html_report  # noqa: E402
from esxtop_visualizer.cli import main  # noqa: E402
from tests.describe_fixtures import VMDK_COUNTERS, synthetic_capture  # noqa: E402


@pytest.fixture(autouse=True)
def _in_process(monkeypatch):
    monkeypatch.setenv("ESXTOP_CHART_WORKERS", "1")


@pytest.fixture
def capture(tmp_path):
    return synthetic_capture(tmp_path / "capture.csv", vms=2, rows=30)


def _data(report):
    text = report.read_text(encoding="utf-8")
    block = re.search(r'<script id="report-data" type="application/json">(.*?)</script>',
                      text, re.S)
    return json.loads(block.group(1).replace("<\\/", "</"))


# ---- the reduction --------------------------------------------------------

def test_short_series_is_kept_whole():
    values, reduced = html_report.envelope([1.0, float("nan"), 2.5], points=10)
    assert (values, reduced) == ([1, None, 2.5], False)


def test_long_series_keeps_every_bucket_peak_in_time_order():
    values = [1.0] * 1000
    values[10], values[11] = 90.0, 0.0       # one bucket: the peak comes first
    values[990], values[991] = 0.5, 80.0     # another: the dip comes first

    reduced_values, reduced = html_report.envelope(values, points=20)

    assert reduced and len(reduced_values) == 20
    assert reduced_values[:2] == [90, 0]
    assert reduced_values[-2:] == [0.5, 80]
    assert max(v for v in reduced_values if v is not None) == 90


def test_envelope_of_missing_buckets_is_none_pairs():
    values, reduced = html_report.envelope([float("nan")] * 100, points=10)
    assert reduced and values == [None] * 10


def test_bucket_times_line_up_with_the_envelope():
    from datetime import datetime, timedelta

    timeline = [datetime(2026, 1, 1) + timedelta(seconds=i) for i in range(100)]
    times = html_report.bucket_times(timeline, points=10)
    assert len(times) == 5 and times == sorted(times)


def test_too_few_points_is_refused():
    with pytest.raises(html_report.HtmlReportError):
        html_report.HtmlOptions(points=2)


# ---- all --html -----------------------------------------------------------

def test_all_html_covers_every_category_and_links_it_from_the_index(capture, tmp_path, capsys):
    run = tmp_path / "run"

    assert main(["all", str(capture), str(run), "--no-color", "--html"]) == 0

    out = capsys.readouterr().out
    report = run / "report.html"
    assert "HTML report written: report.html" in out
    text = report.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>") and "Plotly" in text
    assert "https://cdn.plot.ly/plotly-" not in text   # inlined: opens offline
    data = _data(report)
    names = {c["name"] for c in data["categories"]}
    assert set(VMDK_COUNTERS) <= names
    assert {"Average Driver MilliSec/Read", "Average Driver MilliSec/Write"} <= names
    kinds = {c["kind"] for c in data["categories"]}
    assert kinds == {"vmdk", "device"}
    latency = next(c for c in data["categories"] if c["name"] == "Average MilliSec/Read")
    assert len(latency["rows"]) == 8   # 2 VMs x (3 disks + rollup)
    averages = [row[2] for row in latency["rows"]]
    assert averages == sorted(averages, reverse=True)
    assert all(row[5] is not None and len(row[5]) == 30 for row in latency["rows"])
    index = (run / "index.md").read_text(encoding="utf-8")
    assert "[report.html](report.html)" in index
    assert "report.html" in (run / "index.txt").read_text(encoding="utf-8")
    assert (run / "Average_MilliSec_Read.png").is_file()   # PNGs still written


def test_all_without_html_writes_no_report(capture, tmp_path):
    run = tmp_path / "run"

    assert main(["all", str(capture), str(run), "--no-color"]) == 0

    assert not (run / "report.html").exists()
    assert (run / "Average_MilliSec_Read.png").is_file()
    assert "report.html" not in (run / "index.md").read_text(encoding="utf-8")


def test_stats_match_the_text_table(capture, tmp_path):
    run = tmp_path / "run"
    main(["all", str(capture), str(run), "--no-color", "--html"])

    data = _data(run / "report.html")
    category = next(c for c in data["categories"] if c["name"] == "Average MilliSec/Read")
    table = (run / "Average_MilliSec_Read.txt").read_text(encoding="utf-8")
    for name, low, avg, high, samples, _y in category["rows"]:
        line = next(line for line in table.splitlines() if line.split()[:1] == [name])
        assert f"{avg:.4f}" in line and f"{low:.4f}" in line and f"{high:.4f}" in line
        assert samples == 30


def test_top_limits_plotted_series_but_not_the_table(tmp_path):
    big = synthetic_capture(tmp_path / "big.csv", vms=6, rows=20)   # 24 VMDK instances
    run = tmp_path / "run"

    assert main(["all", str(big), str(run), "--no-color", "--html", "--top", "5",
                 "--lines", "3", "--no-charts"]) == 0

    data = _data(run / "report.html")
    category = next(c for c in data["categories"] if c["name"] == "Average MilliSec/Read")
    assert len(category["rows"]) == 24
    assert sum(row[5] is not None for row in category["rows"]) == 5
    assert category["initial"] == 3
    assert not list(run.rglob("*.png"))
    assert "report.html" in run.joinpath("index.md").read_text(encoding="utf-8")


def test_long_series_are_reduced_and_the_report_says_so(tmp_path):
    longer = synthetic_capture(tmp_path / "long.csv", vms=1, rows=500)
    run = tmp_path / "run"

    assert main(["all", str(longer), str(run), "--no-color", "--html", "--no-charts",
                 "--html-points", "40"]) == 0

    data = _data(run / "report.html")
    assert data["reduced"] > 0 and data["points"] == 40
    assert all(t["envelope"] and len(t["x"]) == 20 and t["samples"] == 500
               for t in data["timelines"])
    category = data["categories"][0]
    assert all(len(row[5]) == 40 for row in category["rows"] if row[5])
    assert all(row[4] == 500 for row in category["rows"])      # stats use every sample
    assert "min/max envelope" in (run / "report.html").read_text(encoding="utf-8")


def test_cdn_flag_does_not_inline_plotly(capture, tmp_path):
    inline, cdn = tmp_path / "inline", tmp_path / "cdn"
    main(["all", str(capture), str(inline), "--no-color", "--html", "--no-charts"])
    main(["all", str(capture), str(cdn), "--no-color", "--html", "--html-cdn", "--no-charts"])

    small = (cdn / "report.html")
    assert small.stat().st_size < inline.joinpath("report.html").stat().st_size / 5
    assert "https://cdn.plot.ly/plotly-" in small.read_text(encoding="utf-8")
    assert "https://cdn.plot.ly/plotly-" not in inline.joinpath("report.html").read_text(
        encoding="utf-8")


def test_filters_apply_to_the_report(capture, tmp_path):
    run = tmp_path / "run"

    assert main(["all", str(capture), str(run), "--no-color", "--html", "--no-charts",
                 "--only", "vm=VM0", "--exclude", "category=Reads/sec"]) == 0

    data = _data(run / "report.html")
    names = [r[0] for c in data["categories"] if c["kind"] == "vmdk" for r in c["rows"]]
    assert names and all(n.startswith("VM0") for n in names)
    assert "Reads/sec" not in {c["name"] for c in data["categories"]}


def test_names_are_escaped_in_the_page(tmp_path):
    evil = tmp_path / "<img src=x onerror=alert(1)>&@@DATA@@.csv"
    synthetic_capture(evil, vms=1, rows=10)
    run = tmp_path / "run"

    assert main(["all", str(evil), str(run), "--no-color", "--html", "--no-charts"]) == 0

    text = (run / "report.html").read_text(encoding="utf-8")
    assert "<title>esxtop report - &lt;img src=x onerror=alert(1)&gt;&amp;@@DATA@@.csv</title>" \
        in text
    assert "<img src=x" not in text.split("<script", 1)[0]
    assert _data(run / "report.html")["capture"] == evil.name


# ---- the html command -----------------------------------------------------

def test_html_command_writes_only_the_report(capture, tmp_path, capsys):
    run = tmp_path / "run"

    assert main(["html", str(capture), str(run), "--no-color"]) == 0

    assert [p.name for p in run.iterdir()] == ["report.html"]
    assert "HTML report written" in capsys.readouterr().out
    assert len(_data(run / "report.html")["categories"]) == len(VMDK_COUNTERS) + 2


def test_html_command_refreshes_an_existing_index(capture, tmp_path):
    run = tmp_path / "run"
    assert main(["all", str(capture), str(run), "--no-color", "--no-charts"]) == 0
    assert "report.html" not in (run / "index.md").read_text(encoding="utf-8")

    assert main(["html", str(capture), str(run), "--no-color"]) == 0

    assert "[report.html](report.html)" in (run / "index.md").read_text(encoding="utf-8")


# ---- failures -------------------------------------------------------------

def test_missing_plotly_fails_clearly_before_any_output(capture, tmp_path, monkeypatch,
                                                         capsys):
    monkeypatch.setitem(sys.modules, "plotly", None)
    for argv in (["all", str(capture), str(tmp_path / "a"), "--html"],
                 ["html", str(capture), str(tmp_path / "b")]):
        assert main(argv + ["--no-color"]) == 2

        err = capsys.readouterr().err
        assert "plotly" in err and "esxtop-visualizer[html]" in err
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_bad_points_is_a_usage_error(capture, tmp_path, capsys):
    assert main(["all", str(capture), str(tmp_path / "run"), "--html",
                 "--html-points", "1"]) == 2
    assert "--html-points" in capsys.readouterr().err


def test_a_failing_report_does_not_lose_the_charts(capture, tmp_path, monkeypatch, capsys):
    def broken(self, run_dir):
        raise OSError("disk full")

    monkeypatch.setattr(html_report.HtmlReport, "write", broken)
    run = tmp_path / "run"

    assert main(["all", str(capture), str(run), "--no-color", "--html"]) != 0

    assert "report.html" in capsys.readouterr().err
    assert (run / "Average_MilliSec_Read.png").is_file()
    assert not (run / "report.html").exists()


def test_no_partial_report_is_left_behind(capture, tmp_path, monkeypatch):
    monkeypatch.setattr(html_report.HtmlReport, "document",
                        lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
    report = html_report.HtmlReport(str(capture))

    with pytest.raises(RuntimeError):
        report.write(str(tmp_path / "run"))

    assert list((tmp_path / "run").iterdir()) == []


def test_the_page_script_is_valid_javascript(capture, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    run = tmp_path / "run"
    main(["all", str(capture), str(run), "--no-color", "--html", "--html-cdn", "--no-charts"])
    text = (run / "report.html").read_text(encoding="utf-8")
    script = re.findall(r"<script>(.*?)</script>", text, re.S)[-1]
    (tmp_path / "page.js").write_text(script, encoding="utf-8")

    done = subprocess.run([node, "--check", str(tmp_path / "page.js")],
                          capture_output=True, text=True)

    assert done.returncode == 0, done.stderr


def test_report_hides_plotly_send_to_cloud(capture, tmp_path):
    """plotly.js shows a "Share chart" button by default that posts the chart's
    data (VM, VMDK and device names) to Plotly Cloud; the report must hide it."""
    assert main(["html", str(capture), str(tmp_path / "run")]) == 0
    text = (tmp_path / "run" / "report.html").read_text(encoding="utf-8")
    assert "showSendToCloud:false" in text
