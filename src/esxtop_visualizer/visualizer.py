"""
Visualization module for esxtop time series data.

This module provides utilities to load and plot time series data
extracted from esxtop batch exports.
"""

import os
import re
import sys
from datetime import datetime
from typing import List, Optional, Tuple

from .extractor import parse_timestamp

# Default chart size in inches (matplotlib figsize). Overridable from the CLI
# and the Makefile via --size / --width / --height, or SIZE / WIDTH / HEIGHT.
DEFAULT_FIGSIZE = (12.0, 6.0)
SUPPORTED_FORMATS = ("png", "svg")

# Counter-name patterns → a short unit for the y-axis label. First match wins.
_UNIT_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"millisec", re.I), "ms"),
    (re.compile(r"microsec|µs|\busec\b", re.I), "µs"),
    (re.compile(r"mbytes.*(/s(ec)?)|mb/?s(?:ec)?\b|mbps\b|mbwritten|mbread", re.I), "MB/s"),
    (re.compile(r"kbytes.*(/s(ec)?)|kb/?s(?:ec)?\b|kbps\b", re.I), "KB/s"),
    (re.compile(r"gbytes.*(/s(ec)?)|gb/?s(?:ec)?\b|gbps\b", re.I), "GB/s"),
    (re.compile(r"mbits.*(/s(ec)?)", re.I), "Mb/s"),
    (re.compile(r"kbits.*(/s(ec)?)", re.I), "Kb/s"),
    (re.compile(r"/sec|/s\b", re.I), "/sec"),
    (re.compile(r"%"), "%"),
    (re.compile(r"outstanding\s+i/os|\bi/os\b", re.I), "I/Os"),
]

# A title that contains one of these is treated as a bare counter name when
# there is no " - " separator (so a custom title like "My Chart" stays generic).
_COUNTER_HINT = re.compile(
    r"millisec|/sec|mbytes|kbytes|gbytes|mbits|kbits|%|i/os|kbps|mbps|gbps|throughput|mbwritten|mbread",
    re.I,
)


def load_data_file(data_file: str, scale: float = 1.0) -> Tuple[List[datetime], List[float]]:
    """Load and parse time series data from .data file.

    Parses files in "timestamp: value" format and applies optional scaling.

    Args:
        data_file: Path to .data file with "timestamp: value" format
        scale: Scaling factor to apply to values (default: 1.0)

    Returns:
        Tuple of (timestamps, values) as lists

    Raises:
        FileNotFoundError: If data file doesn't exist
        ValueError: If no valid data points found

    Example:
        >>> timestamps, values = load_data_file("col_100.data", scale=100.0)
        >>> print(f"Loaded {len(timestamps)} data points")
    """
    timestamps = []
    values = []
    skipped = 0

    try:
        with open(data_file, 'r') as f:
            for line in f:
                try:
                    ts, val = line.strip().split(": ")
                    dt = parse_timestamp(ts)
                    if dt is None:
                        raise ValueError(ts)
                    val = float(val) * scale
                    timestamps.append(dt)
                    values.append(val)
                except (ValueError, IndexError):
                    skipped += 1
                    continue

        if skipped > 0:
            print(f"Warning: Skipped {skipped} malformed lines", file=sys.stderr)

        if not timestamps:
            raise ValueError("No valid data points found in file")

        return timestamps, values

    except FileNotFoundError:
        raise FileNotFoundError(f"Data file '{data_file}' not found")


