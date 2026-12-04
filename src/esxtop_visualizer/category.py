"""
One category, one invocation: the chart *and* the MIN/AVG/MAX block.

A category is a VM VMDK counter name such as ``Average MilliSec/Write``, the
same names ``esxtop-viz list --categories`` prints and ``esxtop-viz stats``
makes one table for. :func:`category_report` reads the capture once for every
column carrying that counter and then, from the same parsed series,

* prints the MIN/AVG/MAX table (exactly the table :func:`describe.vm_stats_report`
  prints for that counter, so the figures cannot drift apart) and writes it to
  ``<category>.txt``, and
* draws the time-series chart ``<category>.png`` (or ``.svg``): one line per
  instance, the ``lines`` instances with the highest average (the rest are in
  the table).

An unknown category raises :class:`UnknownCategoryError` (exit status 2) naming
the closest categories, before anything is read or written: no empty chart.
The chart shares the visualizer's polish (issue #46): the y-axis names the
counter and its unit, and ``fmt``/``size``/``width``/``height`` pick the image
format and size exactly as for ``esxtop-viz chart``. The min/avg/max reference
lines of the single-column chart are deliberately *not* drawn: with up to ten
overlapping instance lines they would be thirty horizontal lines that hide the
data, and the per-instance MIN/AVG/MAX are in the table printed beside it.
"""

import difflib
import io
import os
from dataclasses import dataclass
from typing import List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from .extractor import NoSamplesError, TimeSeriesData
from .load import CaptureLoad
from .report import safe_component
from .visualizer import resolve_figsize, resolve_output_format, y_axis_label

DEFAULT_LINES = 10
UNKNOWN_EXIT_CODE = 2


class UnknownCategoryError(lib.DescribeError):
    """The requested category is not a VM VMDK counter in the capture."""

    def __init__(self, message: str):
        super().__init__(message, exit_code=UNKNOWN_EXIT_CODE)


@dataclass
class CategoryResult:
    """What one invocation produced."""

    counter: str
    table: lib.CounterTable
    chart_path: str
    stats_path: str
    plotted: int


def available_categories(path: str) -> List[str]:
    """Sorted VM VMDK counter names present in the capture's header."""
    return [counter for counter, _pairs in lib.vm_counter_columns(path)]


def closest_categories(name: str, categories: Sequence[str], limit: int = 5) -> List[str]:
    """Categories nearest to ``name``: substring hits first, then fuzzy matches."""
    lowered = name.lower()
    hits = [c for c in categories if lowered and lowered in c.lower()]
    for match in difflib.get_close_matches(name, categories, n=limit, cutoff=0.4):
        if match not in hits:
            hits.append(match)
    return hits[:limit]


def resolve_category(path: str, name: str) -> Tuple[str, List[Tuple[int, str]]]:
    """Return the exact counter name and its ``(column, instance)`` pairs.

    Matching is exact, then case-insensitive.

    Raises:
        UnknownCategoryError: with the closest names, or every name when none
            is close.
    """
    counters = lib.vm_counter_columns(path)
    names = [counter for counter, _pairs in counters]
    for wanted in (name, name.strip()):
        for counter, pairs in counters:
            if counter == wanted or counter.lower() == wanted.lower():
                return counter, pairs
    close = closest_categories(name, names)
    if close:
        hint = "closest categories: " + ", ".join(f"'{c}'" for c in close)
    elif names:
        hint = "available categories: " + ", ".join(f"'{c}'" for c in names)
    else:
        hint = "the capture has no VM VMDK categories"
    raise UnknownCategoryError(f"unknown category '{name}'; {hint}")


