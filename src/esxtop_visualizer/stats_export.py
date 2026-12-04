"""Full per-column statistics, latency threshold flags and CSV/JSON export (#48).

The default ``stats`` tables show MIN/AVG/MAX (byte-compatible with the legacy
scripts). This module adds, on request, the richer view::

    count, min, avg, max, p50, p95, p99      per column
    WARN / CRIT flags                        latency counters above a threshold
    summary.csv / summary.json               the same rows for Excel and tooling

Percentiles use linear interpolation between closest ranks (the NumPy default,
``method="linear"``), so ``p50`` of ``[1, 2, 3, 4]`` is ``2.5``. Only numeric
samples count; blanks and NaNs are dropped before the percentile is taken.
"""

import csv
import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, TextIO

from .extractor import numeric_samples

#: Default thresholds in milliseconds (README: > 20 ms warning, > 50 ms critical).
DEFAULT_WARN_MS = 20.0
DEFAULT_CRIT_MS = 50.0

#: Statistic compared with the thresholds unless the caller picks another.
DEFAULT_THRESHOLD_STAT = "p95"
THRESHOLD_STATS = ("avg", "p50", "p95", "p99", "max")

FLAG_WARN = "WARN"
FLAG_CRIT = "CRIT"

#: Files written into the run directory by :meth:`SummaryCollector.write`.
CSV_NAME = "summary.csv"
JSON_NAME = "summary.json"
EXPORT_FORMATS = ("csv", "json")

CSV_FIELDS = ("scope", "category", "instance", "column", "count", "min", "avg",
              "max", "p50", "p95", "p99", "flag")

NO_DATA = "n/a"


class FullStats(NamedTuple):
    """Count and distribution of the numeric samples of one column."""

    count: int
    minimum: float
    average: float
    maximum: float
    p50: float
    p95: float
    p99: float


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """The ``q``-th percentile (0-100) of ``sorted_values``, interpolated linearly.

    Raises:
        ValueError: for an empty sequence or ``q`` outside 0..100.
    """
    if not sorted_values:
        raise ValueError("percentile of an empty series")
    if not 0 <= q <= 100:
        raise ValueError(f"percentile must be between 0 and 100, got {q}")
    rank = (len(sorted_values) - 1) * q / 100.0
    low = int(math.floor(rank))
    high = min(low + 1, len(sorted_values) - 1)
    fraction = rank - low
    return float(sorted_values[low] + (sorted_values[high] - sorted_values[low]) * fraction)


def full_stats(series: Iterable[Any]) -> Optional[FullStats]:
    """Count, min, avg, max, p50, p95 and p99 of the numeric samples, or ``None``.

    ``series`` is anything :func:`~esxtop_visualizer.extractor.numeric_samples`
    accepts (a ``TimeSeriesData`` or plain values). ``None`` means no numeric
    sample at all, reported as "no data" rather than as zero.
    """
    values = sorted(numeric_samples(series))
    if not values:
        return None
    return FullStats(len(values), values[0], sum(values) / len(values), values[-1],
                     percentile(values, 50), percentile(values, 95),
                     percentile(values, 99))


@dataclass(frozen=True)
class Thresholds:
    """Latency flag limits in milliseconds; a value *above* a limit is flagged."""

    warn_ms: float = DEFAULT_WARN_MS
    crit_ms: float = DEFAULT_CRIT_MS
    stat: str = DEFAULT_THRESHOLD_STAT

    def __post_init__(self) -> None:
        if self.stat not in THRESHOLD_STATS:
            raise ValueError(f"threshold statistic must be one of "
                             f"{', '.join(THRESHOLD_STATS)}, got {self.stat!r}")
        if self.warn_ms < 0 or self.crit_ms < self.warn_ms:
            raise ValueError("thresholds need 0 <= warn <= crit "
                             f"(got warn={self.warn_ms}, crit={self.crit_ms})")

    def flag(self, stats: Optional[FullStats]) -> str:
        """``"CRIT"``, ``"WARN"`` or ``""`` for a column's statistics."""
        if stats is None:
            return ""
        value = {"avg": stats.average, "p50": stats.p50, "p95": stats.p95,
                 "p99": stats.p99, "max": stats.maximum}[self.stat]
        if value > self.crit_ms:
            return FLAG_CRIT
        if value > self.warn_ms:
            return FLAG_WARN
        return ""


def is_latency_counter(counter: str) -> bool:
    """True for millisecond counters (``Average MilliSec/Read`` and similar)."""
    return "millisec" in counter.lower()


@dataclass
class StatsRow:
    """One column of one category, ready for the table and the export."""

    scope: str
    category: str
    instance: str
    column: int
    stats: Optional[FullStats]
    flag: str = ""

    def as_dict(self) -> Dict[str, Any]:
        s = self.stats
        return {
            "scope": self.scope, "category": self.category, "instance": self.instance,
            "column": self.column,
            "count": 0 if s is None else s.count,
            "min": None if s is None else _round(s.minimum),
            "avg": None if s is None else _round(s.average),
            "max": None if s is None else _round(s.maximum),
            "p50": None if s is None else _round(s.p50),
            "p95": None if s is None else _round(s.p95),
            "p99": None if s is None else _round(s.p99),
            "flag": self.flag,
        }


def _round(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 6)


def _num(value: Optional[float]) -> str:
    return NO_DATA if value is None else f"{value:.4f}"


