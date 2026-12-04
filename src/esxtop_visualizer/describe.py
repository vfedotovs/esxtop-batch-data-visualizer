"""
The describe pipeline: capture overview, VM VMDK latency tables and the
physical-disk report, as one Python implementation.

This module replaces the report logic that used to live in three bash/awk
scripts (``scripts/describe_extop.sh``, ``scripts/describe_extop_web.sh`` and
``scripts/describe_physical_disk.sh``; the originals are kept for reference
under ``legacy/bash/``). The CLI (:mod:`esxtop_visualizer.cli`), the thin
shell wrappers left in ``scripts/`` and the web app all call the functions
below, so there is one implementation to test and to fix.

Three reports are provided, each writing text to a stream:

* :func:`describe_report` -- the interactive console summary
  (``make describe``): overview, VM and VMDK lists, then the
  ``Average MilliSec/Write`` and ``Average MilliSec/Read`` tables.
* :func:`vm_stats_report` -- the non-interactive report the web app and
  ``make docker-stats`` show: overview, then one MIN/AVG/MAX table per VM VMDK
  counter discovered in the header.
* :func:`pdisk_report` -- physical-disk (``naa.*``, ``eui.*``, ``t10.*``) driver latency tables
  (``make describe-pdisk``).

The output is byte-for-byte what the bash scripts printed, including their
quirks (row order on ties, the naive comma split used for the VM listing),
so existing users and the parity tests in ``tests/test_describe_parity.py``
see no change.

Results go into one per-run directory (layout: :mod:`esxtop_visualizer.report`):
``<category>.txt`` per category, the worst ``top`` instances as
``<vm>/<vmdk>/<category>.txt`` (``<vm>/rollup/`` for VM-level rollups,
``devices/<device>/`` for physical disks), ``index.txt``, and a Markdown
summary index (``index.md``). No per-column
``col_*.data`` / ``.meta`` files are written, the directory is created on the
first write only, and nothing depends on, or changes, the process working
directory. See :func:`resolve_run_dir` for where the directory goes.

Failures raise :class:`DescribeError` after the partial report has been
written, mirroring the scripts' ``Error: ...`` on stderr and exit status 1.
"""

import io
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Callable, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple

from . import report as layout
from .summary_index import write_summary_index
from .extractor import (
    NoSamplesError,
    TimeSeriesData,
    series_stats,
    numeric_samples,
)
from .load import CaptureLoad
from .parser import ColumnMetadata, discover_vmdk_categories, parse_csv_header
from .stats_export import SummaryCollector, format_table, is_latency_counter
from .summary import CaptureOverview, capture_overview


class DescribeError(Exception):
    """A report could not be completed.

    ``str(error)`` is the message the scripts printed after ``Error: ``. An
    empty message means the report stopped on purpose (the user answered
    "n" at the prompt) and nothing should be printed on stderr.
    """

    def __init__(self, message: str = "", exit_code: int = 1):
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------

BOLD = "\033[1m"
RESET = "\033[0m"


class _Writer:
    """Thin wrapper over the output streams that knows about colour."""

    def __init__(self, out: TextIO, err: Optional[TextIO], color: bool):
        self.out = out
        self.err = err if err is not None else io.StringIO()
        self.color = color

    def line(self, text: str = "") -> None:
        self.out.write(text + "\n")

    def bold(self, text: str) -> str:
        return f"{BOLD}{text}{RESET}" if self.color else text

    def warn(self, text: str) -> None:
        self.err.write(text + "\n")


def _pad(text: str, width: int, left: bool) -> str:
    """Pad like C ``printf("%-Ns")``: the width counts bytes, not characters.

    bash's printf pads by byte count, so a non-ASCII VM name gets fewer pad
    characters than its character length suggests. Matching that keeps the
    report identical to the script output.
    """
    fill = max(0, width - len(text.encode("utf-8", "surrogateescape")))
    return text + " " * fill if left else " " * fill + text


def _nl(lines: Iterable[str]) -> List[str]:
    """Number lines the way GNU ``nl`` does by default (``%6d<TAB>``).

    Empty lines are not numbered; ``nl`` prints the blank number field.
    """
    out = []
    number = 0
    for text in lines:
        if text:
            number += 1
            out.append(f"{number:6d}\t{text}")
        else:
            out.append(" " * 7)
    return out


def _uniq(items: Iterable[str]) -> List[str]:
    """Collapse runs of equal adjacent items, like ``uniq``."""
    out: List[str] = []
    for item in items:
        if not out or out[-1] != item:
            out.append(item)
    return out


_SORT_N = re.compile(r"[ \t]*(-?)(\d*)(?:\.(\d*))?")


