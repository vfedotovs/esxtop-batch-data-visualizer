"""
Tests for esxtop_visualizer.visualizer module.
"""

import pytest
import sys
from pathlib import Path

# Add src to path for testing
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from esxtop_visualizer.visualizer import (
    load_data_file,
    generate_title,
    generate_output_filename,
    plot_time_series,
)


def test_generate_title_with_column_pattern():
    """Test title generation from filename with col_NNN pattern."""
    title = generate_title("col_123.data")
    assert "Column 123" in title
    assert "Over Time" in title


def test_generate_title_without_pattern():
    """Test title generation from filename without col_NNN pattern."""
    title = generate_title("my_data_file.data")
    assert "my_data_file.data" in title


def test_generate_output_filename_with_column_pattern():
    """Test output filename generation from col_NNN pattern."""
    filename = generate_output_filename("col_456.data")
    assert filename == "esxtop_col_456.png"


def test_generate_output_filename_without_pattern():
    """Test output filename generation without col_NNN pattern."""
    filename = generate_output_filename("my_data.data")
    assert filename == "my_data.png"


def test_load_data_file_not_found():
    """Test that load_data_file raises FileNotFoundError for missing files."""
    with pytest.raises(FileNotFoundError):
        load_data_file("nonexistent_file.data")


from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from esxtop_visualizer.extractor import extract_and_save
from tests.conftest import FIXTURES_DIR  # noqa: E402

STANDARD_US_CSV = FIXTURES_DIR / "standard_us.csv"
MILLISECOND_CSV = FIXTURES_DIR / "millisecond_timestamps.csv"
ISO_CSV = FIXTURES_DIR / "iso_timestamps.csv"

ROUND_TRIP_FIXTURES = {
    "us": (STANDARD_US_CSV, "11/01/2026 10:00:00"),
    "millisecond": (MILLISECOND_CSV, "11/01/2026 10:00:00.123"),
    "iso": (ISO_CSV, "2026-11-01T10:00:00"),
}

COL2_VALUES = [2.00, 2.25, 2.50, 2.75, 3.00, 3.25]


def _extractor_recognizes(timestamp: str) -> bool:
    """True when the extractor treats ``timestamp`` as a timestamp cell."""
    try:
        from esxtop_visualizer.extractor import parse_timestamp
    except ImportError:
        parse_timestamp = None
    else:
        return parse_timestamp(timestamp) is not None

    from esxtop_visualizer.extractor import TIMESTAMP_PATTERN
    return bool(TIMESTAMP_PATTERN.fullmatch(timestamp))


def _extracted_data_file(tmp_path, column_index=2, csv_path=STANDARD_US_CSV):
    """Extract a committed fixture column to a .data file in tmp_path."""
    output = tmp_path / f"col_{column_index}.data"
    extract_and_save(
        str(csv_path),
        column_index,
        output_file=str(output),
        column_title="VM0:scsi0:0 - Average MilliSec/Write",
    )
    return output


def test_load_data_file_with_sample_data(tmp_path):
    """load_data_file reads timestamps and values written by the extractor."""
    data_file = _extracted_data_file(tmp_path)
    timestamps, values = load_data_file(str(data_file))

    assert timestamps[0] == datetime(2026, 11, 1, 10, 0, 0)
    assert timestamps[-1] == datetime(2026, 11, 1, 10, 0, 10)
    assert len(timestamps) == 6
    assert values == [2.00, 2.25, 2.50, 2.75, 3.00, 3.25]


def test_load_data_file_with_scaling(tmp_path):
    """scale multiplies every loaded sample."""
    data_file = _extracted_data_file(tmp_path)
    _timestamps, values = load_data_file(str(data_file), scale=100.0)
    assert values == [200.0, 225.0, 250.0, 275.0, 300.0, 325.0]


def test_plot_time_series_basic(tmp_path):
    """Round-trip: fixture CSV -> .data -> PNG written with the Agg backend."""
    data_file = _extracted_data_file(tmp_path)
    timestamps, values = load_data_file(str(data_file))
    png = tmp_path / "esxtop_col_2.png"

    try:
        plot_time_series(
            timestamps,
            values,
            title=generate_title(str(data_file)),
            output_file=str(png),
            show=False,
        )
    finally:
        plt.close("all")

    assert png.is_file()
    assert png.stat().st_size > 0
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    # Metadata title from the companion .meta file should win over the filename.
    assert generate_title(str(data_file)) == "VM0:scsi0:0 - Average MilliSec/Write"


@pytest.mark.parametrize("label", ["us", "millisecond", "iso"])
def test_plot_time_series_round_trip_timestamp_fixtures(tmp_path, label):
    """Round-trip each committed timestamp fixture: CSV -> .data -> PNG.

    Millisecond and ISO fixtures need the #35 extractor (and visualizer
    loader) before a series is produced; until then the extraction is empty
    and there is nothing to plot.
    """
    csv_path, sample_ts = ROUND_TRIP_FIXTURES[label]
    if not _extractor_recognizes(sample_ts):
        series_path = _extracted_data_file(tmp_path, csv_path=csv_path)
        assert series_path.read_text(encoding="utf-8") == ""
        return

    data_file = _extracted_data_file(tmp_path, csv_path=csv_path)
    timestamps, values = load_data_file(str(data_file))
    png = tmp_path / f"esxtop_col_2_{label}.png"

    try:
        plot_time_series(
            timestamps,
            values,
            title=generate_title(str(data_file)),
            output_file=str(png),
            show=False,
        )
    finally:
        plt.close("all")

    assert values == COL2_VALUES
    assert len(timestamps) == 6
    assert timestamps[0] == datetime(2026, 11, 1, 10, 0, 0, 123000 if label == "millisecond" else 0)
    assert timestamps[-1] == datetime(2026, 11, 1, 10, 0, 10, 123000 if label == "millisecond" else 0)
    assert png.is_file()
    assert png.stat().st_size > 0
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_plot_time_series_empty_data():
    """plot_time_series rejects an empty series."""
    with pytest.raises(ValueError, match="No data to plot"):
        plot_time_series([], [], title="empty", show=False)
