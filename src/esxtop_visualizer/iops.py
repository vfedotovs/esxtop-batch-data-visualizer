"""VMDK read and write commands/s (IOPS) coverage (issue #51).

Commands/s counters are already discovered as ordinary VM VMDK categories, but
full-run coverage still needs them recognised as an IOPS family, charted per
VMDK per VM, and reported when they are absent rather than skipped silently.

This module is the IOPS half of that work (throughput is #52). It:

* recognises the common PDH names ``Commands/sec``, ``Reads/sec`` and
  ``Writes/sec`` and a small set of aliases (``Read Commands/sec``,
  ``commands per second``, …), while rejecting throughput and latency names;
* writes the same per-run layout the stats report uses, plus a category chart
  and a per-instance chart beside each instance's text file;
* always mentions missing expected IOPS counters.

The extract path is the same one the latency/category tables use
(:func:`describe.vm_counter_columns` and a shared :class:`CaptureLoad`).

The full-run command (#49) charts every VMDK category, including these, once
it lands. Call :func:`report_iops_coverage` from that run so a capture that
has latency but no IOPS still says so, and use :func:`is_iops_counter` if a
run needs to be limited to this family.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from . import report as layout
from .extractor import NoSamplesError, TimeSeriesData
from .load import CaptureLoad
from .visualizer import resolve_figsize, resolve_output_format, y_axis_label

# Canonical IOPS counters expected on a Virtual Disk, in preferred order.
EXPECTED_IOPS_COUNTERS: Tuple[str, ...] = (
    "Commands/sec",
    "Reads/sec",
    "Writes/sec",
)

# Normalised (lowered, collapsed whitespace) aliases → canonical name.
_IOPS_ALIASES: Dict[str, str] = {
    "commands/sec": "Commands/sec",
    "commands/s": "Commands/sec",
    "command/sec": "Commands/sec",
    "commands per second": "Commands/sec",
    "command per second": "Commands/sec",
    "number of commands/sec": "Commands/sec",
    "number of commands per second": "Commands/sec",
    "iops": "Commands/sec",
    "i/o operations/sec": "Commands/sec",
    "io operations/sec": "Commands/sec",
    "reads/sec": "Reads/sec",
    "reads/s": "Reads/sec",
    "read/sec": "Reads/sec",
    "reads per second": "Reads/sec",
    "read per second": "Reads/sec",
    "read commands/sec": "Reads/sec",
    "read commands per second": "Reads/sec",
    "read iops": "Reads/sec",
    "writes/sec": "Writes/sec",
    "writes/s": "Writes/sec",
    "write/sec": "Writes/sec",
    "writes per second": "Writes/sec",
    "write per second": "Writes/sec",
    "write commands/sec": "Writes/sec",
    "write commands per second": "Writes/sec",
    "write iops": "Writes/sec",
}

# Throughput / byte-rate names must never be classified as IOPS.
_THROUGHPUT = re.compile(
    r"mbytes|kbytes|gbytes|kbits|mbits|\bkbps\b|\bmbps\b|\bgbps\b|"
    r"kb/s|mb/s|gb/s|kb/sec|mb/sec|gb/sec|kbps|mbytes|bytes/sec",
    re.I,
)

_DEFAULT_LINES = 10


def _normalise(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def canonical_iops_name(counter: str) -> Optional[str]:
    """Return the canonical IOPS name for ``counter``, or ``None``.

    ``Commands/sec``, ``Reads/sec`` and ``Writes/sec`` (any case, and common
    PDH aliases such as ``Read Commands/sec``) map to one of
    :data:`EXPECTED_IOPS_COUNTERS`. Latency and throughput names
    (``Average MilliSec/Read``, ``MBytes Read/sec``, ``KBps``, ``KB/sec``)
    return ``None``.
    """
    if not counter or _THROUGHPUT.search(counter):
        return None
    return _IOPS_ALIASES.get(_normalise(counter))


def is_iops_counter(counter: str) -> bool:
    """True when ``counter`` is a recognised VMDK commands/s (IOPS) name."""
    return canonical_iops_name(counter) is not None


@dataclass
class IopsCoverage:
    """Which expected IOPS counters a capture's VM VMDK columns carry.

    ``present`` is each matching counter's *actual* header name, in header
    (discovery) order, de-duplicated. ``canonical`` maps each of those names
    to :data:`EXPECTED_IOPS_COUNTERS`. ``missing`` is the expected names that
    have no matching column (a name found only under an alias is present).
    """

    present: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    canonical: Dict[str, str] = field(default_factory=dict)


def iops_coverage(path: str) -> IopsCoverage:
    """Inspect the capture's VM VMDK counters for IOPS coverage.

    Physical-disk columns are ignored: this family is per VMDK per VM.
    """
    present: List[str] = []
    canonical: Dict[str, str] = {}
    seen = set()
    for counter, pairs in lib.vm_counter_columns(path):
        if not pairs:
            continue
        name = canonical_iops_name(counter)
        if name is None:
            continue
        if counter not in seen:
            present.append(counter)
            seen.add(counter)
        canonical[counter] = name
    found = set(canonical.values())
    missing = [name for name in EXPECTED_IOPS_COUNTERS if name not in found]
    return IopsCoverage(present=present, missing=missing, canonical=canonical)


def format_iops_coverage(coverage: IopsCoverage) -> List[str]:
    """Human-readable coverage lines; missing counters are always named."""
    lines: List[str] = []
    if coverage.present:
        listed = ", ".join(coverage.present)
        lines.append(f"IOPS counters present: {listed}")
    else:
        lines.append("IOPS counters present: none")
    if coverage.missing:
        lines.append(
            "Missing IOPS counters (not present in this capture): "
            + ", ".join(coverage.missing)
        )
    else:
        lines.append(
            "All expected IOPS counters are present: "
            + ", ".join(EXPECTED_IOPS_COUNTERS)
        )
    if not coverage.present:
        lines.append("No IOPS charts or stats written.")
    return lines


def report_iops_coverage(coverage: IopsCoverage, out: TextIO) -> None:
    """Write :func:`format_iops_coverage` lines to ``out``."""
    for line in format_iops_coverage(coverage):
        out.write(line + "\n")


@dataclass
class IopsResult:
    """What :func:`iops_report` wrote into the run directory."""

    coverage: IopsCoverage
    tables: List[lib.CounterTable]
    chart_paths: List[str]
    stats_paths: List[str]
    run_dir: str


def iops_report(
    path: str,
    out: TextIO,
    err: Optional[TextIO] = None,
    run_dir: Optional[str] = None,
    top: Optional[int] = None,
    lines: Optional[int] = None,
    color: bool = True,
    fmt: Optional[str] = None,
    size: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
    load: Optional[CaptureLoad] = None,
) -> IopsResult:
    """Write IOPS stats and charts for every VMDK of every VM into ``run_dir``.

    Each present IOPS counter is extracted in the same way as
    :func:`describe.vm_stats_report` / :func:`category.category_report`.
    Outputs use the per-run layout (:mod:`report`)::

        <run_dir>/<category>.txt / .<fmt>                 all instances
        <run_dir>/<vm>/<vmdk>/<category>.txt / .<fmt>     one instance
        <run_dir>/<vm>/rollup/<category>.txt / .<fmt>     the VM-level instance

    ``top`` is the per-instance file count (default 20, 0 = all), ``lines``
    the instances drawn on the category overlay (default 10, 0 = all).
    Missing expected IOPS counters are always printed, even when some or
    all of them are absent. A counter with no numeric samples is mentioned
    and skipped (no empty chart); other IOPS counters still complete.

    Raises:
        describe.DescribeError: unusable input or options.
    """
    lines = _DEFAULT_LINES if lines is None else lines
    if lines < 0:
        raise lib.DescribeError("the number of chart lines must be 0 or more")
    try:
        image_format = resolve_output_format(fmt=fmt)
        figsize = resolve_figsize(size=size, width=width, height=height)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error

    w = lib._Writer(out, err, color)
    lib.check_input_file(path)
    run_dir = lib.resolve_run_dir(path, run_dir)
    top = lib.resolve_top(top)
    coverage = iops_coverage(path)
    report_iops_coverage(coverage, out)

    tables: List[lib.CounterTable] = []
    chart_paths: List[str] = []
    stats_paths: List[str] = []
    if not coverage.present:
        return IopsResult(coverage, tables, chart_paths, stats_paths, run_dir)

    counters = [
        (counter, pairs)
        for counter, pairs in lib.vm_counter_columns(path)
        if pairs and is_iops_counter(counter)
    ]
    load = load or CaptureLoad(path)
    load.plan(column for _counter, pairs in counters for column, _instance in pairs)

    for counter, pairs in counters:
        columns = [column for column, _instance in pairs]
        w.line(f"\nExtracting {len(columns)} {counter} columns in a single pass...")
        try:
            try:
                series = load.get(columns)
            except NoSamplesError as error:
                raise lib.DescribeError(str(error)) from error
            duplicates = max(ts.duplicates for ts in series.values())
            if duplicates:
                w.warn(
                    f"Warning: {duplicates} rows repeat an earlier timestamp; "
                    f"the later value replaced the earlier one."
                )
            table = lib.CounterTable(counter, lib._rows(series, dict(pairs), "unknown_vmdk"))
            lib._print_counter_table(w, table)
            written = layout.write_category_report(
                run_dir, counter,
                layout.parse_rows([lib._row_line(r) for r in table.rows]),
                layout.KIND_VMDK, top,
            )
            stats_paths.extend(os.path.join(run_dir, rel) for rel in written)
            tables.append(table)
            drawn = _write_iops_charts(
                run_dir, counter, table, series, top, lines, image_format, figsize,
            )
            if not drawn:
                w.line(
                    f"No numeric samples for '{counter}'; "
                    f"no IOPS chart written for this counter."
                )
            else:
                chart_paths.extend(drawn)
        except lib.DescribeError as error:
            w.line(f"Skipping IOPS counter '{counter}': {error}")
            continue
        finally:
            load.release(columns)

    if chart_paths or stats_paths:
        files = layout.write_index(run_dir, path)
        w.line(f"\nIOPS results written to {run_dir} ({len(files)} files)")
    return IopsResult(coverage, tables, chart_paths, stats_paths, run_dir)


def _write_iops_charts(
    run_dir: str,
    counter: str,
    table: lib.CounterTable,
    series: Dict[int, TimeSeriesData],
    top: int,
    lines: int,
    fmt: str,
    figsize: Tuple[float, float],
) -> List[str]:
    """Write the category overlay and the ``top`` per-instance IOPS charts."""
    drawable = [row for row in table.rows if row.average is not None]
    if not drawable:
        return []
    drawable.sort(key=lambda row: row.average, reverse=True)

    written: List[str] = []
    taken: Dict[str, int] = {}
    chosen = drawable[:lines] if lines else drawable
    relative = _unique(layout.category_path(counter, fmt), taken)
    target = os.path.join(run_dir, relative)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    _plot_category(target, counter, chosen, series, len(drawable), fmt, figsize)
    written.append(target)

    limit = top if top else len(drawable)
    for row in drawable[:limit]:
        relative = _unique(
            layout.instance_path(row.name, counter, fmt, layout.KIND_VMDK), taken,
        )
        target = os.path.join(run_dir, relative)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        _plot_instance(target, counter, row.name, series[row.column], fmt, figsize)
        written.append(target)
    return written


def _unique(relative: str, taken: Dict[str, int]) -> str:
    """Never let two raw names that sanitise alike overwrite one chart."""
    if relative not in taken:
        taken[relative] = 1
        return relative
    base, ext = os.path.splitext(relative)
    taken[relative] += 1
    return f"{base}-{taken[relative]}{ext}"


def _plot_category(
    path: str,
    counter: str,
    rows: Sequence[lib.LatencyRow],
    series: Dict[int, TimeSeriesData],
    total: int,
    fmt: str,
    figsize: Tuple[float, float],
) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    for row in rows:
        data = series[row.column].data
        axes.plot(
            list(data.keys()),
            [float("nan") if v is None else v for v in data.values()],
            label=row.name,
        )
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


def _plot_instance(
    path: str,
    counter: str,
    instance: str,
    series: TimeSeriesData,
    fmt: str,
    figsize: Tuple[float, float],
) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    data = series.data
    axes.plot(
        list(data.keys()),
        [float("nan") if v is None else v for v in data.values()],
    )
    axes.set_title(f"{counter}: {instance}")
    axes.set_xlabel("Timestamp")
    axes.set_ylabel(y_axis_label(counter=counter))
    axes.grid(True)
    for label in axes.get_xticklabels():
        label.set_rotation(45)
    figure.tight_layout()
    figure.savefig(path, format=fmt, dpi=100)