def _sort_n_value(text: str) -> Decimal:
    """Numeric value of a leading field as GNU ``sort -n`` reads it.

    Only an optional minus, digits and a decimal point are understood;
    anything else ("inf", "nan", "n/a") compares as zero.
    """
    match = _SORT_N.match(text)
    sign, whole, fraction = match.group(1), match.group(2), match.group(3) or ""
    if not whole and not fraction:
        return Decimal(0)
    return Decimal(f"{sign}{whole or '0'}.{fraction or '0'}")


def _sort_rows(lines: Sequence[str], descending: bool) -> List[str]:
    """Order tab-separated rows like ``sort -k1,1n`` / ``sort -k1,1nr``.

    The first field is compared numerically; ties fall back to comparing the
    whole line in ascending code-point order (the C / C.UTF-8 collation), as
    GNU sort's last-resort comparison does even when the key is reversed.
    """
    keyed = [(_sort_n_value(line.split("\t", 1)[0]), line) for line in lines]
    keyed.sort(key=lambda item: item[1])
    keyed.sort(key=lambda item: item[0], reverse=descending)
    return [line for _value, line in keyed]


# --------------------------------------------------------------------------
# Input checks and capture overview
# --------------------------------------------------------------------------

def check_input_file(path: str) -> None:
    """Fail with the scripts' messages unless ``path`` is a non-empty file."""
    if not path or not os.path.isfile(path):
        raise DescribeError(f"esxtop batch capture csv file '{path}' is required!")
    if os.path.getsize(path) == 0:
        raise DescribeError(f"The file '{path}' is empty!")
    if not os.access(path, os.R_OK):
        raise DescribeError(f"The file '{path}' is not readable!")


def _iter_lines(path: str) -> Iterable[str]:
    """Yield the file's lines split on LF only, without the LF."""
    with open(path, encoding="utf-8", errors="surrogateescape", newline="\n") as handle:
        for line in handle:
            yield line[:-1] if line.endswith("\n") else line


def read_overview(path: str) -> CaptureOverview:
    """:func:`esxtop_visualizer.summary.capture_overview`, failing as a report.

    A capture with no recognised timestamp (or no header) raises
    :class:`DescribeError` with the overview's own message, which is what the
    scripts printed after ``Error: `` when ``capture_overview.py`` failed.
    """
    try:
        return capture_overview(path)
    except ValueError as error:  # NoSamplesError is a ValueError
        raise DescribeError(str(error)) from error


def _duration_seconds(overview: CaptureOverview) -> int:
    """Whole seconds, truncated, as ``capture_overview.py`` printed them."""
    return int(overview.duration_seconds)


def _first_line(path: str) -> str:
    for line in _iter_lines(path):
        return line
    return ""


def virtual_disk_instances(path: str) -> Tuple[List[str], List[str]]:
    """VM-level and per-VMDK ``Virtual Disk`` entries from the header.

    Returns ``(vms, vmdks)``: each entry is the header's category with spaces
    removed (``VirtualDisk(vm1)``, ``VirtualDisk(vm1:scsi0:0)``), adjacent
    repeats collapsed, in header order.

    Raises:
        DescribeError: if the header has no Virtual Disk column at all.
    """
    entries = []
    for cell in _first_line(path).split(","):
        parts = cell.replace(" ", "").split("\\")
        category = parts[3] if len(parts) > 3 else ""
        if "VirtualDisk" in category:
            entries.append(category)
    if not entries:
        raise DescribeError(f"no virtual machines found in '{path}'")
    vms = _uniq(e for e in entries if "scsi" not in e)
    vmdks = _uniq(e for e in entries if "scsi" in e)
    return vms, vmdks


# --------------------------------------------------------------------------
# Column selection and extraction
# --------------------------------------------------------------------------

def _column_lines(columns: Sequence[ColumnMetadata]) -> List[Tuple[ColumnMetadata, str]]:
    """Each column with the line ``find_column_idx.py`` printed for it."""
    return [(col, f"Column {col.index} RAW {col.original}' ") for col in columns]


_VMDK_NAME = re.compile(r".*Virtual Disk\((.*)\)\\Average.*")
_DEVICE_NAME = re.compile(r".*Physical Disk (?:SCSI|NVMe) Device\(([^)]*)\)\\Average.*",
                          re.IGNORECASE)


@dataclass
class SelectedColumns:
    """Columns picked for one latency table, with the listing the scripts
    saved as ``*__all_col_ids``."""

    columns: List[int] = field(default_factory=list)
    names: Dict[int, str] = field(default_factory=dict)
    listing: List[str] = field(default_factory=list)


def _select(lines, keep: Callable[[str], bool], name_re, unknown: str) -> SelectedColumns:
    selected = SelectedColumns()
    for col, text in lines:
        if not keep(text):
            continue
        selected.listing.append(text)
        selected.columns.append(col.index)
        match = name_re.match(text)
        selected.names[col.index] = match.group(1) if match and match.group(1) else unknown
    return selected


