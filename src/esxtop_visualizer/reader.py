"""Streaming, column-pruned reader for PDH-CSV esxtop captures (backlog D9).

The old extractor ran every row through :mod:`csv` -- tokenising all of a
34,000-column row to keep a handful of cells -- and kept each sample in a
per-column ``OrderedDict``. This module streams the file one line at a time
and splits only as far as the last requested column; values are stored by
:class:`SampleTable` in one flat ``array('d')`` (8 bytes per sample) instead of
dict entries of boxed floats.

Fast path: a line whose fields are all ``"quoted"`` with no quote or comma
inside any field (every esxtop data row), or a line with no quotes at all, is
split with ``str.split`` -- exactly what :mod:`csv` would return for it. Any
other line (embedded commas or quotes, a quoted newline, a blank line) is read
by :mod:`csv` itself, so the result never differs from the old reader.

Peak memory is one line plus the requested samples, independent of the number
of columns not asked for. A progress line goes to stderr once a load has taken
more than ``ESXTOP_PROGRESS_AFTER`` seconds (default 2); ``ESXTOP_PROGRESS=0``
turns it off.
"""

import csv
import itertools
import os
import sys
import time
from array import array
from datetime import datetime
from operator import itemgetter
from typing import (
    Callable, Dict, Iterable, Iterator, List, Optional, Sequence, TextIO, Tuple,
)

_NAN = float("nan")


class SampleTable:
    """Samples of ``width`` columns over one shared timeline.

    Row-major: the value of column ``j`` at timeline position ``p`` is
    ``values[p * width + j]``. A missing sample (blank, non-numeric or cut-off
    cell) is stored as NaN and flagged in ``missing``, which is only allocated
    once the first missing sample turns up, so a genuine ``nan`` cell still
    reads back as a float, as before.

    A row whose timestamp is already on the timeline replaces that position's
    values in place (and counts in ``duplicates``), matching the old
    ``OrderedDict`` assignment.
    """

    __slots__ = ("width", "timeline", "_index", "values", "missing", "duplicates")

    def __init__(self, width: int):
        self.width = width
        self.timeline: List[datetime] = []
        self._index: Dict[datetime, int] = {}
        self.values = array("d")
        self.missing: Optional[bytearray] = None
        self.duplicates = 0

    def __len__(self) -> int:
        return len(self.timeline)

    def add_row(self, moment: datetime, cells: Sequence[str]) -> None:
        """Add one row of raw cell text (``float()``-parsed; may be short)."""
        width = self.width
        flags = None
        try:
            row = array("d", map(float, cells))
        except ValueError:
            row, flags = self._parse_slow(cells)
        if len(row) < width:  # cut-off row: the absent cells are missing
            flags = flags or bytearray(len(row))
            flags.extend(b"\x01" * (width - len(row)))
            row.extend([_NAN] * (width - len(row)))
        self._store(moment, row, flags)

    def add_values(self, moment: datetime, values: Sequence[Optional[float]]) -> None:
        """Add one row of already-numeric values (``None`` = missing)."""
        row = array("d")
        flags = None
        for k, value in enumerate(values):
            if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
                if flags is None:
                    flags = bytearray(len(values))
                flags[k] = 1
                row.append(_NAN)
            else:
                row.append(float(value))
        self._store(moment, row, flags)

    @staticmethod
    def _parse_slow(cells: Sequence[str]) -> Tuple[array, bytearray]:
        row = array("d")
        flags = bytearray(len(cells))
        for k, cell in enumerate(cells):
            try:
                row.append(float(cell))
            except ValueError:
                row.append(_NAN)
                flags[k] = 1
        return row, flags

    def _store(self, moment: datetime, row: array, flags: Optional[bytearray]) -> None:
        width = self.width
        pos = self._index.get(moment)
        if pos is None:
            self._index[moment] = len(self.timeline)
            self.timeline.append(moment)
            self.values.extend(row)
            if self.missing is not None:
                self.missing.extend(flags if flags is not None else bytes(width))
            elif flags is not None and any(flags):
                self.missing = bytearray(len(self.values) - width)
                self.missing.extend(flags)
            return

        self.duplicates += 1
        start = pos * width
        self.values[start:start + width] = row
        if self.missing is not None:
            self.missing[start:start + width] = flags if flags is not None else bytes(width)
        elif flags is not None and any(flags):
            self.missing = bytearray(len(self.values))
            self.missing[start:start + width] = flags

    def column_values(self, column: int) -> array:
        """Column ``column``'s values in timeline order (NaN where missing)."""
        return self.values[column::self.width] if self.width > 1 else array("d", self.values)

    def column_missing(self, column: int) -> Optional[bytearray]:
        """Column ``column``'s missing flags, or ``None`` if nothing is missing."""
        if self.missing is None:
            return None
        return self.missing[column::self.width]


