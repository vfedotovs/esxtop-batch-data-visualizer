"""Run-level Markdown summary index (issue #54, backlog PM-3.8)."""

from pathlib import Path

from esxtop_visualizer import report
from esxtop_visualizer.cli import main
from esxtop_visualizer.report import ReportRow
from esxtop_visualizer.summary_index import (
    SUMMARY_INDEX_NAME,
    parse_category_table,
    write_summary_index,
)
from tests.describe_fixtures import synthetic_capture


def _row(average, instance="vm1:scsi0:0", minimum=None, maximum=None,
         column="1", samples="4"):
    minimum = "%.4f" % (minimum if minimum is not None else average / 2)
    maximum = "%.4f" % (maximum if maximum is not None else average * 2)
    return ReportRow(float(average), minimum, "%.4f" % average, maximum,
                     column, instance, samples)


def _write_vmdk(run_dir, category="Average MilliSec/Write", rows=None):
    rows = rows or [
        _row(4.0, "vm1:scsi0:0", minimum=1.0, maximum=8.0, column="10", samples="4"),
        _row(2.0, "vm1:scsi0:1", minimum=0.5, maximum=3.0, column="11", samples="4"),
    ]
    report.write_category_report(str(run_dir), category, rows, top=0)
    return rows


def test_parse_category_table_reads_min_avg_max(tmp_path):
    _write_vmdk(tmp_path)
    text = (tmp_path / "Average_MilliSec_Write.txt").read_text()
    parsed = parse_category_table(text)
    assert parsed is not None
    name, kind, rows = parsed
    assert name == "Average MilliSec/Write"
    assert kind == report.KIND_VMDK
    by_instance = {row.instance: row for row in rows}
    assert by_instance["vm1:scsi0:0"].values["min"] == 1.0
    assert by_instance["vm1:scsi0:0"].values["avg"] == 4.0
    assert by_instance["vm1:scsi0:0"].values["max"] == 8.0
    assert by_instance["vm1:scsi0:0"].samples == 4


def test_index_tabulates_categories_and_links_stats(tmp_path):
    _write_vmdk(tmp_path)
    report.write_category_report(
        str(tmp_path),
        "Average Driver MilliSec/Read",
        [_row(5.0, "naa.60050001", minimum=2.0, maximum=9.0, column="20", samples="8")],
        kind=report.KIND_DEVICE,
        top=0,
    )

    path = write_summary_index(str(tmp_path), "/data/cap.csv")
    assert path == SUMMARY_INDEX_NAME
    text = (tmp_path / SUMMARY_INDEX_NAME).read_text()

    assert text.startswith("# esxtop-visualizer run summary")
    assert "Capture: `cap.csv`" in text
    assert "Average MilliSec/Write" in text
    assert "Average Driver MilliSec/Read" in text
    assert "| VMDK |" in text
    assert "| device |" in text
    # Category min is the lowest instance min (0.5), max the highest
    # instance max (8.0); sample-weighted average of 4.0 and 2.0 is 3.0.
    assert "0.5000" in text and "3.0000" in text and "8.0000" in text
    assert "[table](Average_MilliSec_Write.txt)" in text
    assert "[table](Average_Driver_MilliSec_Read.txt)" in text
    assert "[vm1/scsi0_0/Average_MilliSec_Write.txt](vm1/scsi0_0/Average_MilliSec_Write.txt)" in text
    assert "[devices/naa.60050001/Average_Driver_MilliSec_Read.txt](devices/naa.60050001/Average_Driver_MilliSec_Read.txt)" in text
    assert "No charts were written in this run." in text