# --------------------------------------------------------------------------
# Per-run output directory
# --------------------------------------------------------------------------

def default_run_dir(path: str, now: Optional[datetime] = None) -> str:
    """``<capture>_report_<YYYYmmdd-HHMMSS>``, relative to the current directory.

    ``<capture>`` is the file name without its extension, worked out as the
    scripts did (``basename "${input_file%.*}"``).
    """
    stem = path.rsplit(".", 1)[0] if "." in path else path
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{os.path.basename(stem.rstrip('/'))}_report_{stamp}"


def resolve_run_dir(path: str, run_dir: Optional[str] = None) -> str:
    """The run directory: ``run_dir``, else ``$ESXTOP_RUN_DIR``, else
    :func:`default_run_dir`. Nothing is created here."""
    return run_dir or os.environ.get("ESXTOP_RUN_DIR") or default_run_dir(path)


def resolve_top(top: Optional[int] = None) -> int:
    """Per-instance files per category: ``top``, else ``$ESXTOP_REPORT_TOP``,
    else 20. ``0`` means every instance."""
    if top is None:
        text = os.environ.get("ESXTOP_REPORT_TOP") or str(layout.DEFAULT_TOP)
        try:
            top = int(text)
        except ValueError:
            raise DescribeError(f"ESXTOP_REPORT_TOP must be a whole number, not {text!r}")
    if top < 0:
        raise DescribeError("the per-instance file count (ESXTOP_REPORT_TOP) must be 0 or more")
    return top


def _write_category(run_dir: str, counter: str, lines: List[str], kind: str,
                    top: int) -> None:
    layout.write_category_report(run_dir, counter, layout.parse_rows(lines), kind, top)


def _finish_run(w: "_Writer", run_dir: str, path: str) -> None:
    write_summary_index(run_dir, path)
    files = layout.write_index(run_dir, path)
    w.line(f"\nResults written to {run_dir} ({len(files)} files)")


# --------------------------------------------------------------------------
# Single-pass summary
# --------------------------------------------------------------------------

def _summarise(load: CaptureLoad, columns: List[int],
               w: "_Writer") -> Dict[int, TimeSeriesData]:
    """Series for ``columns`` from the run's shared load; no per-column files.

    The columns are handed back to ``load`` afterwards (the returned series
    stay valid), so a run that reads many categories holds one category's
    worth of series at a time once they are summarised.
    """
    try:
        results = load.get(columns)
    except NoSamplesError as error:
        raise DescribeError(str(error)) from error
    load.release(columns)

    duplicates = max(ts.duplicates for ts in results.values())
    if duplicates:
        w.warn(f"Warning: {duplicates} rows repeat an earlier timestamp; "
               f"the later value replaced the earlier one.")
    w.line(f"Summarised {len(results)} columns (no per-column files written).")
    return results


@dataclass
class LatencyRow:
    """One column's numbers in a latency table (``None`` when it has no data)."""

    column: int
    name: str
    samples: int
    minimum: Optional[float]
    average: Optional[float]
    maximum: Optional[float]


def _stats_row(column: int, name: str, series: TimeSeriesData) -> LatencyRow:
    # Filter the samples once and take the figures and the count from that
    # (series_stats(series) plus numeric_samples(series) filtered it twice).
    values = numeric_samples(series)
    stats = series_stats(values)
    if stats is None:
        return LatencyRow(column, name, 0, None, None, None)
    return LatencyRow(column, name, len(values),
                      stats.minimum, stats.average, stats.maximum)


NO_DATA = "n/a"


def _fmt(value: Optional[float]) -> str:
    return NO_DATA if value is None else f"{value:.4f}"


def _row_line(row: LatencyRow) -> str:
    """``sort_key min avg max column name samples``, tab separated."""
    sort_key = "-1" if row.average is None else f"{row.average:.10f}"
    return "\t".join((sort_key, _fmt(row.minimum), _fmt(row.average), _fmt(row.maximum),
                      str(row.column), row.name, str(row.samples)))


def _rows(results: Dict[int, TimeSeriesData], names: Dict[int, str],
          unknown: str) -> List[LatencyRow]:
    return [_stats_row(column, names.get(column, unknown), series)
            for column, series in results.items()]


# --------------------------------------------------------------------------
# Console describe (was scripts/describe_extop.sh)
# --------------------------------------------------------------------------

def _stdin_confirm(prompt: str) -> Optional[str]:
    """Read one answer from stdin; ``None`` at end of input."""
    if sys.stdin.isatty():
        sys.stderr.write(prompt)
        sys.stderr.flush()
    line = sys.stdin.readline()
    if not line:
        return None
    return line


