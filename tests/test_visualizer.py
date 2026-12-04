"""
Tests for esxtop_visualizer.visualizer module.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

# Headless backend before any matplotlib import the module may trigger.
os.environ.setdefault("MPLBACKEND", "Agg")

# Add src to path for testing
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from esxtop_visualizer.visualizer import (
    counter_from_title,
    generate_output_filename,
    generate_title,
    load_data_file,
    parse_figsize,
    plot_time_series,
    resolve_output_format,
    unit_for_counter,
    visualize,
    y_axis_label,
)


FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "quickstart.csv"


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


def test_generate_output_filename_respects_format():
    assert generate_output_filename("col_456.data", fmt="svg") == "esxtop_col_456.svg"
    assert generate_output_filename("my_data.data", fmt="svg") == "my_data.svg"


def test_load_data_file_not_found():
    """Test that load_data_file raises FileNotFoundError for missing files."""
    with pytest.raises(FileNotFoundError):
        load_data_file("nonexistent_file.data")


@pytest.mark.parametrize(
    "title,expected",
    [
        ("VM0:scsi0:0 - Average MilliSec/Write", "Average MilliSec/Write"),
        ("Average MilliSec/Read", "Average MilliSec/Read"),
        ("Commands/sec", "Commands/sec"),
        ("KBps", "KBps"),
        ("Read Throughput", "Read Throughput"),
        ("My Custom Title", None),
        ("Column 10 Data Over Time", None),
        (None, None),
        ("", None),
    ],
)
def test_counter_from_title(title, expected):
    assert counter_from_title(title) == expected


@pytest.mark.parametrize(
    "counter,unit",
    [
        ("Average MilliSec/Write", "ms"),
        ("Average Driver MilliSec/Read", "ms"),
        ("Commands/sec", "/sec"),
        ("Reads/sec", "/sec"),
        ("MBytes Read/sec", "MB/s"),
        ("MBytes Written/sec", "MB/s"),
        ("KBytes Transmitted/sec", "KB/s"),
        ("KBps", "KB/s"),
        ("KB/sec", "KB/s"),
        ("Read KBps", "KB/s"),
        ("MBps", "MB/s"),
        ("MB/sec", "MB/s"),
        ("MBWritten/sec", "MB/s"),
        ("MBRead/sec", "MB/s"),
        ("Mbits Transmitted/sec", "Mb/s"),
        ("%RDY", "%"),
        ("% Used", "%"),
        ("Outstanding I/Os", "I/Os"),
        ("Used", None),
        ("Memory Overcommit (1 min Avg)", None),
    ],
)
def test_unit_for_counter(counter, unit):
    assert unit_for_counter(counter) == unit


def test_y_axis_label_includes_counter_and_unit():
    label = y_axis_label("VM0:scsi0:0 - Average MilliSec/Write")
    assert "Average MilliSec/Write" in label
    assert "(ms)" in label
    assert "Value" not in label


def test_y_axis_label_commands_per_sec():
    label = y_axis_label(counter="Commands/sec")
    assert "Commands/sec" in label
    assert "/sec" in label


def test_y_axis_label_fallback_and_scale():
    assert y_axis_label("My Custom Title") == "Value"
    assert y_axis_label("My Custom Title", scale=100.0) == "Value × 100.0"
    assert y_axis_label("VM0:scsi0:0 - Average MilliSec/Write", scale=100.0).endswith(" × 100.0")
    assert "(ms)" in y_axis_label("VM0:scsi0:0 - Average MilliSec/Write", scale=100.0)


def test_parse_figsize_and_format_helpers():
    assert parse_figsize("12x6") == (12.0, 6.0)
    assert parse_figsize("8,4") == (8.0, 4.0)
    with pytest.raises(ValueError, match="WIDTHxHEIGHT"):
        parse_figsize("wide")
    with pytest.raises(ValueError, match="positive"):
        parse_figsize("0x6")
    assert resolve_output_format(output_file="chart.svg") == "svg"
    assert resolve_output_format(output_file="chart.png") == "png"
    assert resolve_output_format(fmt="SVG") == "svg"
    assert resolve_output_format() == "png"
    # An explicit format wins over the suffix.
    assert resolve_output_format(output_file="chart.png", fmt="svg") == "svg"
    with pytest.raises(ValueError, match="unsupported format"):
        resolve_output_format(fmt="pdf")
    with pytest.raises(ValueError, match="unsupported format"):
        resolve_output_format(output_file="chart.pdf")


def _write_fixture(tmp_path, name="col_10.data"):
    data_file = tmp_path / name
    data_file.write_text(
        "11/01/2026 10:00:00: 10.0\n"
        "11/01/2026 10:00:05: 10.25\n"
        "11/01/2026 10:00:10: 10.5\n"
        "11/01/2026 10:00:15: 10.75\n"
    )
    data_file.with_suffix(".meta").write_text("VM0:scsi0:0 - Average MilliSec/Write\n")
    return data_file


def test_load_data_file_with_sample_data(tmp_path):
    data_file = _write_fixture(tmp_path)
    timestamps, values = load_data_file(str(data_file))
    assert [v for v in values] == [10.0, 10.25, 10.5, 10.75]
    assert all(isinstance(ts, datetime) for ts in timestamps)
    assert timestamps[0] == datetime(2026, 11, 1, 10, 0, 0)


def test_load_data_file_with_scaling(tmp_path):
    data_file = _write_fixture(tmp_path)
    _, values = load_data_file(str(data_file), scale=10.0)
    assert values == [100.0, 102.5, 105.0, 107.5]


def test_plot_time_series_empty_data():
    with pytest.raises(ValueError, match="No data to plot"):
        plot_time_series([], [], "Empty", show=False)


def _axes(fig):
    assert fig.axes, "expected a plotted axes"
    return fig.axes[0]


def test_plot_labels_use_counter_unit_and_timestamp(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_fixture(tmp_path)
    png = tmp_path / "chart.png"
    fig = visualize(str(data_file), output_file=str(png), show=False)
    ax = _axes(fig)
    assert ax.get_xlabel() == "Timestamp"
    assert "Average MilliSec/Write" in ax.get_ylabel()
    assert "(ms)" in ax.get_ylabel()
    assert "Value" not in ax.get_ylabel()
    # X data is the CSV timestamps, not a numeric index.
    xdata = list(ax.get_lines()[0].get_xdata())
    assert len(xdata) == 4
    first = xdata[0]
    if hasattr(first, "to_pydatetime"):
        first = first.to_pydatetime()
    assert getattr(first, "year", None) == 2026 or str(first).startswith("2026")


def test_plot_draws_annotated_reference_lines(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_fixture(tmp_path)
    fig = visualize(str(data_file), output_file=str(tmp_path / "with.png"), show=False)
    ax = _axes(fig)
    # One series line plus min, max and average.
    assert len(ax.get_lines()) >= 4
    annotations = " ".join(t.get_text() for t in ax.texts)
    assert "Max 10.75" in annotations
    assert "Min 10.00" in annotations
    assert "Avg 10.38" in annotations
    hline_ys = sorted({round(float(line.get_ydata()[0]), 4) for line in ax.get_lines()[1:]})
    assert hline_ys == [10.0, 10.375, 10.75]


def test_plot_can_hide_reference_lines(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_fixture(tmp_path)
    fig = visualize(
        str(data_file),
        output_file=str(tmp_path / "plain.png"),
        show=False,
        reference_lines=False,
    )
    ax = _axes(fig)
    assert len(ax.get_lines()) == 1
    assert not any("Max" in t.get_text() for t in ax.texts)


def test_plot_writes_png_and_svg(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_fixture(tmp_path)
    png = tmp_path / "chart.png"
    svg = tmp_path / "chart.svg"
    visualize(str(data_file), output_file=str(png), show=False, fmt="png")
    visualize(str(data_file), output_file=str(svg), show=False, fmt="svg")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    svg_text = svg.read_text(encoding="utf-8")
    assert "<svg" in svg_text
    assert "Average MilliSec/Write" in svg_text
    assert "Timestamp" in svg_text


def test_plot_respects_figsize(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_fixture(tmp_path)
    png = tmp_path / "small.png"
    visualize(str(data_file), output_file=str(png), show=False, size="8x4")
    import struct

    header = png.read_bytes()
    width, height = struct.unpack(">II", header[16:24])
    assert width == 800
    assert height == 400


def test_visualize_from_quickstart_fixture(tmp_path):
    pytest.importorskip("matplotlib")
    from esxtop_visualizer.extractor import extract_and_save

    data_file = extract_and_save(
        str(FIXTURE_CSV),
        10,
        output_file=str(tmp_path / "col_10.data"),
        column_title="VM0:scsi0:0 - Average MilliSec/Write",
    )
    fig = visualize(data_file, output_file=str(tmp_path / "out.png"), show=False)
    ax = _axes(fig)
    assert ax.get_xlabel() == "Timestamp"
    assert "Average MilliSec/Write (ms)" == ax.get_ylabel()


# --- Round trip from the committed timestamp-format fixtures -----------------
# Fixture CSV -> extractor .data file -> load_data_file -> PNG. The sample-data,
# scaling, empty-series and PNG-output cases are covered above.

import matplotlib.pyplot as plt  # noqa: E402

from esxtop_visualizer.extractor import extract_and_save  # noqa: E402
from tests.support.fixture_csvs import FIXTURES_DIR  # noqa: E402

ROUND_TRIP_FIXTURES = {
    "us": FIXTURES_DIR / "standard_us.csv",
    "millisecond": FIXTURES_DIR / "millisecond_timestamps.csv",
    "iso": FIXTURES_DIR / "iso_timestamps.csv",
}

COL2_VALUES = [2.00, 2.25, 2.50, 2.75, 3.00, 3.25]


def _extracted_data_file(tmp_path, csv_path, column_index=2):
    """Extract a committed fixture column to a .data file in tmp_path."""
    output = tmp_path / f"col_{column_index}.data"
    extract_and_save(
        str(csv_path),
        column_index,
        output_file=str(output),
        column_title="VM0:scsi0:0 - Average MilliSec/Write",
    )
    return output


@pytest.mark.parametrize("label", ["us", "millisecond", "iso"])
def test_plot_time_series_round_trip_timestamp_fixtures(tmp_path, label):
    """Round-trip each committed timestamp fixture: CSV -> .data -> PNG."""
    data_file = _extracted_data_file(tmp_path, ROUND_TRIP_FIXTURES[label])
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

    micro = 123000 if label == "millisecond" else 0
    assert values == COL2_VALUES
    assert len(timestamps) == 6
    assert timestamps[0] == datetime(2026, 11, 1, 10, 0, 0, micro)
    assert timestamps[-1] == datetime(2026, 11, 1, 10, 0, 10, micro)
    assert png.stat().st_size > 0
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    # The companion .meta title wins over the filename.
    assert generate_title(str(data_file)) == "VM0:scsi0:0 - Average MilliSec/Write"
