"""
Full text and chart coverage for physical disk devices (``naa.*`` and, with #47,
``eui.*``/``t10.*``/NVMe), issue #53.

VM VMDKs get a stats table and a chart per category. Physical disk devices
used to get only the driver-latency tables (:func:`describe.pdisk_report`,
average and maximum). :func:`device_report` gives ``naa.*`` devices the same
coverage for every counter family in scope, from one shared
:class:`~esxtop_visualizer.load.CaptureLoad`:

* latency   -- every ``... MilliSec/...`` counter (driver, kernel, queue, guest)
* iops      -- ``Commands/sec``, ``Reads/sec``, ``Writes/sec``
* throughput -- ``MBytes Read/sec``, ``MBytes Written/sec``

Only counters that exist in the capture are produced. For each counter::

    <run_dir>/devices/<category>.txt              MIN/AVG/MAX of every device
    <run_dir>/devices/<category>.png              the ``lines`` busiest devices
    <run_dir>/devices/<device>/<category>.txt     one device, worst ``top``
    <run_dir>/devices/<device>/<category>.png     one device, same ``top``

The cross-device files live in ``devices/`` rather than the run root so a
counter both VMDKs and devices have (``Commands/sec``) cannot overwrite the
VMDK table. Per-device paths are those of :mod:`esxtop_visualizer.report`, so
the driver-latency files :func:`describe.pdisk_report` writes are identical.

Which devices count is decided by :func:`describe.pdisk_prefixes` (#47):
``naa.``, ``eui.`` and ``t10.`` by default (NVMe namespaces show up as
``eui.*``/``t10.NVMe*``), or ``$ESXTOP_PDISK_PREFIXES``. Devices with other
prefixes (``mpx.*``) are reported as skipped, not silently dropped.

The charts are drawn by the full run (:mod:`fullrun`): :func:`device_jobs` is
one of its :data:`fullrun.SOURCES`, and its text tables are written by the
jobs' report hook from the same read, so ``esxtop-viz all`` and
``esxtop-viz devices`` write the same device files and no chart twice.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from . import report as layout
from .category import DEFAULT_LINES
from .failures import FailureLog
from .load import CaptureLoad
from .parser import parse_csv_header

FAMILY_LATENCY = "latency"
FAMILY_IOPS = "iops"
FAMILY_THROUGHPUT = "throughput"
FAMILIES = (FAMILY_LATENCY, FAMILY_IOPS, FAMILY_THROUGHPUT)

_FAMILY_RULES = (
    (FAMILY_LATENCY, re.compile(r"MilliSec/", re.IGNORECASE)),
    (FAMILY_IOPS, re.compile(r"^(Commands|Reads|Writes)/sec$", re.IGNORECASE)),
    (FAMILY_THROUGHPUT, re.compile(r"^MBytes\b.*/sec$", re.IGNORECASE)),
)
_DEVICE_CATEGORY = re.compile(
    r"^Physical Disk (?:SCSI|NVMe) Device\((?P<device>[^)]*)\)$", re.IGNORECASE)


def device_prefixes(prefixes: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """The covered device-name prefixes; the same rule as the pdisk report (#47)."""
    return lib.pdisk_prefixes(prefixes)


def is_covered_device(name: str, prefixes: Optional[Sequence[str]] = None) -> bool:
    """Whether ``name`` is a device this report covers (see :func:`device_prefixes`)."""
    return lib._pdisk_device_ok(name, device_prefixes(prefixes))


def counter_family(counter: str) -> Optional[str]:
    """``latency``, ``iops``, ``throughput``, or ``None`` for a counter out of scope."""
    for family, pattern in _FAMILY_RULES:
        if pattern.search(counter):
            return family
    return None


@dataclass
class DeviceCounter:
    """One counter of the covered devices: its family and ``(column, device)`` pairs."""

    counter: str
    family: str
    pairs: List[Tuple[int, str]] = field(default_factory=list)


@dataclass
class DeviceInventory:
    """What :func:`discover_devices` found in a header."""

    devices: List[str]
    skipped: List[str]
    counters: List[DeviceCounter]


def discover_devices(path: str, prefixes: Optional[Sequence[str]] = None) -> DeviceInventory:
    """Covered devices, skipped (other-prefix) devices and their in-scope counters.

    Counters are ordered latency, iops, throughput, then by name.
    """
    devices, skipped = set(), set()
    by_counter: Dict[str, DeviceCounter] = {}
    for column in parse_csv_header(path):
        match = _DEVICE_CATEGORY.match(column.category)
        if not match:
            continue
        device = match.group("device")
        if not is_covered_device(device, prefixes):
            skipped.add(device)
            continue
        devices.add(device)
        family = counter_family(column.counter)
        if family is None:
            continue
        entry = by_counter.setdefault(column.counter, DeviceCounter(column.counter, family))
        entry.pairs.append((column.index, device))
    counters = sorted(by_counter.values(),
                      key=lambda c: (FAMILIES.index(c.family), c.counter))
    return DeviceInventory(sorted(devices), sorted(skipped), counters)


@dataclass
class DeviceCounterResult:
    """What one counter produced."""

    counter: str
    family: str
    rows: List[lib.LatencyRow]
    table_path: str
    chart_path: str
    device_charts: List[str]


@dataclass
class DeviceRunResult:
    """What :func:`device_report` produced."""

    run_dir: str
    devices: List[str]
    skipped: List[str]
    results: List[DeviceCounterResult]
    failures: Optional["FailureLog"] = None

    @property
    def charts(self) -> int:
        return sum(bool(r.chart_path) + len(r.device_charts) for r in self.results)


def _print_table(w: "lib._Writer", result_title: str, rows: Sequence[lib.LatencyRow]) -> None:
    rule = "-" * 80

    def row(*cells):
        widths = ((38, True), (9, False), (9, False), (9, False), (8, False))
        return "  ".join(lib._pad(c, n, left) for c, (n, left) in zip(cells, widths))

    w.line()
    w.line(w.bold(result_title))
    w.line(rule)
    w.line(row("DEVICE", "MIN", "AVG", "MAX", "COLUMN"))
    w.line(rule)
    count = nodata = 0
    for line in lib._sort_rows([lib._row_line(r) for r in rows], descending=True):
        _key, minimum, avg, maximum, col, device, _samples = line.split("\t")
        count += 1
        w.line(row(device, minimum, avg, maximum, col))
        nodata += avg == lib.NO_DATA
    w.line(rule)
    footer = f"  {count} devices"
    if nodata:
        footer += f", {nodata} with no numeric samples"
    w.line(footer)


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _write_text(job, series, run, results: Optional[List["DeviceCounterResult"]],
                fmt: str) -> bool:
    """:attr:`fullrun.Job.report` hook: the device tables for one counter."""
    w = run.writer
    family = counter_family(job.category) or ""
    rows = lib._rows(series, dict(job.pairs), "unknown_device")
    _print_table(w, f"PHYSICAL DISK  {job.category}  ({family})", rows)

    report_rows = layout.parse_rows(lib._row_line(r) for r in rows)
    ordered = sorted(report_rows, key=lambda r: r.sort_key, reverse=True)
    devices_dir = os.path.join(run.run_dir, layout.DEVICES_DIR)
    table_path = os.path.join(devices_dir, layout.category_path(job.category))
    _write(table_path, layout._table(job.category, ordered, layout.KIND_DEVICE))

    drawable = sorted((r for r in rows if r.average is not None),
                      key=lambda r: r.average, reverse=True)
    if not drawable:
        w.warn(f"Warning: '{job.category}' has no numeric samples on any device; "
               "no chart.")
        return False
    stats_by_column = {int(r.column): r for r in ordered}
    per_device = drawable[:run.top] if run.top else drawable
    for row in per_device:
        rel = layout.instance_path(row.name, job.category, "txt", layout.KIND_DEVICE)
        _write(os.path.join(run.run_dir, rel),
               layout._instance_text(job.category, stats_by_column[row.column]))
    if results is not None:
        chart = os.path.join(devices_dir, layout.safe_component(job.category) + "." + fmt)
        results.append(DeviceCounterResult(
            job.category, family, rows, table_path, chart,
            [os.path.join(run.run_dir, layout.instance_path(
                r.name, job.category, fmt, layout.KIND_DEVICE)) for r in per_device]))
    return True


def device_jobs(path: str, prefixes: Optional[Sequence[str]] = None,
                results: Optional[List["DeviceCounterResult"]] = None,
                fmt: str = "png"):
    """:data:`fullrun.SOURCES` entry: one job per in-scope counter of the covered devices.

    Each job's report hook writes ``devices/<category>.txt`` and the ``top``
    per-device ``.txt`` files from the series the charts are drawn from;
    ``results`` (if given) collects a :class:`DeviceCounterResult` per counter.
    """
    from .fullrun import Job

    def report(job, series, run):
        return _write_text(job, series, run, results, fmt)

    return [Job(entry.counter, entry.pairs, kind=layout.KIND_DEVICE,
                chart_dir=layout.DEVICES_DIR, report=report, skip_empty=True)
            for entry in discover_devices(path, prefixes).counters]


def print_inventory(w: "lib._Writer", inventory: DeviceInventory,
                    prefixes: Optional[Sequence[str]] = None) -> None:
    """The coverage header: which devices are covered and which were skipped."""
    label = lib._prefix_label(device_prefixes(prefixes))
    w.line()
    title = f"Physical Disk Device Coverage ({label})"
    w.line(w.bold(title))
    w.line("=" * len(title))
    w.line(f"Devices covered: {len(inventory.devices)}")
    if inventory.skipped:
        shown = ", ".join(inventory.skipped[:3]) + (", ..." if len(inventory.skipped) > 3
                                                    else "")
        w.line(f"Skipped {len(inventory.skipped)} physical disk devices that are not "
               f"{label} ({shown}); add their prefix to ${lib.PDISK_PREFIXES_ENV} "
               "to cover them.")


def device_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                  run_dir: Optional[str] = None, top: Optional[int] = None,
                  lines: Optional[int] = None, color: bool = True,
                  fmt: Optional[str] = None, size: Optional[str] = None,
                  width: Optional[float] = None, height: Optional[float] = None,
                  load: Optional[CaptureLoad] = None, workers: Optional[int] = None,
                  prefixes: Optional[Sequence[str]] = None) -> DeviceRunResult:
    """Stats and charts for every in-scope counter of every covered device.

    Args:
        run_dir: results directory (see :func:`describe.resolve_run_dir`)
        top: devices that get their own ``devices/<device>/`` stats file and
            chart per counter, highest average first (default 20; 0 = all)
        lines: devices drawn on each cross-device chart (default 10; 0 = all)
        fmt, size, width, height: chart format and size, as for ``category``
        load: shared :class:`~esxtop_visualizer.load.CaptureLoad`
        workers: chart worker processes (see :func:`pool.resolve_workers`)
        prefixes: covered device prefixes (see :func:`device_prefixes`)

    Raises:
        describe.DescribeError: bad input, no covered devices, no in-scope
            counters, or nothing with numeric samples.
    """
    from .fullrun import render_full_run
    from .visualizer import resolve_figsize, resolve_output_format

    lines = DEFAULT_LINES if lines is None else lines
    if lines < 0:
        raise lib.DescribeError("the number of chart lines must be 0 or more")
    try:
        image_format = resolve_output_format(None, fmt)
        resolve_figsize(size=size, width=width, height=height)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error
    w = lib._Writer(out, err, color)
    lib.check_input_file(path)
    run_dir = lib.resolve_run_dir(path, run_dir)

    inventory = discover_devices(path, prefixes)
    label = lib._prefix_label(device_prefixes(prefixes))
    if not inventory.devices:
        raise lib.DescribeError(f"no physical disk devices ({label}) found in '{path}'")
    print_inventory(w, inventory, prefixes)
    if not inventory.counters:
        raise lib.DescribeError(
            f"no latency, IOPS or throughput counters for {label} devices in '{path}'")

    results: List[DeviceCounterResult] = []
    run = render_full_run(
        path, run_dir, out, err, top=top, lines=lines, fmt=image_format, size=size,
        width=width, height=height, load=load, workers=workers, color=color,
        sources=[lambda p: device_jobs(p, prefixes, results, image_format)])
    written = {os.path.join(run_dir, rel) for rel in run.charts}
    for result in results:
        if result.chart_path not in written:
            result.chart_path = ""
        result.device_charts = [c for c in result.device_charts if c in written]
    if not results:
        raise lib.DescribeError(f"no numeric samples for any {label} counter in '{path}'")
    w.line()
    w.line(w.bold("Physical Disk Coverage Complete!"))
    lib._finish_run(w, run_dir, path)
    return DeviceRunResult(run_dir, inventory.devices, inventory.skipped, results,
                           run.failures)