def describe_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                    run_dir: Optional[str] = None, top: Optional[int] = None,
                    color: bool = True,
                    answer: Optional[Callable[[str], Optional[str]]] = None,
                    load: Optional[CaptureLoad] = None) -> str:
    """The interactive console summary (``make describe``).

    Args:
        path: Capture CSV.
        out: Stream for the report.
        err: Stream for warnings (defaults to a discarded buffer).
        run_dir: Per-run output directory (see :func:`resolve_run_dir`).
        top: Per-instance files per category (see :func:`resolve_top`).
        color: Emit ANSI bold for headings.
        answer: Called with the prompt; returns the user's reply, or ``None``
            at end of input. Defaults to reading stdin. Pass
            ``lambda _prompt: "y"`` to run non-interactively.
        load: Shared :class:`~esxtop_visualizer.load.CaptureLoad`; the Write
            and Read tables then come from one pass over the capture.

    Returns:
        The run directory written.

    Raises:
        DescribeError: on invalid input, or when the user declines to go on.
    """
    w = _Writer(out, err, color)
    check_input_file(path)
    run_dir = resolve_run_dir(path, run_dir)
    top = resolve_top(top)
    answer = answer or _stdin_confirm
    load = load or CaptureLoad(path)

    w.line("Extracting values for summary report...please wait")
    w.line("Reading capture overview (hostname, datapoint count, timestamps, interval)...")
    overview = read_overview(path)

    rule = "=" * 42
    w.line()
    w.line(" " + w.bold("ESXTOP Batch Mode Summary Report"))
    w.line(rule)
    w.line(f"🔹 Hostname                        : {' '.join(overview.hostnames)}")
    w.line(f"🔹 Data Point Count                : {overview.sample_count}")
    w.line(f"🔹 First Timestamp                 : {overview.first_text}")
    w.line(f"🔹 Last  Timestamp                 : {overview.last_text}")
    w.line(f"🕒 Time interval between timestamps: {_duration_seconds(overview)} seconds")
    w.line(rule)

    vms, vmdks = virtual_disk_instances(path)
    w.line("\n\n-- VM list that where on host during esxtop run")
    for text in _nl(vms):
        w.line(text)
    w.line("\n\n-- scsiX:X (ONLY vmdk) list for each vm --")
    for text in _nl(vmdks):
        w.line(text)

    w.line("\n\nDo you wish to continue with summary table of average write "
           "latency at VM level? (y/n)\n")
    reply = answer("Your choice: ")
    if reply is None:
        raise DescribeError("no answer given at the prompt (end of input)")
    reply = reply.strip(" \t\n")
    if reply[:1] in ("y", "Y"):
        w.line("Continuing with script...")
    elif reply[:1] in ("n", "N"):
        w.line("Exiting.")
        raise DescribeError("")
    else:
        w.line("Invalid input. Please enter y or n.")
        raise DescribeError("")

    lines = _column_lines(parse_csv_header(path))
    # Both tables come from one pass over the capture.
    for planned in ("Write", "Read"):
        load.plan(_select(lines, lambda text, c=f"Average MilliSec/{planned}": c in text,
                          _VMDK_NAME, "unknown_vmdk").columns)

    for direction, verb in (("Write", "write"), ("Read", "read")):
        counter = f"Average MilliSec/{direction}"
        if direction == "Read":
            w.line("\n\n" + rule)
            w.line("Creating SCSI Read Latency Table...")
            w.line(rule)
        w.line(f"Finding {counter} column indexes and SCSI names...")
        selected = _select(lines, lambda text: counter in text, _VMDK_NAME, "unknown_vmdk")
        if not selected.listing:
            raise DescribeError(f"no matching columns for '{counter}' in '{path}'")

        w.line(f"Counting SCSI {direction} indexes...")
        w.line(f"Found SCSI {direction} index count: {len(selected.listing)}")
        if direction == "Write":
            w.line("Creating on disk datapiont files for each SCSI index...")
            w.line("\n\n-- VMDK list aligned to column indices --")
        else:
            w.line("Creating on disk datapoint files for each SCSI Read index...")
            w.line("\n\n-- VMDK list aligned to column indices (Read) --")
        for index in selected.columns:
            w.line(f"Column {_pad(str(index), 8, True)}  {selected.names[index]}")

        if direction == "Write":
            w.line("Started extracting data points based on index list...")
        else:
            w.line("Started extracting Read data points based on index list...")
        w.line(f"Extracting {len(selected.columns)} columns in a single pass (efficient)...")
        results = _summarise(load, selected.columns, w)
        w.line("Extraction complete!" if direction == "Write" else "Read extraction complete!")

        w.line(f"Creating vdisk average and max {verb} latency ms table for each "
               "vmdk (sorted by average)...")
        lines_out = [_row_line(r) for r in _rows(results, selected.names, "unknown_vmdk")]
        w.line()
        w.line(w.bold(f"SCSI {direction} Latency Summary ({counter})"))
        w.line(rule)
        # Ascending by average, columns with no numeric samples last.
        ordered = _sort_rows(lines_out, descending=False)
        ordered = ([t for t in ordered if t.split("\t")[1] != NO_DATA]
                   + [t for t in ordered if t.split("\t")[1] == NO_DATA])
        for text in ordered:
            _key, _min, avg, maximum, col, name, _samples = text.split("\t")
            w.line(f"VMDK: {name}  Column: {col}  Average: {avg}  Max: {maximum}")
            if avg == NO_DATA:
                w.line(f"Warning: no numeric samples in column {col}")
        _write_category(run_dir, counter, lines_out, layout.KIND_VMDK, top)

    _finish_run(w, run_dir, path)
    return run_dir