def load_metadata(data_file: str) -> Optional[str]:
    """Load metadata title from companion .meta file if it exists.

    Args:
        data_file: Path to .data file

    Returns:
        Title from .meta file, or None if file doesn't exist

    Example:
        >>> title = load_metadata("col_123.data")
        >>> print(title)
        'VM:scsi0:2 - Average MilliSec/Write'
    """
    base = os.path.splitext(data_file)[0]
    meta_file = f"{base}.meta"

    try:
        with open(meta_file, 'r') as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def generate_title(data_file: str, custom_title: Optional[str] = None) -> str:
    """Generate chart title from metadata or filename.

    Priority: custom_title > .meta file > filename pattern

    Args:
        data_file: Input filename
        custom_title: Optional custom title to override everything

    Returns:
        Chart title string

    Example:
        >>> generate_title("col_123.data")
        'VM:scsi0:2 - Average MilliSec/Write'  # From .meta file if exists
        >>> generate_title("col_123.data", "My Custom Title")
        'My Custom Title'
    """
    # Priority 1: Custom title
    if custom_title:
        return custom_title

    # Priority 2: Metadata file
    metadata_title = load_metadata(data_file)
    if metadata_title:
        return metadata_title

    # Priority 3: Extract from filename
    match = re.search(r'col_(\d+)', data_file)
    if match:
        return f"Column {match.group(1)} Data Over Time"

    # Fallback: Use filename
    return f"Data from {data_file}"


def generate_output_filename(data_file: str, fmt: str = "png") -> str:
    """Generate default output filename from input filename.

    Args:
        data_file: Input filename
        fmt: Image format suffix without a dot (default: png)

    Returns:
        Output filename with the requested suffix

    Example:
        >>> generate_output_filename("col_123.data")
        'esxtop_col_123.png'
        >>> generate_output_filename("col_123.data", fmt="svg")
        'esxtop_col_123.svg'
    """
    fmt = resolve_output_format(fmt=fmt)
    match = re.search(r'col_(\d+)', data_file)
    if match:
        return f"esxtop_col_{match.group(1)}.{fmt}"
    if data_file.endswith('.data'):
        return data_file[:-5] + f".{fmt}"
    return os.path.splitext(data_file)[0] + f".{fmt}"


def counter_from_title(title: Optional[str]) -> Optional[str]:
    """Extract a performance-counter name from a chart title or .meta string.

    Titles written by the extractor look like ``VM:scsi0:0 - Average MilliSec/Write``.
    A bare counter name (one that already contains a unit hint) is returned as-is.
    """
    if not title:
        return None
    text = title.strip()
    if not text:
        return None
    if " - " in text:
        return text.rsplit(" - ", 1)[1].strip() or None
    if _COUNTER_HINT.search(text):
        return text
    return None


def unit_for_counter(counter: Optional[str]) -> Optional[str]:
    """Return a short unit for an esxtop counter name, or None if unknown."""
    if not counter:
        return None
    for pattern, unit in _UNIT_RULES:
        if pattern.search(counter):
            return unit
    return None


def y_axis_label(
    title: Optional[str] = None,
    scale: float = 1.0,
    counter: Optional[str] = None,
) -> str:
    """Build a y-axis label from the counter name and its unit.

    Falls back to the generic ``Value`` (with a scale marker when scale ≠ 1)
    only when no counter name can be inferred.
    """
    name = counter or counter_from_title(title)
    if not name:
        return f"Value × {scale}" if scale != 1.0 else "Value"
    unit = unit_for_counter(name)
    label = f"{name} ({unit})" if unit else name
    if scale != 1.0:
        label = f"{label} × {scale}"
    return label


def parse_figsize(size: str) -> Tuple[float, float]:
    """Parse a ``WIDTHxHEIGHT`` (or ``WIDTH,HEIGHT``) inch pair.

    Raises:
        ValueError: If the string is not two positive numbers.
    """
    if size is None:
        raise ValueError("size is required")
    text = str(size).strip().lower().replace(",", "x").replace(" ", "x")
    parts = [p for p in text.split("x") if p]
    if len(parts) != 2:
        raise ValueError(
            f"size must be WIDTHxHEIGHT inches (e.g. 12x6), not {size!r}"
        )
    try:
        width, height = float(parts[0]), float(parts[1])
    except ValueError:
        raise ValueError(
            f"size must be WIDTHxHEIGHT inches (e.g. 12x6), not {size!r}"
        )
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")
    return (width, height)