def _plot(path: str, counter: str, rows: Sequence[lib.LatencyRow],
          series: dict, total: int, fmt: str = "png",
          figsize: Tuple[float, float] = (12.0, 6.0)) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    for row in rows:
        data = series[row.column].data
        axes.plot(list(data.keys()),
                  [float("nan") if v is None else v for v in data.values()],
                  label=row.name)
    shown = len(rows)
    suffix = "" if shown == total else f" (top {shown} of {total} instances by average)"
    axes.set_title(counter + suffix)
    axes.set_xlabel("Timestamp")
    axes.set_ylabel(y_axis_label(counter=counter))
    axes.grid(True)
    axes.legend(fontsize="small")
    for label in axes.get_xticklabels():
        label.set_rotation(45)
    figure.tight_layout()
    figure.savefig(path, format=fmt, dpi=100)


def category_report(path: str, category: str, out: TextIO, err: Optional[TextIO] = None,
                    output_dir: str = ".", lines: Optional[int] = None,
                    color: bool = True, fmt: Optional[str] = None,
                    size: Optional[str] = None, width: Optional[float] = None,
                    height: Optional[float] = None,
                    load: Optional[CaptureLoad] = None) -> CategoryResult:
    """Print the MIN/AVG/MAX block for ``category`` and write its chart.

    The capture is read once. ``<category>.png`` and ``<category>.txt`` go into
    ``output_dir`` (created on the first write); nothing is written when the
    category is unknown or has no numeric samples.

    Args:
        lines: instances drawn on the chart, highest average first
            (default :data:`DEFAULT_LINES`; 0 = all)
        fmt: ``png`` (default) or ``svg``
        size: ``WIDTHxHEIGHT`` inches, or ``width``/``height`` (default 12x6)
        load: Shared :class:`~esxtop_visualizer.load.CaptureLoad`; the table
            and the chart are both made from the series it returns, so the
            capture is parsed once for them together.

    Raises:
        UnknownCategoryError: ``category`` is not in the capture.
        describe.DescribeError: bad input, no samples, or nothing to plot.
    """
    lines = DEFAULT_LINES if lines is None else lines
    if lines < 0:
        raise lib.DescribeError("the number of chart lines must be 0 or more")
    try:
        image_format = resolve_output_format(None, fmt)
        figsize = resolve_figsize(size=size, width=width, height=height)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error
    w = lib._Writer(out, err, color)
    lib.check_input_file(path)
    counter, pairs = resolve_category(path, category)
    if not pairs:
        raise lib.DescribeError(f"no matching columns for '{counter}' in '{path}'")

    columns = [column for column, _instance in pairs]
    w.line(f"Extracting {len(columns)} {counter} columns in a single pass...")
    try:
        series = (load or CaptureLoad(path)).get(columns)
    except NoSamplesError as error:
        raise lib.DescribeError(str(error)) from error
    duplicates = max(ts.duplicates for ts in series.values())
    if duplicates:
        w.warn(f"Warning: {duplicates} rows repeat an earlier timestamp; "
               f"the later value replaced the earlier one.")

    table = lib.CounterTable(counter, lib._rows(series, dict(pairs), "unknown_vmdk"))
    # Same printer as the stats report; the file copy has no ANSI bold.
    lib._print_counter_table(w, table)
    plain = io.StringIO()
    lib._print_counter_table(lib._Writer(plain, None, False), table)

    drawable = [r for r in table.rows if r.average is not None]
    if not drawable:
        raise lib.DescribeError(f"no numeric samples for '{counter}' in '{path}'; "
                                f"nothing to chart")
    drawable.sort(key=lambda r: r.average, reverse=True)
    chosen = drawable[:lines] if lines else drawable

    base = safe_component(counter)
    chart_path = os.path.join(output_dir, base + "." + image_format)
    stats_path = os.path.join(output_dir, base + ".txt")
    os.makedirs(output_dir, exist_ok=True)
    _plot(chart_path, counter, chosen, series, len(drawable), image_format, figsize)
    with open(stats_path, "w", encoding="utf-8") as handle:
        handle.write(plain.getvalue().lstrip("\n"))
    w.line(f"\nChart written to {chart_path} ({len(chosen)} of {len(drawable)} instances)")
    w.line(f"Stats written to {stats_path}")
    return CategoryResult(counter, table, chart_path, stats_path, len(chosen))