# --------------------------------------------------------------------------
# VM VMDK stats (was scripts/describe_extop_web.sh)
# --------------------------------------------------------------------------

@dataclass
class CounterTable:
    """One discovered VM VMDK counter and its per-column statistics."""

    counter: str
    rows: List[LatencyRow]


def _print_overview_block(w: _Writer, overview: CaptureOverview) -> None:
    interval = _duration_seconds(overview)
    if interval >= 60:
        duration = f"{interval} seconds ({interval // 60}m {interval % 60}s)"
    else:
        duration = f"{interval} seconds"
    rule = "=" * 67
    w.line()
    w.line(w.bold("ESXTOP BATCH MODE SUMMARY"))
    w.line(rule)
    for label, value in (
        ("Hostname", " ".join(overview.hostnames)),
        ("Data points", str(overview.sample_count)),
        ("First timestamp", overview.first_text),
        ("Last timestamp", overview.last_text),
        ("Duration", duration),
    ):
        w.line(f"  {_pad(label, 18, True)} : {value}")
    w.line(rule)


def _print_counter_table(w: _Writer, table: CounterTable) -> None:
    rule = "-" * 80

    def row(*cells):
        widths = ((5, True), (30, True), (9, False), (9, False), (9, False), (8, False))
        return "  ".join(_pad(c, n, left) for c, (n, left) in zip(cells, widths))

    w.line()
    w.line(w.bold(table.counter))
    w.line(rule)
    w.line(row("SCOPE", "VMDK", "MIN", "AVG", "MAX", "COLUMN"))
    w.line(rule)
    rows = idle = nodata = 0
    for line in _sort_rows([_row_line(r) for r in table.rows], descending=True):
        _key, minimum, avg, maximum, col, name, samples = line.split("\t")
        if not name:
            continue
        rows += 1
        scope = "vmdk" if ":scsi" in name else "vm"
        w.line(row(scope, name, minimum, avg, maximum, col))
        if avg == NO_DATA:
            nodata += 1
        elif samples != "0" and maximum == "0.0000":
            idle += 1
    w.line(rule)
    footer = f"  {rows} columns"
    if idle:
        footer += f", {idle} idle (nothing recorded)"
    if nodata:
        footer += f", {nodata} with no numeric samples"
    w.line(footer)


def _vm_scope(instance: str) -> str:
    return "vmdk" if ":scsi" in instance else "vm"


def _print_extended(w: "_Writer", extended: SummaryCollector, counter: str, scope_of,
                    names: Dict[int, str], results: Dict[int, TimeSeriesData],
                    unknown: str, title: str) -> None:
    rows = extended.add(counter, scope_of, names, results, unknown)
    thresholds = extended.thresholds if is_latency_counter(counter) else None
    for text in format_table(title, rows, thresholds, w.bold):
        w.line(text)


def vm_counter_columns(path: str) -> List[Tuple[str, List[Tuple[int, str]]]]:
    """Every discovered VM VMDK counter with its ``(column, instance)`` pairs.

    Counters are in sorted order, columns in header order.
    """
    by_counter: Dict[str, List[Tuple[int, str]]] = {}
    for category in discover_vmdk_categories(path):
        for column in category.columns:
            by_counter.setdefault(category.counter, [])
            # The scripts read "instance<TAB>column" with bash `read`, which
            # drops a column whose instance is empty; do the same.
            if category.instance:
                by_counter[category.counter].append((column, category.instance))
    return [(counter, by_counter[counter]) for counter in sorted(by_counter)]


