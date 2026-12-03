"""
Read and write throughput coverage for VM VMDK counters (issue #52).

``esxtop-viz stats`` already tabulates every discovered Virtual Disk counter,
including throughput when the capture uses a familiar name such as
``MBytes Read/sec``. This module is the missing piece: it recognises the
common PDH spellings (``KBps``, ``KB/sec``, ``MBytes Written/sec``,
``Read Throughput``, ``MBWritten/sec``, …), says explicitly when a capture
has no read or no write throughput counters, and writes the category chart
plus per-VMDK, per-VM charts into the per-run directory.

IOPS counters (``Reads/sec``, ``Writes/sec``, ``Commands/sec``) are a
sibling concern (issue #51) and are not treated as throughput.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from .extractor import NoSamplesError, TimeSeriesData
from .load import CaptureLoad
from . import report as layout
from .visualizer import y_axis_label

# Canonical examples printed when a direction is missing, so operators know
# which header names we looked for.
READ_EXAMPLES = (
    "MBytes Read/sec",
    "KBytes Read/sec",
    "Read KBps",
    "KBps Read",
    "KB/sec Read",
    "Read Throughput",
    "MBRead/sec",
)
WRITE_EXAMPLES = (
    "MBytes Written/sec",
    "KBytes Written/sec",
    "Write KBps",
    "KBps Write",
    "KB/sec Write",
    "Write Throughput",
    "MBWritten/sec",
)

# Command-rate / IOPS names: byte-rate tokens must not match these.
_IOPS_NAME = re.compile(
    r"""
    ^(?:
        (?:reads|writes|commands)(?:\s*/\s*s(?:ec)?)?
      | iops
      | outstanding\s+i/?os?
      | average\s+outstanding\s+io
    )$
    """,
    re.I | re.VERBOSE,
)

# A counter is throughput when it names a byte (or bit) rate or "throughput".
_THROUGHPUT_TOKEN = re.compile(
    r"""
    (?:
        \b[kmg]bps\b
      | \b[kmg]b\s*/\s*s(?:ec)?\b
      | \b[kmg]bytes?\b
      | \bmbwritten\b
      | \bmbread\b
      | \bthroughput\b
    )
    """,
    re.I | re.VERBOSE,
)

_WRITE_HINT = re.compile(r"writ", re.I)
_READ_HINT = re.compile(r"read", re.I)

# How many instance lines the category overview chart draws (same as category).
DEFAULT_OVERVIEW_LINES = 10


@dataclass(frozen=True)
class ThroughputMatch:
    """One VM VMDK counter classified as read or write throughput."""

    name: str
    direction: Optional[str]  # "read", "write", or None if the name is silent


@dataclass
class ThroughputCoverage:
    """What a capture contains, and what it is missing, for throughput."""

    present: List[ThroughputMatch] = field(default_factory=list)
    missing_directions: List[str] = field(default_factory=list)

    @property
    def read(self) -> List[ThroughputMatch]:
        return [m for m in self.present if m.direction == "read"]

    @property
    def write(self) -> List[ThroughputMatch]:
        return [m for m in self.present if m.direction == "write"]

    @property
    def unclassified(self) -> List[ThroughputMatch]:
        return [m for m in self.present if m.direction is None]


@dataclass
class ThroughputResult:
    """Files and coverage produced by :func:`throughput_report`."""

    coverage: ThroughputCoverage
    charts: List[str] = field(default_factory=list)
    stats_files: List[str] = field(default_factory=list)


def is_iops_counter(name: str) -> bool:
    """True for command-rate names that must not be treated as throughput."""
    return bool(_IOPS_NAME.match(name.strip()))


def is_throughput_counter(name: str) -> bool:
    """True when ``name`` is a recognised read/write throughput PDH spelling."""
    text = name.strip()
    if not text or is_iops_counter(text):
        return False
    return bool(_THROUGHPUT_TOKEN.search(text))


def classify_throughput(name: str) -> Optional[ThroughputMatch]:
    """Classify a counter name as read or write throughput, or return None."""
    text = name.strip()
    if not is_throughput_counter(text):
        return None
    has_read = bool(_READ_HINT.search(text))
    has_write = bool(_WRITE_HINT.search(text))
    if has_read and not has_write:
        direction: Optional[str] = "read"
    elif has_write and not has_read:
        direction = "write"
    else:
        direction = None
    return ThroughputMatch(name=text, direction=direction)


def coverage_from_counters(names: Iterable[str]) -> ThroughputCoverage:
    """Build coverage from a list of VM VMDK counter names."""
    present = []
    seen = set()
    for name in names:
        match = classify_throughput(name)
        if match is None or match.name in seen:
            continue
        present.append(match)
        seen.add(match.name)
    missing = []
    if not any(m.direction == "read" for m in present):
        missing.append("read")
    if not any(m.direction == "write" for m in present):
        missing.append("write")
    return ThroughputCoverage(present=present, missing_directions=missing)


def discover_throughput(path: str) -> Tuple[ThroughputCoverage, List[Tuple[str, List[Tuple[int, str]]]]]:
    """Throughput coverage and the ``(counter, column-pairs)`` of those counters."""
    counters = lib.vm_counter_columns(path)
    coverage = coverage_from_counters(name for name, _pairs in counters)
    wanted = {m.name for m in coverage.present}
    pairs = [(name, columns) for name, columns in counters if name in wanted]
    return coverage, pairs


def missing_throughput_message(coverage: ThroughputCoverage) -> Optional[str]:
    """Human-readable note when read and/or write throughput is absent."""
    if not coverage.missing_directions:
        return None
    parts = []
    if "read" in coverage.missing_directions:
        parts.append(
            "No read throughput counters in this capture "
            "(looked for " + ", ".join(READ_EXAMPLES) + ")."
        )
    if "write" in coverage.missing_directions:
        parts.append(
            "No write throughput counters in this capture "
            "(looked for " + ", ".join(WRITE_EXAMPLES) + ")."
        )
    if not coverage.present:
        parts.append("Recognised PDH names also include KBps, KB/sec and MB/sec variants.")
    return " ".join(parts)


def _plot_lines(path: str, title: str, counter: str,
                series: Sequence[Tuple[str, TimeSeriesData]],
                fmt: str = "png",
                figsize: Tuple[float, float] = (12.0, 6.0),
                subtitle: str = "") -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib import pyplot as plt

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    try:
        for label, data in series:
            axes.plot(
                list(data.timestamps()),
                [float("nan") if v != v else v for v in data.values().tolist()],
                label=label,
            )
        axes.set_title(title + subtitle)
        axes.set_xlabel("Timestamp")
        axes.set_ylabel(y_axis_label(counter=counter))
        axes.grid(True)
        if series:
            axes.legend(fontsize="small")
        for tick in axes.get_xticklabels():
            tick.set_rotation(45)
        figure.tight_layout()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        figure.savefig(path, format=fmt, dpi=100)
    finally:
        plt.close(figure)


def _overview_chart(run_dir: str, counter: str, rows: Sequence[lib.LatencyRow],
                    series: Dict[int, TimeSeriesData], lines: int) -> Optional[str]:
    drawable = [r for r in rows if r.average is not None]
    if not drawable:
        return None
    drawable = sorted(drawable, key=lambda r: r.average, reverse=True)
    chosen = drawable if not lines else drawable[:lines]
    suffix = ""
    if len(chosen) != len(drawable):
        suffix = f" (top {len(chosen)} of {len(drawable)} instances by average)"
    relative = layout.category_path(counter, ext="png")
    _plot_lines(
        os.path.join(run_dir, relative),
        counter,
        counter,
        [(row.name, series[row.column]) for row in chosen],
        subtitle=suffix,
    )
    return relative


def _instance_charts(run_dir: str, counter: str, rows: Sequence[lib.LatencyRow],
                     series: Dict[int, TimeSeriesData], top: int) -> List[str]:
    drawable = [r for r in rows if r.average is not None]
    drawable = sorted(drawable, key=lambda r: r.average, reverse=True)
    chosen = drawable if not top else drawable[:top]
    written = []
    for row in chosen:
        relative = layout.instance_path(row.name, counter, ext="png")
        _plot_lines(
            os.path.join(run_dir, relative),
            f"{row.name} - {counter}",
            counter,
            [(row.name, series[row.column])],
        )
        written.append(relative)
    return written


def _print_coverage(w: lib._Writer, coverage: ThroughputCoverage) -> None:
    w.line()
    w.line(w.bold("Throughput coverage (read/write per VMDK per VM)"))
    w.line("-" * 67)

    def named(matches: Sequence[ThroughputMatch]) -> str:
        return ", ".join(m.name for m in matches) if matches else "(none)"

    w.line(f"  Read : {named(coverage.read)}")
    w.line(f"  Write: {named(coverage.write)}")
    if coverage.unclassified:
        w.line(f"  Other: {named(coverage.unclassified)} "
               "(recognised as throughput; direction not in the counter name)")
    note = missing_throughput_message(coverage)
    if note:
        w.line()
        w.line(note)


def throughput_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                      run_dir: Optional[str] = None, top: Optional[int] = None,
                      color: bool = True, load: Optional[CaptureLoad] = None,
                      overview_lines: int = DEFAULT_OVERVIEW_LINES,
                      refresh_index: bool = True) -> ThroughputResult:
    """Write throughput stats and charts into the per-run directory.

    Prints a coverage section that names the counters found and, when a
    direction is absent, says so explicitly. Category-level and per-instance
    PNG charts are written next to the existing report layout. Stats tables
    use the same ``<category>.txt`` / ``<vm>/<vmdk>/<category>.txt`` files as
    :func:`describe.vm_stats_report`, so a full run that already wrote them
    is not given a second format.

    Missing throughput counters are reported, not treated as a failure.

    Raises:
        describe.DescribeError: bad input or a capture that cannot be parsed.
    """
    w = lib._Writer(out, err, color)
    lib.check_input_file(path)
    run_dir = lib.resolve_run_dir(path, run_dir)
    top = lib.resolve_top(top)
    load = load or CaptureLoad(path)

    coverage, pairs = discover_throughput(path)
    _print_coverage(w, coverage)
    result = ThroughputResult(coverage=coverage)
    os.makedirs(run_dir, exist_ok=True)
    if not pairs:
        if refresh_index:
            files = layout.write_index(run_dir, path)
            w.line(f"\nResults written to {run_dir} ({len(files)} files)")
        return result

    load.plan(column for _counter, columns in pairs for column, _instance in columns)
    for counter, columns in pairs:
        if not columns:
            continue
        indices = [column for column, _instance in columns]
        w.line(f"\nCharting {len(indices)} {counter} columns...")
        try:
            series = load.get(indices)
        except NoSamplesError as error:
            raise lib.DescribeError(str(error)) from error
        table = lib.CounterTable(counter, lib._rows(series, dict(columns), "unknown_vmdk"))
        lib._write_category(run_dir, counter, [lib._row_line(r) for r in table.rows],
                            layout.KIND_VMDK, top)
        result.stats_files.append(layout.category_path(counter))
        overview = _overview_chart(run_dir, counter, table.rows, series, overview_lines)
        if overview:
            result.charts.append(overview)
            w.line(f"  chart: {os.path.join(run_dir, overview)}")
        for relative in _instance_charts(run_dir, counter, table.rows, series, top):
            result.charts.append(relative)
        load.release(indices)

    if refresh_index:
        files = layout.write_index(run_dir, path)
        w.line(f"\nResults written to {run_dir} ({len(files)} files)")
    w.line(f"Throughput charts written: {len(result.charts)}")
    return result


def attach_throughput_to_full_run(path: str, out: TextIO,
                                  err: Optional[TextIO] = None,
                                  run_dir: Optional[str] = None,
                                  top: Optional[int] = None,
                                  color: bool = True,
                                  load: Optional[CaptureLoad] = None) -> int:
    """Hook for ``esxtop-viz all``: add throughput charts and a coverage note.

    Returns 0. A capture with no throughput counters is still a successful
    report: the missing directions are printed, not treated as an error.
    Unexpected parse failures propagate as :class:`describe.DescribeError`.
    """
    throughput_report(path, out, err, run_dir=run_dir, top=top,
                      color=color, load=load)
    return 0