def resolve_figsize(
    size: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
    figsize: Optional[Tuple[float, float]] = None,
) -> Tuple[float, float]:
    """Resolve a figsize from any of the CLI/Makefile size options."""
    if figsize is not None:
        if size or width is not None or height is not None:
            raise ValueError("use either figsize or size/width/height, not both")
        if len(figsize) != 2 or figsize[0] <= 0 or figsize[1] <= 0:
            raise ValueError("figsize must be a pair of positive numbers")
        return (float(figsize[0]), float(figsize[1]))
    if size:
        if width is not None or height is not None:
            raise ValueError("use either size or width/height, not both")
        return parse_figsize(size)
    resolved_width = DEFAULT_FIGSIZE[0] if width is None else float(width)
    resolved_height = DEFAULT_FIGSIZE[1] if height is None else float(height)
    if resolved_width <= 0 or resolved_height <= 0:
        raise ValueError("width and height must be positive")
    return (resolved_width, resolved_height)


def resolve_output_format(
    output_file: Optional[str] = None,
    fmt: Optional[str] = None,
) -> str:
    """Pick png or svg from an explicit format, else the output path suffix.

    An explicit ``fmt`` wins when both are given. The default is png.
    """
    chosen = (fmt or "").lower().lstrip(".")
    if chosen:
        if chosen not in SUPPORTED_FORMATS:
            raise ValueError(
                f"unsupported format {fmt!r}; use {' or '.join(SUPPORTED_FORMATS)}"
            )
        return chosen
    if output_file:
        ext = os.path.splitext(output_file)[1].lower().lstrip(".")
        if ext in SUPPORTED_FORMATS:
            return ext
        if ext:
            raise ValueError(
                f"unsupported format {ext!r}; use {' or '.join(SUPPORTED_FORMATS)}"
            )
    return "png"


def _format_stat(value: float) -> str:
    """Compact number for min/max/avg annotations."""
    if value != value:  # NaN
        return "nan"
    abs_value = abs(value)
    if abs_value >= 100:
        return f"{value:.1f}"
    if abs_value >= 1:
        return f"{value:.2f}"
    return f"{value:.3g}"


def plot_time_series(
    timestamps: List[datetime],
    values: List[float],
    title: str,
    scale: float = 1.0,
    output_file: Optional[str] = None,
    show: bool = True,
    *,
    ylabel: Optional[str] = None,
    figsize: Optional[Tuple[float, float]] = None,
    fmt: Optional[str] = None,
    reference_lines: bool = True,
    size: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
):
    """Create and display/save a time series chart.

    Args:
        timestamps: List of datetime objects (the CSV timestamp column)
        values: List of numeric values
        title: Chart title
        scale: Scale factor (for label display)
        output_file: Optional output file path (png or svg)
        show: Whether to display interactive plot
        ylabel: Optional y-axis label; inferred from the title when omitted
        figsize: Optional (width, height) in inches
        fmt: Optional ``png`` or ``svg`` (default: taken from output_file)
        reference_lines: Draw annotated min, max and average lines (default on)
        size: Optional ``WIDTHxHEIGHT`` string, alternative to figsize
        width: Optional width in inches (default 12)
        height: Optional height in inches (default 6)

    Raises:
        ValueError: If no data to plot, or format/size is invalid
        ImportError: If matplotlib is not installed

    Example:
        >>> timestamps, values = load_data_file("col_100.data")
        >>> plot_time_series(timestamps, values, "My Chart", output_file="chart.png")
    """
    # Lazy import matplotlib only when plotting is needed
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        raise ImportError(
            "matplotlib is required for plotting. "
            "Install it with: pip install matplotlib>=3.7.0"
        )

    if not timestamps:
        raise ValueError("No data to plot")
    if len(timestamps) != len(values):
        raise ValueError("timestamps and values must be the same length")

    resolved_ylabel = ylabel if ylabel is not None else y_axis_label(title, scale)
    resolved_size = resolve_figsize(size=size, width=width, height=height, figsize=figsize)
    resolved_fmt = resolve_output_format(output_file, fmt)
    series_label = counter_from_title(title) or resolved_ylabel

    fig, ax = plt.subplots(figsize=resolved_size)
    ax.plot(timestamps, values, label=series_label, color="blue")
    ax.set_xlabel("Timestamp")
    ax.set_ylabel(resolved_ylabel)
    ax.set_title(title)
    ax.tick_params(axis="x", labelrotation=45)
    ax.grid(True)

    if reference_lines:
        y_min = min(values)
        y_max = max(values)
        y_avg = sum(values) / len(values)
        styles = (
            (y_max, "Max", "crimson", "--"),
            (y_avg, "Avg", "seagreen", "-."),
            (y_min, "Min", "darkorange", ":"),
        )
        # Leave a little vertical room so the min/max lines are not clipped
        # against the axes frame, and a right margin for the annotations.
        span = y_max - y_min
        pad = span * 0.12 if span else (abs(y_max) * 0.12 or 1.0)
        ax.set_ylim(y_min - pad, y_max + pad)
        for y, name, color, linestyle in styles:
            ax.axhline(
                y, color=color, linestyle=linestyle, linewidth=1.2,
                alpha=0.9, zorder=2, label=f"{name} {_format_stat(y)}",
            )
            ax.annotate(
                f"{name} {_format_stat(y)}",
                xy=(1.0, y),
                xycoords=("axes fraction", "data"),
                xytext=(6, 0),
                textcoords="offset points",
                va="center",
                ha="left",
                color=color,
                fontsize=8,
                clip_on=False,
            )
        fig.subplots_adjust(right=0.86)

    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    if reference_lines:
        # tight_layout can eat the annotation margin; put it back.
        fig.subplots_adjust(right=0.86)

    try:
        if output_file:
            fig.savefig(output_file, format=resolved_fmt, dpi=100)
            print(f"Chart saved as {output_file}")

        if show:
            plt.show()
    finally:
        # Always release the figure, even if saving failed or after showing it,
        # so repeated calls never accumulate pyplot state.
        plt.close(fig)

    return fig