def vm_stats_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                    run_dir: Optional[str] = None, top: Optional[int] = None,
                    color: bool = True,
                    load: Optional[CaptureLoad] = None,
                    extended: Optional[SummaryCollector] = None,
                    selection=None) -> List[CounterTable]:
    """The non-interactive VM VMDK report the web app and docker-stats show.

    Writes ``<category>.txt`` and the worst ``top`` instances per counter into
    the run directory. Returns the tables it printed. Every counter's columns
    are read through one shared :class:`~esxtop_visualizer.load.CaptureLoad`
    (``load``, or a new one), so the capture is parsed once, not once per
    counter, within the load's memory budget.

    With ``extended`` (a :class:`~esxtop_visualizer.stats_export.SummaryCollector`)
    each table also shows count, p50/p95/p99 and WARN/CRIT latency flags, and
    ``summary.csv`` / ``summary.json`` are written to the run directory.

    ``selection`` is an optional :class:`esxtop_visualizer.filters.Selection`
    from ``--only`` / ``--exclude`` (issue #56). When given, only the
    selected VMs, VMDKs and categories are tabulated and written.

    Raises:
        DescribeError: on invalid input or when the capture has no samples,
            no Virtual Disk columns or no VM VMDK counters.
    """
    w = _Writer(out, err, color)
    check_input_file(path)
    run_dir = resolve_run_dir(path, run_dir)
    top = resolve_top(top)
    load = load or CaptureLoad(path)
    w.line("Reading capture summary...")
    overview = read_overview(path)
    _print_overview_block(w, overview)

    vms, vmdks = virtual_disk_instances(path)
    counters = vm_counter_columns(path)
    if selection is not None:
        vms = [entry for entry in vms if selection.allows_listing(entry)]
        vmdks = [entry for entry in vmdks if selection.allows_listing(entry)]
        counters = selection.filter_vm_counters(counters)
    rule = "-" * 67
    w.line(f"\n\nVIRTUAL MACHINES ON HOST DURING CAPTURE\n{rule}")
    for text in _nl(vms):
        w.line(text)
    w.line(f"\n\nVIRTUAL DISKS PER VM  (vm:scsiC:T)\n{rule}")
    for text in _nl(vmdks):
        w.line(text)

    if not counters:
        raise DescribeError(f"no VM VMDK categories found in '{path}'.")
    w.line(f"\n\nFound {len(counters)} VM VMDK stat categories.")
    load.plan(column for _counter, pairs in counters for column, _instance in pairs)

    tables = []
    for counter, pairs in counters:
        if not pairs:
            raise DescribeError(f"no matching columns for '{counter}' in '{path}'")
        columns = [column for column, _instance in pairs]
        w.line(f"\nExtracting {len(columns)} {counter} columns in a single pass...")
        results = _summarise(load, columns, w)
        table = CounterTable(counter, _rows(results, dict(pairs), "unknown_vmdk"))
        if extended is None:
            _print_counter_table(w, table)
        else:
            _print_extended(w, extended, counter, _vm_scope, dict(pairs), results,
                            "unknown_vmdk", counter)
        _write_category(run_dir, counter, [_row_line(r) for r in table.rows],
                        layout.KIND_VMDK, top)
        tables.append(table)

    if extended is not None:
        extended.write(run_dir)
    _finish_run(w, run_dir, path)
    return tables


# --------------------------------------------------------------------------
# Physical disks (was scripts/describe_physical_disk.sh)
# --------------------------------------------------------------------------

_PDISK_HEADER = re.compile(r".*Physical Disk (?:SCSI|NVMe) Device\(([^)]*)\).*", re.IGNORECASE)
_PDISK_CATEGORY = re.compile(r"physical disk (?:scsi|nvme) device", re.IGNORECASE)

#: Device-name prefixes the physical-disk report covers. ``naa.`` is an FC/SAS/
#: iSCSI LUN's NAA identifier, ``eui.`` and ``t10.`` are the other persistent
#: identifier forms ESXi uses (NVMe namespaces show up as ``eui.*`` or
#: ``t10.NVMe*``). Not in the list: ``mpx.*`` (local, path-based names).
#: Extend it with ``ESXTOP_PDISK_PREFIXES`` (comma-separated, replaces the
#: default) or the ``prefixes`` argument of the library functions.
DEFAULT_PDISK_PREFIXES = ("naa.", "eui.", "t10.")
PDISK_PREFIXES_ENV = "ESXTOP_PDISK_PREFIXES"


