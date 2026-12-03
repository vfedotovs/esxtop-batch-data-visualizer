"""
Tests for timestamp parsing, zero-sample failures and column bounds checks.

The extractor used to accept only ``MM/DD/YYYY HH:MM:SS``. Any other
timestamp (fractional seconds, ISO 8601) matched no row, so a run exited 0
and reported "Data points: 0". These tests pin the accepted formats and the
loud failure when nothing is extracted.
"""

import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from esxtop_visualizer.extractor import (  # noqa: E402
    ColumnIndexError,
    NoSamplesError,
    TimeSeriesData,
    extract_and_save,
    extract_column_data,
    extract_multiple_columns,
    format_timestamp,
    parse_timestamp,
)
from esxtop_visualizer.visualizer import load_data_file  # noqa: E402

HEADER = ('"(PDH-CSV 4.0) (UTC)(0)",'
          '"\\\\esx01\\Virtual Disk(vm1:scsi0:0)\\Average MilliSec/Write",'
          '"\\\\esx01\\Virtual Disk(vm1:scsi0:0)\\Commands/sec"')


def write_capture(path, timestamps, values=None):
    """Write a 3-column capture: timestamp, a latency column, a rate column."""
    lines = [HEADER]
    for n, ts in enumerate(timestamps):
        value = values[n] if values else float(n + 1)
        lines.append('"%s","%s","%s"' % (ts, value, value * 10))
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


# --------------------------------------------------------------------------
# parse_timestamp
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("10/03/2025 12:00:05", datetime(2025, 10, 3, 12, 0, 5)),
    ('"10/03/2025 12:00:05"', datetime(2025, 10, 3, 12, 0, 5)),
    ("10/03/2025 12:00:05.5", datetime(2025, 10, 3, 12, 0, 5, 500000)),
    ("10/03/2025 12:00:05.123", datetime(2025, 10, 3, 12, 0, 5, 123000)),
    ("10/03/2025 12:00:05.123456", datetime(2025, 10, 3, 12, 0, 5, 123456)),
    ("10/03/2025 12:00:05.1234567", datetime(2025, 10, 3, 12, 0, 5, 123456)),
    ("2025-10-03T12:00:05", datetime(2025, 10, 3, 12, 0, 5)),
    ("2025-10-03 12:00:05", datetime(2025, 10, 3, 12, 0, 5)),
    ("2025-10-03T12:00:05.250", datetime(2025, 10, 3, 12, 0, 5, 250000)),
    ("2025-10-03T12:00:05Z", datetime(2025, 10, 3, 12, 0, 5)),
    ("2025-10-03T12:00:05+02:00", datetime(2025, 10, 3, 12, 0, 5)),
    ("2025-10-03T12:00:05.5-0500", datetime(2025, 10, 3, 12, 0, 5, 500000)),
    ("2025-10-03T12:00", datetime(2025, 10, 3, 12, 0, 0)),
])
def test_parse_timestamp_accepts(text, expected):
    assert parse_timestamp(text) == expected


@pytest.mark.parametrize("text", [
    "", "n/a", "12.5", "(PDH-CSV 4.0) (UTC)(0)",
    "13/45/2025 12:00:00",          # impossible date
    "2025-13-03T12:00:00",
    "10/03/2025",                   # date only
    "10/03/2025 12:00:05 PM",       # trailing text
    "\\\\esx01\\Virtual Disk(vm1)\\Commands/sec",
])
def test_parse_timestamp_rejects(text):
    assert parse_timestamp(text) is None


def test_format_timestamp_round_trips():
    for moment in (datetime(2025, 10, 3, 12, 0, 5),
                   datetime(2025, 10, 3, 12, 0, 5, 123000)):
        assert parse_timestamp(format_timestamp(moment)) == moment
    assert format_timestamp(datetime(2025, 10, 3, 12, 0, 5)) == "10/03/2025 12:00:05"


# --------------------------------------------------------------------------
# Extraction with each format
# --------------------------------------------------------------------------

FORMATS = {
    "us": ["10/03/2025 12:00:00", "10/03/2025 12:00:02", "10/03/2025 12:00:04"],
    "us_fractional": ["10/03/2025 12:00:00.123", "10/03/2025 12:00:02.123",
                      "10/03/2025 12:00:04.123"],
    "iso": ["2025-10-03T12:00:00", "2025-10-03T12:00:02", "2025-10-03T12:00:04"],
    "iso_fractional_z": ["2025-10-03T12:00:00.123Z", "2025-10-03T12:00:02.123Z",
                         "2025-10-03T12:00:04.123Z"],
    "iso_space_offset": ["2025-10-03 12:00:00+00:00", "2025-10-03 12:00:02+00:00",
                         "2025-10-03 12:00:04+00:00"],
}


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_extract_column_data_accepts_format(tmp_path, fmt):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS[fmt])

    series = extract_column_data(csv_path, 1)

    assert len(series) == 3, f"{fmt}: expected 3 samples, got {len(series)}"
    assert [value for _ts, value in series] == [1.0, 2.0, 3.0]


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_extract_multiple_columns_accepts_format(tmp_path, fmt):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS[fmt])

    results = extract_multiple_columns(csv_path, [1, 2])

    assert len(results[1]) == len(results[2]) == 3
    assert [value for _ts, value in results[2]] == [10.0, 20.0, 30.0]


