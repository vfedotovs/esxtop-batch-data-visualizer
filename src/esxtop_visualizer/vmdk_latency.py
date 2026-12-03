"""Per-VM, per-VMDK read and write latency charts and stats (issue #50).

Latency *tables* already exist (``esxtop-viz describe`` / ``stats``). This
module is the chart and full-run coverage for PM-3.2: for every Virtual Disk
instance it writes a read-latency and a write-latency chart and stats file
into the shared per-run layout::

    <run_dir>/<vm>/<vmdk>/Average_MilliSec_Read.{png,txt}
    <run_dir>/<vm>/<vmdk>/Average_MilliSec_Write.{png,txt}

VM-level rollups go under ``<vm>/rollup/``. Physical-disk counters are out of
scope (see issues #47 and #53). The full-run command (``esxtop-viz all``, and
the PM-3.1 command from issue #49 once it lands) calls
:func:`write_vmdk_latency_coverage` so both directions are present for every
VMDK. A direction that is absent from a VMDK is reported, not silently
skipped. Instances with no numeric samples get a stats file (``n/a``) and no
empty chart.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from .extractor import NoSamplesError, TimeSeriesData, numeric_samples
from .load import CaptureLoad
from .parser import VmdkCategory, discover_vmdk_categories
from .report import instance_path, write_index
from .visualizer import resolve_figsize, resolve_output_format, y_axis_label

READ_COUNTER = "Average MilliSec/Read"
WRITE_COUNTER = "Average MilliSec/Write"
LATENCY_COUNTERS = (READ_COUNTER, WRITE_COUNTER)


@dataclass(frozen=True)
class LatencyArtifact:
    """One chart/stats pair written for a VM/VMDK and a latency direction."""

    vm: str
    vmdk: str
    instance: str
    counter: str
    column: int
    chart_path: Optional[str]
    stats_path: str
    samples: int
    minimum: Optional[float]
    average: Optional[float]
    maximum: Optional[float]


@dataclass(frozen=True)
class MissingLatency:
    """A VMDK (or rollup) that has one latency direction but not the other."""

    vm: str
    vmdk: str
    instance: str
    counter: str


@dataclass
class LatencyCoverage:
    """What :func:`write_vmdk_latency_coverage` produced."""

    written: List[LatencyArtifact] = field(default_factory=list)
    missing: List[MissingLatency] = field(default_factory=list)
    run_dir: str = ""


def is_latency_counter(counter: str) -> bool:
    """True for the Virtual Disk read and write latency counter names."""
    return counter in LATENCY_COUNTERS


def latency_categories(path: str, *, include_rollups: bool = True) -> List[VmdkCategory]:
    """Virtual Disk read/write latency categories in header order."""
    found = []
    for category in discover_vmdk_categories(path):
        if not is_latency_counter(category.counter):
            continue
        if not category.vmdk and not include_rollups:
            continue
        found.append(category)
    return found


def _instance_stats_text(counter: str, instance: str, column: int,
                         row: lib.LatencyRow) -> str:
    # Same fields as report._instance_text, so a prior stats run is not
    # overwritten with a different layout.
    return (
        "Category: %s\nInstance: %s\nColumn: %s\nMin: %s\nAvg: %s\nMax: %s\n"
        "Samples: %s\n"
        % (counter, instance, column, lib._fmt(row.minimum), lib._fmt(row.average),
           lib._fmt(row.maximum), row.samples)
    )


def _format_stat(value: float) -> str:
    if value != value:  # NaN
        return "nan"
    abs_value = abs(value)
    if abs_value >= 100:
        return f"{value:.1f}"
    if abs_value >= 1:
        return f"{value:.2f}"
    return f"{value:.3g}"


def _plot_instance(path: str, title: str, counter: str, series: TimeSeriesData,
                   fmt: str, figsize: Tuple[float, float]) -> None:
    """One instance, one series, with min/avg/max reference lines. No pyplot state."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    timestamps = series.timestamps()
    values = [float("nan") if v != v else v for v in series.values().tolist()]
    numbers = numeric_samples(series)
    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    axes.plot(timestamps, values, label=counter, color="blue")
    axes.set_title(title)
    axes.set_xlabel("Timestamp")
    axes.set_ylabel(y_axis_label(counter=counter))
    axes.grid(True)
    for label in axes.get_xticklabels():
        label.set_rotation(45)

    y_min, y_max, y_avg = min(numbers), max(numbers), sum(numbers) / len(numbers)
    styles = (
        (y_max, "Max", "crimson", "--"),
        (y_avg, "Avg", "seagreen", "-."),
        (y_min, "Min", "darkorange", ":"),
    )
    span = y_max - y_min
    pad = span * 0.12 if span else (abs(y_max) * 0.12 or 1.0)
    axes.set_ylim(y_min - pad, y_max + pad)
    for y, name, color, linestyle in styles:
        axes.axhline(y, color=color, linestyle=linestyle, linewidth=1.2,
                     alpha=0.9, zorder=2, label=f"{name} {_format_stat(y)}")
    figure.subplots_adjust(right=0.86)
    axes.legend(loc="best", fontsize=8)
    figure.tight_layout()
    figure.subplots_adjust(right=0.86)
    figure.savefig(path, format=fmt, dpi=100)
    figure.clear()