class Progress:
    """Prints ``Reading NAME: NN% (x/y MB, Ts)`` once a load runs long.

    Silent for the first ``after`` seconds, so small files print nothing. On a
    terminal the line is redrawn in place; otherwise (logs, the web app) one
    line is written at most every ``interval`` seconds.
    """

    def __init__(self, filename: str, stream: Optional[TextIO] = None,
                 after: Optional[float] = None, interval: Optional[float] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.name = os.path.basename(filename)
        try:
            self.total = os.path.getsize(filename)
        except OSError:
            self.total = 0
        self.stream = stream if stream is not None else sys.stderr
        tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self.tty = tty
        if after is None:
            after = float(os.environ.get("ESXTOP_PROGRESS_AFTER", "2"))
        self.after = after
        self.interval = interval if interval is not None else (0.5 if tty else 5.0)
        self.clock = clock
        self.start = clock()
        self.next_at = self.start + after
        self.shown = False

    def update(self, done: int) -> None:
        now = self.clock()
        if now < self.next_at:
            return
        self.next_at = now + self.interval
        self.shown = True
        self._write(done, now, final=False)

    def finish(self, done: int) -> None:
        if self.shown:
            self._write(done, self.clock(), final=True)

    def _write(self, done: int, now: float, final: bool) -> None:
        mb = 1024 * 1024
        pct = 100 if final or not self.total else min(99, int(done * 100 / self.total))
        text = (f"Reading {self.name}: {pct:3d}% "
                f"({done / mb:.0f}/{self.total / mb:.0f} MB, {now - self.start:.0f}s)")
        if self.tty:
            self.stream.write("\r" + text + ("\n" if final else ""))
        else:
            self.stream.write(text + "\n")
        self.stream.flush()


def progress_enabled() -> bool:
    return os.environ.get("ESXTOP_PROGRESS", "1").strip().lower() not in ("0", "no", "false", "off")


class ColumnScanner:
    """Stream ``filename``, yielding ``(timestamp, cells)`` per timestamped row.

    ``cells`` holds the raw text of ``columns`` in the order given -- shorter
    than ``columns`` when the row is cut off. The timestamp is the first cell
    of the row ``parse_timestamp`` accepts, as before; only rows whose first
    cell is not a timestamp (the header, stray lines) are split in full.

    After iteration: ``header`` is the first record, ``first_data_cell`` the
    first cell of the first non-empty record after it (or ``None``),
    ``samples`` the number of timestamped rows, and ``short_rows`` the number
    of non-empty data rows shorter than the header (missing cells are still
    recorded). ``on_header(header)`` runs before any row is yielded, so it can
    reject out-of-range columns early.
    """

    def __init__(self, filename: str, columns: Sequence[int],
                 parse_timestamp: Callable[[str], Optional[datetime]],
                 on_header: Optional[Callable[[List[str]], None]] = None,
                 progress: Optional[Progress] = None):
        self.filename = filename
        self.columns = list(columns)
        self.parse_timestamp = parse_timestamp
        self.on_header = on_header
        self.progress = progress
        self.header: Optional[List[str]] = None
        self.first_data_cell: Optional[str] = None
        self.samples = 0
        self.short_rows = 0
        self.bytes_read = 0

    def _lines(self, handle: TextIO) -> Iterator[str]:
        progress = self.progress
        for line in handle:
            self.bytes_read += len(line)
            if progress is not None:
                progress.update(self.bytes_read)
            yield line

    def __iter__(self) -> Iterator[Tuple[datetime, Sequence[str]]]:
        columns = self.columns
        last = max(columns) if columns else -1
        if len(columns) == 1:
            only = columns[0]
            pick = lambda fields: (fields[only],)  # noqa: E731
        elif columns:
            pick = itemgetter(*columns)
        else:
            pick = lambda fields: ()  # noqa: E731
        parse_timestamp = self.parse_timestamp

        with open(self.filename, newline="", encoding="utf-8-sig") as handle:
            lines = self._lines(handle)
            for raw in lines:
                fields = _fast_split(raw, max(last + 1, 1))
                complete = fields is None
                if complete:
                    # Not a simple line: let csv read the whole record (it pulls
                    # continuation lines of a quoted newline from ``lines``).
                    fields = next(csv.reader(itertools.chain([raw], lines)), [])

                if self.header is None:
                    if not complete:
                        fields = _fast_split(raw, -1)
                        complete = True
                    self.header = list(fields)
                    if self.on_header is not None:
                        self.on_header(self.header)
                elif fields:
                    if self.first_data_cell is None:
                        self.first_data_cell = fields[0]
                    # A truncated row is kept (missing cells become None) but
                    # must be counted so extract_multiple_columns can warn.
                    width = len(fields) if complete else _field_count(raw)
                    if width < len(self.header):
                        self.short_rows += 1
                if not fields:
                    continue

                moment = parse_timestamp(fields[0])
                if moment is None:
                    if not complete:
                        fields = _fast_split(raw, -1)
                    moment = _first_timestamp(fields, parse_timestamp)
                    if moment is None:
                        continue
                self.samples += 1
                yield moment, _cells(fields, columns, pick)

        if self.progress is not None:
            self.progress.finish(self.bytes_read)


def _field_count(raw: str) -> int:
    """Number of CSV fields in a line ``_fast_split`` already accepted."""
    line = raw.rstrip("\r\n")
    if not line:
        return 0
    if '"' not in line:
        return line.count(",") + 1
    # Simple quoted form: "a","b","c" — every comma is a separator.
    return line[1:-1].count('","') + 1


def _cells(fields: Sequence[str], columns: Sequence[int], pick) -> Sequence[str]:
    try:
        return pick(fields)
    except IndexError:
        # Cut-off row: the cells past its end are missing ("" reads as missing).
        return tuple(fields[c] if c < len(fields) else "" for c in columns)


def _first_timestamp(fields: Iterable[str],
                     parse_timestamp: Callable[[str], Optional[datetime]]) -> Optional[datetime]:
    for cell in fields:
        moment = parse_timestamp(cell)
        if moment is not None:
            return moment
    return None


def _fast_split(raw: str, needed: int) -> Optional[List[str]]:
    """Split ``raw`` like :mod:`csv` would, or return ``None`` if unsure.

    ``needed`` is how many leading fields the caller needs (``-1``: all); the
    rest of the line is left unsplit in the final element. Every count below
    runs in C over the whole line, so the checks cost far less than a csv
    tokenise.
    """
    line = raw.rstrip("\r\n")
    if '"' not in line:
        if not line:
            return []  # a blank line, as csv reads it
        return line.split(",", needed) if needed >= 0 else line.split(",")
    if len(line) < 2 or line[0] != '"' or line[-1] != '"':
        return None
    inner = line[1:-1]
    commas = inner.count(",")
    # Every comma must be a '","' separator and every quote part of one: then no
    # field holds a quote or a comma, and splitting on '","' is exact.
    if inner.count('","') != commas or inner.count('"') != 2 * commas:
        return None
    return inner.split('","', needed) if needed >= 0 else inner.split('","')
