"""
Tests for esxtop_visualizer.extractor module.
"""

import pytest
import sys
from pathlib import Path

# Add src to path for testing
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from esxtop_visualizer.extractor import (
    TimeSeriesData,
    extract_column_data,
    save_time_series,
    extract_and_save,
)


def test_time_series_data_creation():
    """Test TimeSeriesData class basic functionality."""
    ts = TimeSeriesData()
    assert len(ts) == 0

    ts.add_point("01/01/2024 12:00:00", 42.5)
    assert len(ts) == 1

    ts.add_point("01/01/2024 12:00:05", 45.2)
    assert len(ts) == 2


def test_time_series_data_iteration():
    """Test TimeSeriesData iteration."""
    ts = TimeSeriesData()
    ts.add_point("01/01/2024 12:00:00", 42.5)
    ts.add_point("01/01/2024 12:00:05", 45.2)

    data_points = list(ts)
    assert len(data_points) == 2
    assert data_points[0] == ("01/01/2024 12:00:00", 42.5)
    assert data_points[1] == ("01/01/2024 12:00:05", 45.2)


def test_time_series_data_with_none_values():
    """Test TimeSeriesData handles None values."""
    ts = TimeSeriesData()
    ts.add_point("01/01/2024 12:00:00", 42.5)
    ts.add_point("01/01/2024 12:00:05", None)
    ts.add_point("01/01/2024 12:00:10", 45.2)

    assert len(ts) == 3
    data_points = list(ts)
    assert data_points[1][1] is None


def test_extract_column_data_file_not_found():
    """Test that extract_column_data raises FileNotFoundError for missing files."""
    with pytest.raises(FileNotFoundError):
        extract_column_data("nonexistent_file.csv", 0)


from tests.conftest import FIXTURES_DIR  # noqa: E402

STANDARD_US_CSV = FIXTURES_DIR / "standard_us.csv"
SHORT_ROWS_CSV = FIXTURES_DIR / "short_rows.csv"
DUPLICATE_TS_CSV = FIXTURES_DIR / "duplicate_timestamps.csv"
MILLISECOND_CSV = FIXTURES_DIR / "millisecond_timestamps.csv"
ISO_CSV = FIXTURES_DIR / "iso_timestamps.csv"

# Column 2 values are identical across the US / millisecond / ISO fixtures.
COL2_VALUES = [2.00, 2.25, 2.50, 2.75, 3.00, 3.25]


def _extractor_recognizes(timestamp: str) -> bool:
    """True when the extractor treats ``timestamp`` as a timestamp cell.

    Current main only matches ``MM/DD/YYYY HH:MM:SS``. Issue #35 / PR #30
    adds ``parse_timestamp`` (fractional seconds and ISO 8601). These
    committed fixtures are the regression net for that change, so the
    assertions below accept both behaviours until #35 lands.
    """
    try:
        from esxtop_visualizer.extractor import parse_timestamp
    except ImportError:
        parse_timestamp = None
    else:
        return parse_timestamp(timestamp) is not None

    from esxtop_visualizer.extractor import TIMESTAMP_PATTERN
    return bool(TIMESTAMP_PATTERN.fullmatch(timestamp))


def test_extract_column_data_with_sample_csv():
    """Extractor reads standard US timestamps and values from the committed fixture."""
    # Column 2 is Virtual Disk(VM0:scsi0:0)\Average MilliSec/Write
    series = extract_column_data(str(STANDARD_US_CSV), 2)
    points = list(series)

    assert len(series) == 6
    assert [ts for ts, _ in points] == [
        "11/01/2026 10:00:00",
        "11/01/2026 10:00:02",
        "11/01/2026 10:00:04",
        "11/01/2026 10:00:06",
        "11/01/2026 10:00:08",
        "11/01/2026 10:00:10",
    ]
    assert [value for _, value in points] == [2.00, 2.25, 2.50, 2.75, 3.00, 3.25]


def test_extract_column_data_short_rows():
    """Rows shorter than the header yield None for missing cells (current behaviour)."""
    # Column 5 is present on complete rows and missing on the short ones.
    series = extract_column_data(str(SHORT_ROWS_CSV), 5)
    points = list(series)

    assert [ts for ts, _ in points] == [
        "11/01/2026 10:00:00",
        "11/01/2026 10:00:02",
        "11/01/2026 10:00:04",
        "11/01/2026 10:00:06",
    ]
    assert [value for _, value in points] == [5.00, None, 5.50, None]

    # A column that is present even on the short (but not empty) row.
    present = list(extract_column_data(str(SHORT_ROWS_CSV), 1))
    assert [value for _, value in present] == [1.00, 1.50, 1.50, None]


@pytest.mark.parametrize(
    "csv_path, sample_ts, expected_us_timestamps",
    [
        (
            MILLISECOND_CSV,
            "11/01/2026 10:00:00.123",
            [
                "11/01/2026 10:00:00.123000",
                "11/01/2026 10:00:02.123000",
                "11/01/2026 10:00:04.123000",
                "11/01/2026 10:00:06.123000",
                "11/01/2026 10:00:08.123000",
                "11/01/2026 10:00:10.123000",
            ],
        ),
        (
            ISO_CSV,
            "2026-11-01T10:00:00",
            [
                "11/01/2026 10:00:00",
                "11/01/2026 10:00:02",
                "11/01/2026 10:00:04",
                "11/01/2026 10:00:06",
                "11/01/2026 10:00:08",
                "11/01/2026 10:00:10",
            ],
        ),
    ],
    ids=["millisecond", "iso"],
)
def test_extract_column_data_extended_timestamp_fixtures(
    csv_path, sample_ts, expected_us_timestamps
):
    """Millisecond and ISO fixtures extract the same column-2 values as the US fixture.

    On current main the extractor does not recognise these spellings, so the
    series is empty. After #35 the values are returned and timestamps are
    normalised to ``MM/DD/YYYY HH:MM:SS[.ffffff]``.
    """
    series = extract_column_data(str(csv_path), 2)
    points = list(series)

    if not _extractor_recognizes(sample_ts):
        assert points == []
        return

    assert [value for _, value in points] == COL2_VALUES
    assert [ts for ts, _ in points] == expected_us_timestamps


