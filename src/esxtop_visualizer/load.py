"""
One CSV load per run: share the extracted series between reports and charts.

Reading a capture is the expensive step (every row is tokenised, however few
columns are wanted), so reading it once per category -- eight times for the
VM VMDK report, twice more for the physical disks -- costs eight to ten
times what one read does. :class:`CaptureLoad` is the single place that asks
:func:`esxtop_visualizer.extractor.extract_multiple_columns` for series. A
caller first says which columns the run will need (:meth:`CaptureLoad.plan`),
then asks for them group by group (:meth:`CaptureLoad.get`); the first ``get``
loads every planned column in the same pass and keeps the series until they
are handed back with :meth:`CaptureLoad.release`.

Memory bound. A kept series costs roughly 100 bytes per sample, so one pass
over every planned column of a large capture could use more memory than a
pass per category does. Each pass therefore loads at most
:data:`DEFAULT_MAX_CELLS` cells (columns x estimated rows; override with
``max_cells=`` or ``$ESXTOP_LOAD_MAX_CELLS``), but always at least the
columns asked for. When groups are asked for in the order they were planned
(every report does), the number of data passes is::

    passes = ceil(planned columns / columns per pass)
           = ceil(planned columns x rows / budget)       (1 when it all fits)

and never more than one per ``get`` call, which is what the unshared code did.
The budget is the knob that trades memory for time; a streaming, column-pruned
reader (issue #62) lowers the cost per cell and so raises how much one pass
can hold.

``passes`` counts the data passes (the counter the tests and the
``ESXTOP_DEBUG_LOAD=1`` line of ``esxtop-viz`` report). The light capture
overview pass (:func:`esxtop_visualizer.summary.capture_overview`, which
splits only as far as the timestamp column) is a separate, cheaper read and is
not counted.
"""

import os
from typing import Dict, Iterable, List, Optional, Sequence

from . import extractor
from .extractor import TimeSeriesData

#: Cells (columns x rows) one pass may hold in memory, about 1 GB of series.
DEFAULT_MAX_CELLS = 10_000_000
MAX_CELLS_ENV = "ESXTOP_LOAD_MAX_CELLS"
DEBUG_ENV = "ESXTOP_DEBUG_LOAD"

#: Rows assumed when the file is too short to estimate from.
_FALLBACK_ROWS = 1000


def resolve_max_cells(max_cells: Optional[int] = None) -> int:
    """``max_cells`` if given, else ``$ESXTOP_LOAD_MAX_CELLS``, else the default.

    Raises:
        ValueError: if the value is not a positive whole number.
    """
    if max_cells is None:
        text = os.environ.get(MAX_CELLS_ENV, "").strip()
        if not text:
            return DEFAULT_MAX_CELLS
        try:
            max_cells = int(text)
        except ValueError:
            raise ValueError(f"{MAX_CELLS_ENV} must be a whole number, got {text!r}")
    if max_cells < 1:
        raise ValueError(f"the load budget (cells per pass) must be 1 or more, got {max_cells}")
    return max_cells


def estimate_rows(path: str) -> int:
    """Data rows in ``path``, estimated as size / length of the first data row.

    Reads two lines, never the body. Falls back to a constant when the file has
    no data row, or cannot be read (the real read then reports the problem).
    """
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            header = handle.readline()
            first = handle.readline()
    except OSError:
        return _FALLBACK_ROWS
    if not first.strip():
        return _FALLBACK_ROWS
    return max(1, (size - len(header)) // len(first))


class CaptureLoad:
    """Loads columns of one capture in as few passes as the budget allows.

    Args:
        path: The capture CSV.
        max_cells: Cells per pass (see :func:`resolve_max_cells`).

    Attributes:
        passes: Data passes over the file so far (calls to the extractor).
        columns_loaded: Columns those passes extracted, in total.
    """

    def __init__(self, path: str, max_cells: Optional[int] = None):
        self.path = path
        self.max_cells = resolve_max_cells(max_cells)
        self.passes = 0
        self.columns_loaded = 0
        self._rows: Optional[int] = None
        self._cache: Dict[int, TimeSeriesData] = {}
        self._planned: List[int] = []

    @property
    def rows(self) -> int:
        """Estimated data rows, worked out on first use."""
        if self._rows is None:
            self._rows = estimate_rows(self.path)
        return self._rows

    def plan(self, columns: Iterable[int]) -> None:
        """Declare columns a later :meth:`get` will ask for, so they load together.

        Order is kept (it decides what a budget-limited pass takes first);
        columns already planned or loaded are ignored. Planning loads nothing.
        """
        known = set(self._planned)
        for column in columns:
            if column not in known and column not in self._cache:
                self._planned.append(column)
                known.add(column)

    def get(self, columns: Sequence[int]) -> Dict[int, TimeSeriesData]:
        """Series for ``columns``; one pass loads them and any planned extras.

        Raises what :func:`extractor.extract_multiple_columns` raises
        (``NoSamplesError``, ``ColumnIndexError``, ``FileNotFoundError``,
        ``ValueError``), before anything is cached.
        """
        wanted = list(dict.fromkeys(columns))
        missing = [c for c in wanted if c not in self._cache]
        if missing:
            self._load(missing)
        return {c: self._cache[c] for c in wanted}

    def release(self, columns: Iterable[int]) -> None:
        """Forget ``columns``: drop their series and any plan to load them."""
        gone = set(columns)
        for column in gone:
            self._cache.pop(column, None)
        self._planned = [c for c in self._planned if c not in gone]

    def _load(self, missing: List[int]) -> None:
        batch = list(missing)
        have = set(batch)
        room = max(0, self.max_cells // self.rows - len(batch))
        for column in self._planned:
            if room <= 0:
                break
            if column not in have and column not in self._cache:
                batch.append(column)
                have.add(column)
                room -= 1
        series = extractor.extract_multiple_columns(self.path, batch)
        self.passes += 1
        self.columns_loaded += len(batch)
        self._cache.update(series)
        self._planned = [c for c in self._planned if c not in have]

    def summary(self) -> str:
        """One line for ``ESXTOP_DEBUG_LOAD=1``."""
        plural = "" if self.passes == 1 else "es"
        return (f"[load] {self.passes} data pass{plural} over "
                f"{os.path.basename(self.path)}: {self.columns_loaded} columns loaded "
                f"(budget {self.max_cells} cells, ~{self.rows} rows)")


def debug_enabled() -> bool:
    """True when ``$ESXTOP_DEBUG_LOAD`` is set to a non-empty, non-zero value."""
    return os.environ.get(DEBUG_ENV, "") not in ("", "0")