def _missing_directions(categories: Sequence[VmdkCategory]) -> List[MissingLatency]:
    present: Dict[Tuple[str, str], set] = {}
    meta: Dict[Tuple[str, str], Tuple[str, str, str]] = {}
    for category in categories:
        key = (category.vm, category.vmdk)
        present.setdefault(key, set()).add(category.counter)
        meta[key] = (category.vm, category.vmdk, category.instance)
    missing = []
    for key, counters in present.items():
        vm, vmdk, instance = meta[key]
        for counter in LATENCY_COUNTERS:
            if counter not in counters:
                missing.append(MissingLatency(vm, vmdk, instance, counter))
    return missing


def write_vmdk_latency_coverage(
    path: str,
    run_dir: Optional[str] = None,
    out: Optional[TextIO] = None,
    err: Optional[TextIO] = None,
    *,
    load: Optional[CaptureLoad] = None,
    include_rollups: bool = True,
    fmt: Optional[str] = None,
    size: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
    update_index: bool = True,
) -> LatencyCoverage:
    """Write read and write latency charts and stats for every VM/VMDK.

    The capture is read once (through ``load``, or a new
    :class:`~esxtop_visualizer.load.CaptureLoad`). Each artifact is named with
    :func:`esxtop_visualizer.report.instance_path` so the VM, VMDK and counter
    are obvious from the path. When ``update_index`` is true (the default),
    ``index.txt`` is rewritten to include the new files.

    Args:
        path: Capture CSV.
        run_dir: Per-run output directory (see :func:`describe.resolve_run_dir`).
        out: Stream for the coverage summary (silent when omitted).
        err: Stream for warnings (defaults to ``out``).
        load: Shared load so a full run does not re-read the capture.
        include_rollups: Also write ``<vm>/rollup/`` for VM-level instances.
        fmt: ``png`` (default) or ``svg``.
        size: ``WIDTHxHEIGHT`` inches, or ``width``/``height`` (default 12x6).
        update_index: Rewrite ``index.txt`` after writing.

    Returns:
        A :class:`LatencyCoverage` listing every file written and every
        direction that was absent for a VMDK that had the other one.

    Raises:
        describe.DescribeError: bad input, unknown format/size, or no samples
            in a column that was requested.
    """
    try:
        image_format = resolve_output_format(None, fmt)
        figsize = resolve_figsize(size=size, width=width, height=height)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error

    lib.check_input_file(path)
    run_dir = lib.resolve_run_dir(path, run_dir)
    categories = latency_categories(path, include_rollups=include_rollups)
    missing = _missing_directions(categories)
    coverage = LatencyCoverage(missing=missing, run_dir=run_dir)

    if not categories:
        if out is not None:
            out.write(
                "No Virtual Disk read/write latency counters "
                f"(Average MilliSec/Read, Average MilliSec/Write) in '{path}'.\n"
            )
        # Do not create an empty run directory just to say there was nothing
        # to write; still refresh index.txt when `all` already created one.
        if update_index and os.path.isdir(run_dir):
            write_index(run_dir, path)
        return coverage

    columns: List[int] = []
    chosen: Dict[int, VmdkCategory] = {}
    for category in categories:
        column = category.columns[0]
        if column not in chosen:
            columns.append(column)
            chosen[column] = category

    load = load or CaptureLoad(path)
    load.plan(columns)
    try:
        series = load.get(columns)
    except NoSamplesError as error:
        raise lib.DescribeError(str(error)) from error

    for column, category in chosen.items():
        data = series[column]
        row = lib._stats_row(column, category.instance, data)
        relative_stats = instance_path(category.instance, category.counter, "txt")
        stats_abs = os.path.join(run_dir, relative_stats)
        os.makedirs(os.path.dirname(stats_abs), exist_ok=True)
        with open(stats_abs, "w", encoding="utf-8") as handle:
            handle.write(_instance_stats_text(
                category.counter, category.instance, column, row))

        chart_rel: Optional[str] = None
        if row.average is not None:
            chart_rel = instance_path(
                category.instance, category.counter, image_format)
            chart_abs = os.path.join(run_dir, chart_rel)
            title = f"{category.instance} - {category.counter}"
            _plot_instance(chart_abs, title, category.counter, data,
                           image_format, figsize)
        coverage.written.append(LatencyArtifact(
            vm=category.vm,
            vmdk=category.vmdk,
            instance=category.instance,
            counter=category.counter,
            column=column,
            chart_path=chart_rel,
            stats_path=relative_stats,
            samples=row.samples,
            minimum=row.minimum,
            average=row.average,
            maximum=row.maximum,
        ))

    if update_index:
        write_index(run_dir, path)

    if out is not None:
        charts = sum(1 for item in coverage.written if item.chart_path)
        stats = len(coverage.written)
        out.write(
            f"Wrote {charts} read/write latency charts and {stats} stats files "
            f"under {run_dir} (layout: <vm>/<vmdk>/<category>.{{png,txt}}).\n"
        )
        if missing:
            stream = err if err is not None else out
            stream.write("Missing latency counters (reported, not charted):\n")
            for item in missing:
                label = item.instance or item.vm
                stream.write(f"  {label}: {item.counter}\n")
    return coverage