def _pad(text: str, width: int, left: bool) -> str:
    return text.ljust(width) if left else text.rjust(width)


def _sorted_rows(rows: Iterable[StatsRow]) -> List[StatsRow]:
    """Highest average first, columns without data last (as the MIN/AVG/MAX tables)."""
    return sorted(rows, key=lambda r: (r.stats is None,
                                       0.0 if r.stats is None else -r.stats.average))


def format_table(title: str, rows: Iterable[StatsRow], thresholds: Optional[Thresholds],
                 bold=lambda text: text) -> List[str]:
    """Lines of the extended table: COUNT, MIN, AVG, P50, P95, P99, MAX and FLAG.

    ``bold`` styles the heading (the reports pass their ANSI helper).
    """
    rule = "-" * 112
    widths = ((6, True), (30, True), (7, False), (9, False), (9, False), (9, False),
              (9, False), (9, False), (9, False), (8, False), (5, True))

    def line(*cells: str) -> str:
        return "  ".join(_pad(c, n, left) for c, (n, left) in zip(cells, widths)).rstrip()

    ordered = [r for r in _sorted_rows(rows) if r.instance]
    out = ["", bold(title), rule,
           line("SCOPE", "INSTANCE", "COUNT", "MIN", "AVG", "P50", "P95", "P99", "MAX",
                "COLUMN", "FLAG"), rule]
    warn = crit = nodata = 0
    for row in ordered:
        s = row.stats
        mark = {FLAG_WARN: "WARN !", FLAG_CRIT: "CRIT !!"}.get(row.flag, "")
        out.append(line(row.scope, row.instance,
                        "0" if s is None else str(s.count),
                        _num(s and s.minimum), _num(s and s.average), _num(s and s.p50),
                        _num(s and s.p95), _num(s and s.p99), _num(s and s.maximum),
                        str(row.column), mark))
        warn += row.flag == FLAG_WARN
        crit += row.flag == FLAG_CRIT
        nodata += s is None
    out.append(rule)
    footer = f"  {len(ordered)} columns"
    if thresholds is not None:
        footer += (f"; flags on {thresholds.stat} > {thresholds.warn_ms:g} ms (WARN), "
                   f"> {thresholds.crit_ms:g} ms (CRIT): {warn} WARN, {crit} CRIT")
    if nodata:
        footer += f", {nodata} with no numeric samples"
    out.append(footer)
    return out


@dataclass
class SummaryCollector:
    """Collects the full statistics of every category a run reports.

    Pass one to ``vm_stats_report`` / ``pdisk_report`` (``extended=``). Each
    report adds its categories, prints the extended table in place of the
    MIN/AVG/MAX one and, when ``formats`` is not empty, rewrites ``summary.csv``
    and/or ``summary.json`` in the run directory with everything collected so far
    (so ``stats --scope both`` ends with one file holding VMDKs and devices).
    """

    thresholds: Optional[Thresholds] = None
    formats: Sequence[str] = ()
    rows: List[StatsRow] = field(default_factory=list)

    def __post_init__(self) -> None:
        bad = [f for f in self.formats if f not in EXPORT_FORMATS]
        if bad:
            raise ValueError(f"unknown export format {bad[0]!r}; "
                             f"choose from {', '.join(EXPORT_FORMATS)}")

    def add(self, category: str, scope_of, names: Dict[int, str],
            results: Dict[int, Any], unknown: str) -> List[StatsRow]:
        """Compute and keep the rows of one category.

        ``scope_of`` maps an instance name to its scope label (``vm``, ``vmdk`` or
        ``device``). Thresholds apply to millisecond counters only.
        """
        latency = self.thresholds is not None and is_latency_counter(category)
        added = []
        for column, series in results.items():
            stats = full_stats(series)
            name = names.get(column, unknown)
            flag = self.thresholds.flag(stats) if latency else ""
            added.append(StatsRow(scope_of(name), category, name, column, stats, flag))
        self.rows.extend(added)
        return added

    def write(self, run_dir: str) -> List[str]:
        """Write the requested export files; return their names."""
        written = []
        if not self.formats or not self.rows:
            return written
        os.makedirs(run_dir, exist_ok=True)
        if "csv" in self.formats:
            with open(os.path.join(run_dir, CSV_NAME), "w", encoding="utf-8",
                      newline="") as handle:
                write_csv(handle, self.rows)
            written.append(CSV_NAME)
        if "json" in self.formats:
            with open(os.path.join(run_dir, JSON_NAME), "w", encoding="utf-8") as handle:
                write_json(handle, self.rows, self.thresholds)
            written.append(JSON_NAME)
        return written


def write_csv(handle: TextIO, rows: Iterable[StatsRow]) -> None:
    """One header line, then a row per column; empty cells where there is no data."""
    writer = csv.writer(handle, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    for row in rows:
        data = row.as_dict()
        writer.writerow("" if data[key] is None else data[key] for key in CSV_FIELDS)


def write_json(handle: TextIO, rows: Iterable[StatsRow],
               thresholds: Optional[Thresholds] = None) -> None:
    """``{"thresholds": {...}|null, "rows": [...]}``; missing numbers are ``null``."""
    document = {
        "thresholds": None if thresholds is None else {
            "warn_ms": thresholds.warn_ms, "crit_ms": thresholds.crit_ms,
            "stat": thresholds.stat},
        "rows": [row.as_dict() for row in rows],
    }
    json.dump(document, handle, indent=2)
    handle.write("\n")