def test_fractional_seconds_are_kept_distinct(tmp_path):
    """Samples under one second apart are separate points, not one."""
    csv_path = write_capture(tmp_path / "c.csv", [
        "10/03/2025 12:00:00.100", "10/03/2025 12:00:00.600",
        "10/03/2025 12:00:01.100",
    ])

    series = extract_column_data(csv_path, 1)

    assert len(series) == 3
    assert list(series.data) == [
        datetime(2025, 10, 3, 12, 0, 0, 100000),
        datetime(2025, 10, 3, 12, 0, 0, 600000),
        datetime(2025, 10, 3, 12, 0, 1, 100000),
    ]


def test_samples_are_keyed_by_parsed_datetime(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["iso"])

    series = extract_column_data(csv_path, 1)

    assert all(isinstance(key, datetime) for key in series.data)


def test_equivalent_spellings_share_a_key():
    ts = TimeSeriesData()
    ts.add_point("10/03/2025 12:00:00", 1.0)
    ts.add_point("2025-10-03T12:00:00", 2.0)
    ts.add_point("10/03/2025 12:00:00.000", 3.0)

    assert len(ts) == 1
    assert ts.duplicates == 2
    assert list(ts) == [("10/03/2025 12:00:00", 3.0)]


def test_duplicate_timestamps_are_counted_not_silent(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", [
        "10/03/2025 12:00:00", "10/03/2025 12:00:00", "10/03/2025 12:00:02",
    ])

    series = extract_column_data(csv_path, 1)

    assert len(series) == 2
    assert series.duplicates == 1


def test_add_point_rejects_unparseable_timestamp():
    with pytest.raises(ValueError):
        TimeSeriesData().add_point("not a time", 1.0)


def test_headerless_file_loses_no_sample(tmp_path):
    path = tmp_path / "noheader.csv"
    path.write_text('"10/03/2025 12:00:00","1.5"\n"10/03/2025 12:00:02","2.5"\n')

    series = extract_column_data(str(path), 1)

    assert [value for _ts, value in series] == [1.5, 2.5]


def test_short_row_gives_none_sample(tmp_path, capsys):
    path = tmp_path / "ragged.csv"
    path.write_text(HEADER + '\n"10/03/2025 12:00:00","1","2"\n"10/03/2025 12:00:02"\n')

    series = extract_column_data(str(path), 1)

    assert [value for _ts, value in series] == [1.0, None]
    err = capsys.readouterr().err
    assert "Warning:" in err
    assert "1 data row(s)" in err
    assert "shorter than the header" in err
    assert "3 columns" in err


def test_complete_rows_do_not_warn_about_length(tmp_path, capsys):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["us"])

    extract_column_data(csv_path, 1)

    assert "shorter than the header" not in capsys.readouterr().err


def test_non_timestamp_cells_are_skipped(tmp_path):
    """Bare numbers, counter names and empty cells are not timestamps."""
    path = tmp_path / "mixed.csv"
    path.write_text(
        HEADER + "\n"
        + '"12.5","1","2"\n'
        + '"","",""\n'
        + '"\\\\esx01\\Virtual Disk(vm1)\\Commands/sec","1","2"\n'
        + '"n/a","8","80"\n'
        + '"10/03/2025 12:00:00","7","70"\n'
        + '"10/03/2025 12:00:02","9","90"\n',
        encoding="utf-8",
    )

    series = extract_column_data(str(path), 1)

    assert [value for _ts, value in series] == [7.0, 9.0]


# --------------------------------------------------------------------------
# .data round trip: what the extractor writes the visualizer must read
# --------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_data_file_round_trip(tmp_path, fmt):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS[fmt])
    out = tmp_path / "col_1.data"

    extract_and_save(csv_path, 1, str(out))
    timestamps, values = load_data_file(str(out))

    assert len(timestamps) == 3, f"{fmt}: visualizer dropped samples"
    assert values == [1.0, 2.0, 3.0]
    assert timestamps[1] - timestamps[0] == (
        parse_timestamp(FORMATS[fmt][1]) - parse_timestamp(FORMATS[fmt][0])
    )


