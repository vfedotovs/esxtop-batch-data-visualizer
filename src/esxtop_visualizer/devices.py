"""
Full text and chart coverage for physical disk devices (``naa.*``), issue #53.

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

Which devices count is decided by :data:`DEVICE_PREFIXES` (``naa.`` only).
Other prefixes (``eui.``, ``t10.``, NVMe) are reported as skipped, not
silently dropped: see issue #47.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from . import report as layout
from .category import DEFAULT_LINES, _plot
from .extractor import NoSamplesError
from .load import CaptureLoad
from .parser import parse_csv_header
from .visualizer import resolve_figsize, resolve_output_format

#: Device-name prefixes (lower case) that get full coverage. Extending this
#: tuple is all #47 needs to do to bring eui./t10./NVMe devices in.
DEVICE_PREFIXES: Tuple[str, ...] = ("naa.",)

FAMILY_LATENCY = "latency"
FAMILY_IOPS = "iops"
FAMILY_THROUGHPUT = "throughput"
FAMILIES = (FAMILY_LATENCY, FAMILY_IOPS, FAMILY_THROUGHPUT)

_FAMILY_RULES = (
    (FAMILY_LATENCY, re.compile(r"MilliSec/", re.IGNORECASE)),
    (FAMILY_IOPS, re.compile(r"^(Commands|Reads|Writes)/sec$", re.IGNORECASE)),
    (FAMILY_THROUGHPUT, re.compile(r"^MBytes\b.*/sec$", re.IGNORECASE)),
)
_DEVICE_CATEGORY = re.compile(r"^Physical Disk SCSI Device\((?P<device>[^)]*)\)$",
                              re.IGNORECASE)


def is_covered_device(name: str) -> bool:
    """Whether ``name`` is a device this report covers (see :data:`DEVICE_PREFIXES`)."""
    return name.lower().startswith(DEVICE_PREFIXES)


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


def discover_devices(path: str) -> DeviceInventory:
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
        if not is_covered_device(device):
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

    @property
    def charts(self) -> int:
        return sum(1 + len(r.device_charts) for r in self.results)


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


def device_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                  run_dir: Optional[str] = None, top: Optional[int] = None,
                  lines: Optional[int] = None, color: bool = True,
                  fmt: Optional[str] = None, size: Optional[str] = None,
                  width: Optional[float] = None, height: Optional[float] = None,
                  load: Optional[CaptureLoad] = None) -> DeviceRunResult:
    """Stats and charts for every in-scope counter of every ``naa.*`` device.

    Args:
        run_dir: results directory (see :func:`describe.resolve_run_dir`)
        top: devices that get their own ``devices/<device>/`` stats file and
            chart per counter, highest average first (default 20; 0 = all)
        lines: devices drawn on each cross-device chart (default 10; 0 = all)
        fmt, size, width, height: chart format and size, as for ``category``
        load: shared :class:`~esxtop_visualizer.load.CaptureLoad`

    Raises:
        describe.DescribeError: bad input, no covered devices, no in-scope
            counters, or nothing with numeric samples.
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
    run_dir = lib.resolve_run_dir(path, run_dir)
    top = lib.resolve_top(top)
    load = load or CaptureLoad(path)

    inventory = discover_devices(path)
    w.line()
    w.line(w.bold("Physical Disk SCSI Device Coverage (naa.*)"))
    w.line("=" * 42)
    if not inventory.devices:
        raise lib.DescribeError(f"no physical disk SCSI devices (naa.*) found in '{path}'")
    w.line(f"Devices covered: {len(inventory.devices)}")
    if inventory.skipped:
        w.line(f"Skipped {len(inventory.skipped)} physical disk devices that are not naa.* "
               f"({', '.join(inventory.skipped[:3])}{', ...' if len(inventory.skipped) > 3 else ''})"
               "; other prefixes are not covered yet (issue #47).")
    if not inventory.counters:
        raise lib.DescribeError(
            f"no latency, IOPS or throughput counters for naa.* devices in '{path}'")

    load.plan(column for entry in inventory.counters for column, _device in entry.pairs)
    devices_dir = os.path.join(run_dir, layout.DEVICES_DIR)
    results: List[DeviceCounterResult] = []
    for entry in inventory.counters:
        columns = [column for column, _device in entry.pairs]
        names = dict(entry.pairs)
        w.line(f"\nExtracting {len(columns)} {entry.counter} columns ({entry.family})...")
        try:
            series = load.get(columns)
        except NoSamplesError:
            w.warn(f"Warning: no numeric samples for '{entry.counter}'; skipped.")
            load.release(columns)
            continue
        rows = lib._rows(series, names, "unknown_device")
        _print_table(w, f"PHYSICAL DISK  {entry.counter}  ({entry.family})", rows)

        report_rows = layout.parse_rows(lib._row_line(r) for r in rows)
        ordered = sorted(report_rows, key=lambda r: r.sort_key, reverse=True)
        table_path = os.path.join(devices_dir, layout.category_path(entry.counter))
        _write(table_path, layout._table(entry.counter, ordered, layout.KIND_DEVICE))

        drawable = sorted((r for r in rows if r.average is not None),
                          key=lambda r: r.average, reverse=True)
        if not drawable:
            w.warn(f"Warning: '{entry.counter}' has no numeric samples on any device; "
                   "no chart.")
            load.release(columns)
            continue
        chart_path = os.path.join(
            devices_dir, layout.safe_component(entry.counter) + "." + image_format)
        chosen = drawable[:lines] if lines else drawable
        _plot(chart_path, entry.counter, chosen, series, len(drawable), image_format, figsize)

        per_device = drawable[:top] if top else drawable
        stats_by_column = {int(r.column): r for r in ordered}
        device_charts = []
        for row in per_device:
            stats_row = stats_by_column[row.column]
            rel = layout.instance_path(row.name, entry.counter, "txt", layout.KIND_DEVICE)
            _write(os.path.join(run_dir, rel), layout._instance_text(entry.counter, stats_row))
            png = layout.instance_path(row.name, entry.counter, image_format,
                                       layout.KIND_DEVICE)
            _plot(os.path.join(run_dir, png), entry.counter, [row], series, 1,
                  image_format, figsize)
            device_charts.append(os.path.join(run_dir, png))
        w.line(f"\nCharts written for {len(per_device)} of {len(drawable)} devices "
               f"and one {entry.counter} chart for {len(chosen)}.")
        results.append(DeviceCounterResult(entry.counter, entry.family, rows,
                                           table_path, chart_path, device_charts))
        load.release(columns)

    if not results:
        raise lib.DescribeError(f"no numeric samples for any naa.* counter in '{path}'")
    w.line()
    w.line(w.bold("Physical Disk Coverage Complete!"))
    lib._finish_run(w, run_dir, path)
    return DeviceRunResult(run_dir, inventory.devices, inventory.skipped, results)