def test_extract_column_data_duplicate_timestamps():
    """Duplicate timestamps overwrite earlier values (OrderedDict, last write wins)."""
    series = extract_column_data(str(DUPLICATE_TS_CSV), 1)
    points = list(series)

    assert len(series) == 3
    assert points == [
        ("11/01/2026 10:00:00", 9.00),
        ("11/01/2026 10:00:02", 2.00),
        ("11/01/2026 10:00:04", 3.00),
    ]


def test_save_time_series_to_file(tmp_path):
    """save_time_series writes 'timestamp: value' lines and NaN for missing samples."""
    ts = TimeSeriesData()
    ts.add_point("11/01/2026 10:00:00", 2.5)
    ts.add_point("11/01/2026 10:00:02", None)
    ts.add_point("11/01/2026 10:00:04", 3.0)

    output = tmp_path / "sample.data"
    save_time_series(ts, str(output))

    assert output.read_text(encoding="utf-8") == (
        "11/01/2026 10:00:00: 2.5\n"
        "11/01/2026 10:00:02: NaN\n"
        "11/01/2026 10:00:04: 3.0\n"
    )


def test_extract_and_save_integration(tmp_path):
    """extract_and_save writes a .data (and optional .meta) file from a fixture CSV."""
    output = tmp_path / "col_2.data"
    title = "VM0:scsi0:0 - Average MilliSec/Write"
    written = extract_and_save(
        str(STANDARD_US_CSV),
        2,
        output_file=str(output),
        column_title=title,
    )

    assert written == str(output)
    lines = output.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "11/01/2026 10:00:00: 2.0"
    assert lines[-1] == "11/01/2026 10:00:10: 3.25"
    assert len(lines) == 6
    assert (tmp_path / "col_2.meta").read_text(encoding="utf-8") == title


# ---------------------------------------------------------------------------
# Min / max / average statistics helper
#
# The helper is looked up through tests.conftest.get_stats_callable(), which
# accepts any of several plausible names and return shapes; see the contract
# note in tests/conftest.py.
# ---------------------------------------------------------------------------

from tests.conftest import (  # noqa: E402
    expected_stats,
    stats_triple,
    write_stats_csv,
)


def test_series_stats_plain_numeric_series():
    """min, max and average over a series with no missing samples."""
    minimum, maximum, average = stats_triple([4.0, 8.0, 6.0])

    assert minimum == pytest.approx(4.0)
    assert maximum == pytest.approx(8.0)
    assert average == pytest.approx(6.0)


def test_series_stats_excludes_none_samples():
    """[None, 4.0, None, 6.0] -> min 4.0, max 6.0, avg 5.0 (not 2.5, not 0.0)."""
    minimum, maximum, average = stats_triple([None, 4.0, None, 6.0])

    assert minimum == pytest.approx(4.0), (
        f"min is {minimum}; None samples must be skipped, not read as 0.0"
    )
    assert maximum == pytest.approx(6.0)
    assert average == pytest.approx(5.0), (
        f"average is {average}; None samples must be excluded from the sample "
        f"count (5.0), not averaged in as zero (2.5)"
    )


def test_series_stats_single_sample_series():
    """A one-sample series reports that sample as min, max and average."""
    minimum, maximum, average = stats_triple([42.5])

    assert minimum == pytest.approx(42.5)
    assert maximum == pytest.approx(42.5)
    assert average == pytest.approx(42.5)


def test_series_stats_leading_and_trailing_none_do_not_shift_extremes():
    """The extremes come from the numeric samples, wherever they sit."""
    minimum, maximum, average = stats_triple([None, 7.0, 1.0, 9.0, None])

    assert minimum == pytest.approx(1.0)
    assert maximum == pytest.approx(9.0)
    assert average == pytest.approx((7.0 + 1.0 + 9.0) / 3)


def test_series_stats_over_extracted_column_skips_non_numeric_cells(tmp_path):
    """Stats over a series straight out of extract_multiple_columns().

    Blank and non-numeric cells come back as None and must not drag the
    statistics towards zero.
    """
    from esxtop_visualizer.extractor import extract_multiple_columns

    series = [("vm1", "scsi0:1", "Average MilliSec/Write", ["", 4.0, "-", 6.0])]
    csv_path = write_stats_csv(tmp_path / "gaps.csv", series=series, noise=[])

    extracted = extract_multiple_columns(str(csv_path), [1])[1]
    values = [value for _timestamp, value in extracted]
    assert values.count(None) == 2, f"fixture did not produce None samples: {values}"

    minimum, maximum, average = stats_triple(values)

    assert (minimum, maximum, average) == pytest.approx(
        expected_stats(["", 4.0, "-", 6.0])
    )