def test_index_links_every_generated_chart(tmp_path):
    _write_vmdk(tmp_path)
    chart = tmp_path / "Average_MilliSec_Write.png"
    chart.write_bytes(b"\x89PNG\r\n")
    instance_chart = tmp_path / "vm1" / "scsi0_0" / "Average_MilliSec_Write.svg"
    instance_chart.write_text("<svg></svg>")

    text = (tmp_path / write_summary_index(str(tmp_path))).read_text()
    assert "[chart](Average_MilliSec_Write.png)" in text
    assert "[Average_MilliSec_Write.png](Average_MilliSec_Write.png)" in text
    assert "[vm1/scsi0_0/Average_MilliSec_Write.svg](vm1/scsi0_0/Average_MilliSec_Write.svg)" in text
    assert "No charts were written" not in text


def test_percentiles_appear_when_the_category_table_has_them(tmp_path):
    table = tmp_path / "Average_MilliSec_Write.txt"
    table.write_text(
        "Category: Average MilliSec/Write\n"
        "INSTANCE                                    MIN        AVG        MAX        P50        P95        P99    COLUMN  SAMPLES\n"
        "vm1:scsi0:0                                1.0000     4.0000     8.0000     3.5000     7.0000     7.8000       10        4\n"
        "vm1:scsi0:1                                0.5000     2.0000     3.0000     1.8000     2.8000     2.9500       11        4\n"
    )

    text = (tmp_path / write_summary_index(str(tmp_path))).read_text()
    assert "| P50 |" in text and "| P95 |" in text and "| P99 |" in text
    # Taken from the highest-average instance (vm1:scsi0:0).
    assert "3.5000" in text and "7.0000" in text and "7.8000" in text


def test_na_rows_are_omitted_from_the_roll_up(tmp_path):
    report.write_category_report(
        str(tmp_path),
        "Commands/sec",
        [
            _row(10.0, "vm1:scsi0:0", minimum=10.0, maximum=10.0, samples="2"),
            ReportRow(-1.0, "n/a", "n/a", "n/a", "3", "vm1:scsi0:1", "0"),
        ],
        top=0,
    )
    text = (tmp_path / write_summary_index(str(tmp_path))).read_text()
    assert "2 (1 with data)" in text
    assert "10.0000" in text
    # The n/a row is still linked as a stats block only via the category table.
    assert "Commands/sec" in text


def test_full_run_writes_index_with_known_category_names(tmp_path, capsys):
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=5)
    run_dir = tmp_path / "run"

    assert main(["all", str(csv_path), str(run_dir), "--no-color"]) == 0
    capsys.readouterr()

    index = run_dir / SUMMARY_INDEX_NAME
    assert index.is_file()
    text = index.read_text()
    for name in (
        "Average MilliSec/Write",
        "Average MilliSec/Read",
        "Commands/sec",
        "Average Driver MilliSec/Read",
        "Average Driver MilliSec/Write",
    ):
        assert name in text, name
    assert "[table](Average_MilliSec_Write.txt)" in text
    assert "[table](Average_Driver_MilliSec_Read.txt)" in text
    # The file listing is rewritten after the summary, so index.md is included.
    listing = (run_dir / "index.txt").read_text()
    assert SUMMARY_INDEX_NAME in listing.splitlines()


def test_full_run_index_links_vmdk_and_device_charts_and_tables(tmp_path, monkeypatch):
    # index.md is rebuilt after the full run's charts (#49, #53), not only
    # after the text reports.
    from esxtop_visualizer.cli import main
    from tests.describe_fixtures import synthetic_capture

    monkeypatch.setenv("ESXTOP_CHART_WORKERS", "1")
    capture = synthetic_capture(tmp_path / "c.csv", vms=1, rows=10)
    run = tmp_path / "run"
    assert main(["all", str(capture), str(run), "--no-color", "--top", "1"]) == 0

    text = (run / "index.md").read_text()
    assert "(Average_MilliSec_Write.png)" in text
    assert "(devices/Average_Driver_MilliSec_Write.png)" in text
    assert "(devices/Average_Driver_MilliSec_Write.txt)" in text
    row = next(line for line in text.splitlines()
               if line.startswith("| Average Driver MilliSec/Write | device"))
    assert "devices/Average_Driver_MilliSec_Write.png" in row
    assert "index.md" in (run / "index.txt").read_text()