def pdisk_prefixes(prefixes: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """Device-name prefixes to include: argument, else the environment, else default."""
    if prefixes is None:
        raw = os.environ.get(PDISK_PREFIXES_ENV, "")
        prefixes = [p for p in (item.strip() for item in raw.split(",")) if p]
    return tuple(p.lower() for p in prefixes) or DEFAULT_PDISK_PREFIXES


def _pdisk_device_ok(name: str, prefixes: Sequence[str]) -> bool:
    return name.lower().startswith(tuple(prefixes))


def _prefix_label(prefixes: Sequence[str]) -> str:
    return "/".join(f"{p}*" for p in prefixes)


def physical_devices(path: str, prefixes: Optional[Sequence[str]] = None) -> List[str]:
    """Distinct Physical Disk device names in the header, sorted.

    Only devices whose name starts with one of ``prefixes`` (default ``naa.``,
    ``eui.``, ``t10.``; see :data:`DEFAULT_PDISK_PREFIXES`) are returned.
    """
    wanted = pdisk_prefixes(prefixes)
    names = set()
    for cell in _first_line(path).split(","):
        if not _PDISK_CATEGORY.search(cell):
            continue
        match = _PDISK_HEADER.match(cell)
        if match and _pdisk_device_ok(match.group(1), wanted):
            names.add(match.group(1))
    return sorted(names)


def _print_pdisk_table(w: _Writer, title: str, lines: List[str]) -> None:
    rule = "-" * 77

    def row(*cells):
        widths = ((38, True), (9, False), (9, False), (9, False), (8, False))
        return "  ".join(_pad(c, n, left) for c, (n, left) in zip(cells, widths))

    w.line()
    w.line(w.bold(title))
    w.line(rule)
    w.line(row("DEVICE", "MIN ms", "AVG ms", "MAX ms", "COLUMN"))
    w.line(rule)
    count = nodata = 0
    for line in _sort_rows(lines, descending=True):
        _key, minimum, avg, maximum, col, device, _samples = line.split("\t")
        if not device:
            continue
        count += 1
        w.line(row(device, minimum, avg, maximum, col))
        if avg == NO_DATA:
            nodata += 1
    w.line(rule)
    footer = f"  {count} devices"
    if nodata:
        footer += f", {nodata} with no numeric samples"
    w.line(footer)


def _pdisk_select(lines, counter: str,
                  prefixes: Optional[Sequence[str]] = None) -> SelectedColumns:
    wanted = pdisk_prefixes(prefixes)

    def keep(text: str) -> bool:
        match = _DEVICE_NAME.match(text)
        return bool(match) and _pdisk_device_ok(match.group(1), wanted) and counter in text

    return _select(lines, keep, _DEVICE_NAME, "unknown_device")


def _filter_selected(selected: SelectedColumns, selection) -> SelectedColumns:
    """Keep physical-disk columns whose device is in ``selection``."""
    kept = SelectedColumns()
    for column, listing in zip(selected.columns, selected.listing):
        name = selected.names.get(column, "")
        if not selection.allows_device(name):
            continue
        kept.columns.append(column)
        kept.listing.append(listing)
        kept.names[column] = name
    return kept


def _pdisk_columns(lines, selection=None,
                   prefixes: Optional[Sequence[str]] = None) -> List[int]:
    """Read then Write driver-latency columns, the order the report reads them."""
    columns = []
    for direction in ("Read", "Write"):
        counter = f"Average Driver MilliSec/{direction}"
        if selection is not None and not selection.allows_category(counter):
            continue
        selected = _pdisk_select(lines, counter, prefixes)
        if selection is not None:
            selected = _filter_selected(selected, selection)
        columns.extend(selected.columns)
    return columns


def pdisk_report(path: str, out: TextIO, err: Optional[TextIO] = None,
                 run_dir: Optional[str] = None, top: Optional[int] = None,
                 color: bool = True,
                 load: Optional[CaptureLoad] = None,
                 prefixes: Optional[Sequence[str]] = None,
                 extended: Optional[SummaryCollector] = None,
                 selection=None) -> Dict[str, List[LatencyRow]]:
    """Physical-disk driver latency report (``make describe-pdisk``).

    Covers devices named ``naa.*``, ``eui.*`` and ``t10.*`` by default (see
    :data:`DEFAULT_PDISK_PREFIXES`; ``prefixes`` or ``$ESXTOP_PDISK_PREFIXES``
    override it).

    Writes ``<category>.txt`` and ``devices/<device>/<category>.txt`` into the
    run directory. Returns ``{"Read": rows, "Write": rows}``.

    ``selection`` is an optional :class:`esxtop_visualizer.filters.Selection`
    from ``--only`` / ``--exclude`` (issue #56). When given, only the
    selected devices and categories are tabulated and written.

    Raises:
        DescribeError: on invalid input, no matching devices, no driver
            latency columns, or no samples.
    """
    w = _Writer(out, err, color)
    check_input_file(path)
    run_dir = resolve_run_dir(path, run_dir)
    top = resolve_top(top)
    load = load or CaptureLoad(path)
    wanted = pdisk_prefixes(prefixes)
    label = _prefix_label(wanted)
    rule = "=" * 42
    dash = "-" * 42
    w.line()
    w.line(w.bold(f"Physical Disk SCSI Device Analysis ({label})"))
    w.line(rule)
    w.line(f"\nExtracting Physical Disk SCSI Device list ({label})...")

    devices = physical_devices(path, wanted)
    if selection is not None:
        devices = [device for device in devices if selection.allows_device(device)]
    if not devices:
        raise DescribeError(f"no physical disk SCSI devices ({label}) found in '{path}'")
    w.line()
    w.line(w.bold(f"Physical Disk SCSI Devices Found: {sum(1 for d in devices if d)}"))
    w.line(dash)
    for text in _nl(devices):
        w.line(text)
    w.line(dash)

    lines = _column_lines(parse_csv_header(path))
    load.plan(_pdisk_columns(lines, selection, wanted))
    tables: Dict[str, List[LatencyRow]] = {}
    for direction in ("Read", "Write"):
        counter = f"Average Driver MilliSec/{direction}"
        if selection is not None and not selection.allows_category(counter):
            continue
        w.line("\n\n" + rule)
        w.line(f"Creating Physical Disk {direction} Latency Table...")
        w.line(rule)
        selected = _pdisk_select(lines, counter, wanted)
        if selection is not None:
            selected = _filter_selected(selected, selection)
        w.line(f"Found {len(selected.listing)} physical disk {direction.lower()} "
               "latency columns.")
        if not selected.listing:
            raise DescribeError(
                f"no matching columns for Physical Disk SCSI Device ({label}) "
                f"'{counter}' in '{path}'"
            )
        w.line(f"Extracting {len(selected.columns)} columns in a single pass...")
        results = _summarise(load, selected.columns, w)
        rows = _rows(results, selected.names, "unknown_device")
        if selection is not None:
            rows = [row for row in rows if selection.allows_device(row.name)]
        row_lines = [_row_line(r) for r in rows]
        title = f"PHYSICAL DISK {direction.upper()} LATENCY  ({counter})"
        if extended is None:
            _print_pdisk_table(w, title, row_lines)
        else:
            _print_extended(w, extended, counter, lambda _name: "device",
                            selected.names, results, "unknown_device", title)
        _write_category(run_dir, counter, row_lines, layout.KIND_DEVICE, top)
        tables[direction] = rows
        if extended is not None:
            extended.write(run_dir)

    w.line()
    w.line(w.bold("Physical Disk Analysis Complete!"))
    _finish_run(w, run_dir, path)
    return tables


# --------------------------------------------------------------------------
# One entry point for the web app
# --------------------------------------------------------------------------

REPORTS = {
    "describe": vm_stats_report,
    "describe-pdisk": pdisk_report,
}


def plan_report_columns(load: CaptureLoad, reports: Sequence[str],
                        selection=None) -> None:
    """Tell ``load`` every column the named reports will read.

    ``reports`` holds names from :data:`REPORTS`. Run back to back on one
    capture, the reports then share a pass instead of making one each. This
    is only a hint: a capture the reports cannot read (no header, no VM
    VMDK counters) plans nothing and the reports raise their usual errors.
    ``selection`` (issue #56) limits the plan to the filtered columns.
    """
    try:
        if "describe" in reports:
            counters = vm_counter_columns(load.path)
            if selection is not None:
                counters = selection.filter_vm_counters(counters)
            load.plan(column for _counter, pairs in counters
                      for column, _instance in pairs)
        if "describe-pdisk" in reports:
            load.plan(_pdisk_columns(_column_lines(parse_csv_header(load.path)),
                                     selection))
    except (DescribeError, OSError, ValueError):
        pass


@dataclass
class ReportResult:
    """Text of one report run, as the web app shows it."""

    output: str
    success: bool
    error: Optional[str]
    warnings: str = ""


def run_report(name: str, path: str, run_dir: str, color: bool = False,
               top: Optional[int] = None,
               load: Optional[CaptureLoad] = None) -> ReportResult:
    """Run report ``name`` (``describe`` or ``describe-pdisk``) in-process,
    writing its results into ``run_dir``.

    Pass one ``load`` to several calls on the same capture (after
    :func:`plan_report_columns`) to parse it once for all of them.

    Never raises for a report failure: the partial output and the
    ``Error: ...`` text are returned, as the web app expects.
    """
    report = REPORTS[name]
    out, err = io.StringIO(), io.StringIO()
    try:
        report(path, out, err, run_dir=run_dir, top=top, color=color, load=load)
    except DescribeError as error:
        message = f"Error: {error.message}" if error.message else "Report stopped."
        return ReportResult(out.getvalue(), False, message, err.getvalue())
    except (OSError, ValueError) as error:
        return ReportResult(out.getvalue(), False, f"Error: {error}", err.getvalue())
    return ReportResult(out.getvalue(), True, None, err.getvalue())