# --------------------------------------------------------------------------
# Zero samples must fail loudly
# --------------------------------------------------------------------------

UNRECOGNISED = ["20251003-120000", "20251003-120002"]


def test_extract_column_data_raises_when_no_timestamps(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    with pytest.raises(NoSamplesError) as excinfo:
        extract_column_data(csv_path, 1)

    message = str(excinfo.value)
    assert "No data points" in message
    assert "20251003-120000" in message, "error should show the offending cell"
    assert "MM/DD/YYYY" in message and "YYYY-MM-DD" in message


def test_extract_multiple_columns_raises_when_no_timestamps(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    with pytest.raises(NoSamplesError):
        extract_multiple_columns(csv_path, [1, 2])


def test_no_samples_error_is_a_value_error(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    with pytest.raises(ValueError):
        extract_column_data(csv_path, 1)


def test_header_only_file_raises(tmp_path):
    path = tmp_path / "header_only.csv"
    path.write_text(HEADER + "\n")

    with pytest.raises(NoSamplesError):
        extract_column_data(str(path), 1)


def test_empty_file_raises(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("")

    with pytest.raises(NoSamplesError):
        extract_column_data(str(path), 0)


# --------------------------------------------------------------------------
# Column bounds
# --------------------------------------------------------------------------

@pytest.mark.parametrize("bad_index", [3, 99, -1])
def test_out_of_range_column_raises(tmp_path, bad_index):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["us"])

    with pytest.raises(ColumnIndexError) as excinfo:
        extract_column_data(csv_path, bad_index)

    assert str(bad_index) in str(excinfo.value)
    assert "3 columns" in str(excinfo.value)


def test_out_of_range_column_in_batch_raises(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["us"])

    with pytest.raises(ColumnIndexError):
        extract_multiple_columns(csv_path, [1, 7])


def test_last_column_is_in_range(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["us"])

    assert len(extract_column_data(csv_path, 2)) == 3


# --------------------------------------------------------------------------
# CLI and report scripts: exit status
# --------------------------------------------------------------------------

def run_script(args, cwd):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                          timeout=120)


def batch_cli(csv_path, *columns, cwd):
    return run_script(
        [sys.executable, str(ROOT / "scripts" / "extract_columns_batch.py"),
         "--quiet", str(csv_path)] + [str(c) for c in columns], cwd)


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_batch_cli_succeeds_for_each_format(tmp_path, fmt):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS[fmt])

    result = batch_cli(csv_path, 1, 2, cwd=tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "col_1.data").read_text().count("\n") == 3


def test_batch_cli_exits_non_zero_when_no_samples(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    result = batch_cli(csv_path, 1, cwd=tmp_path)

    assert result.returncode != 0
    assert "No data points" in result.stderr
    assert not (tmp_path / "col_1.data").exists(), "no empty .data file"


def test_batch_cli_exits_non_zero_for_out_of_range_column(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS["us"])

    result = batch_cli(csv_path, 1, 50, cwd=tmp_path)

    assert result.returncode != 0
    assert "out of range" in result.stdout + result.stderr


def describe_web(csv_path, cwd):
    return run_script(["bash", str(ROOT / "scripts" / "describe_extop_web.sh"),
                       str(csv_path)], cwd)


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_describe_web_reports_data_points_for_each_format(tmp_path, fmt):
    csv_path = write_capture(tmp_path / "c.csv", FORMATS[fmt])

    result = describe_web(csv_path, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    line = [l for l in result.stdout.splitlines() if "Data points" in l][0]
    assert line.split(":")[-1].strip() == "3"
    assert "Duration" in result.stdout and "4 seconds" in result.stdout


def test_describe_web_fails_when_no_samples(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    result = describe_web(csv_path, tmp_path)

    assert result.returncode != 0
    assert "no data points" in result.stderr.lower()
    assert "Data points" not in result.stdout


def describe_cli(csv_path, cwd):
    return run_script(["bash", str(ROOT / "scripts" / "describe_extop.sh"),
                       str(csv_path)], cwd)


def test_describe_cli_fails_when_no_samples(tmp_path):
    """The interactive describe script also exits before the prompt."""
    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    result = describe_cli(csv_path, tmp_path)

    assert result.returncode != 0
    assert "no data points" in result.stderr.lower()


def test_web_app_reports_failure_when_no_samples(tmp_path):
    """app.run_describe_script (the web/JSON path) turns that into success=False."""
    pytest.importorskip("flask")
    sys.path.insert(0, str(ROOT))
    import app as web_app

    csv_path = write_capture(tmp_path / "c.csv", UNRECOGNISED)

    result = web_app.run_describe_script(csv_path, ROOT / "scripts",
                                         "describe_extop_web.sh")

    assert result["success"] is False
    assert "no data points" in result["error"].lower()