def visualize(
    data_file: str,
    scale: float = 1.0,
    output_file: Optional[str] = None,
    show: bool = True,
    title: Optional[str] = None,
    *,
    ylabel: Optional[str] = None,
    figsize: Optional[Tuple[float, float]] = None,
    fmt: Optional[str] = None,
    reference_lines: bool = True,
    size: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
):
    """High-level function to load and visualize a data file.

    This is a convenience function that combines data loading and plotting.
    Automatically uses friendly titles from .meta files if available.
    The y-axis is labelled with the counter name and unit taken from the
    title or .meta file. Min, max and average are drawn as annotated
    reference lines by default (pass ``reference_lines=False`` to hide them).
    Output format (png/svg) follows ``fmt`` or the ``output_file`` suffix;
    size defaults to 12×6 inches.

    Args:
        data_file: Path to .data file
        scale: Scaling factor for values (default: 1.0)
        output_file: Optional output file path (png or svg)
        show: Whether to display interactive plot (default: True)
        title: Optional custom title (overrides .meta file and filename)
        ylabel: Optional y-axis label (inferred from the title when omitted)
        figsize: Optional (width, height) in inches
        fmt: Optional ``png`` or ``svg``
        reference_lines: Draw annotated min/max/avg lines (default True)
        size: Optional ``WIDTHxHEIGHT`` string
        width: Optional width in inches
        height: Optional height in inches

    Raises:
        FileNotFoundError: If data file doesn't exist
        ValueError: If no valid data found, or format/size is invalid

    Example:
        >>> visualize("col_100.data", scale=100.0, output_file="chart.png", show=False)
        Chart saved as chart.png
        >>> visualize("col_100.data", title="My Custom Title")
        # Uses custom title
    """
    timestamps, values = load_data_file(data_file, scale)
    chart_title = generate_title(data_file, title)
    return plot_time_series(
        timestamps,
        values,
        chart_title,
        scale,
        output_file,
        show,
        ylabel=ylabel,
        figsize=figsize,
        fmt=fmt,
        reference_lines=reference_lines,
        size=size,
        width=width,
        height=height,
    )
