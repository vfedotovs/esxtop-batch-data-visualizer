"""Run-level Markdown summary index for a per-run output directory.

A full report run (``describe``, ``stats``, ``all``) writes many per-category
tables and, later, charts. :func:`write_summary_index` builds ``index.md`` at
the root of that directory: it tabulates min/avg/max (and p50/p95/p99 when
those columns are present) across every category, and links every generated
chart and stats block.

The index is derived from the files already in the run directory, so it stays
in sync when a later command (or a sibling change) adds charts or extra
statistic columns without this module knowing about them.
"""

from __future__ import annotations

import os
import re
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import report as layout

#: Written at the root of the run directory.
SUMMARY_INDEX_NAME = "index.md"

CHART_EXTENSIONS = (".png", ".svg")
STATS_EXTENSION = ".txt"

# Header labels we recognise in a category table, including the percentile
# columns issue #48 (D8) will add. Matching is case-insensitive.
_FIELD_ALIASES = {
    "min": ("min",),
    "avg": ("avg", "average", "mean"),
    "max": ("max",),
    "p50": ("p50",),
    "p95": ("p95",),
    "p99": ("p99",),
    "column": ("column",),
    "samples": ("samples", "count", "n"),
}
_INSTANCE_LABELS = ("instance", "device", "vmdk")
_PERCENTILES = ("p50", "p95", "p99")
_SPLIT = re.compile(r"\s{2,}")


class InstanceStats(NamedTuple):
    """One row of a category table."""

    instance: str
    values: Dict[str, Optional[float]]
    samples: Optional[int]


class CategorySummary(NamedTuple):
    """Rolled-up statistics for one category, plus paths to its artefacts."""

    name: str
    kind: str
    table_path: str
    chart_path: Optional[str]
    rows: List[InstanceStats]
    instance_count: int
    numeric_count: int
    minimum: Optional[float]
    average: Optional[float]
    maximum: Optional[float]
    percentiles: Dict[str, Optional[float]]


def write_summary_index(run_dir: str, source: Optional[str] = None) -> str:
    """Write ``index.md`` into ``run_dir`` and return that relative path.

    ``source`` is the capture path, used only for a heading line. Existing
    ``index.md`` is replaced. The directory is created if it is missing.
    """
    os.makedirs(run_dir, exist_ok=True)
    files = layout.list_run_files(run_dir)
    categories = _collect_categories(run_dir, files)
    charts = [f for f in files if f.lower().endswith(CHART_EXTENSIONS)]
    stats = [
        f for f in files
        if f.lower().endswith(STATS_EXTENSION) and f != layout.INDEX_NAME
    ]
    from .html_report import REPORT_NAME

    text = render_summary_index(
        categories, charts=charts, stats=stats, source=source,
        report=REPORT_NAME if REPORT_NAME in files else None,
    )
    relative = SUMMARY_INDEX_NAME
    with open(os.path.join(run_dir, relative), "w", encoding="utf-8") as handle:
        handle.write(text)
    return relative


def render_summary_index(
    categories: Sequence[CategorySummary],
    charts: Optional[Sequence[str]] = None,
    stats: Optional[Sequence[str]] = None,
    source: Optional[str] = None,
    report: Optional[str] = None,
) -> str:
    """Build the Markdown body of the summary index.

    ``report`` is the run's interactive HTML report (#75), when it has one.
    """
    charts = list(charts or [])
    stats = list(stats or [])
    lines = ["# esxtop-visualizer run summary", ""]
    if source:
        lines.append("Capture: `%s`" % os.path.basename(source))
        lines.append("")
    if report:
        lines.append("Interactive report: %s (open in a browser; no server needed)"
                     % _md_link(report, report))
        lines.append("")
    lines.append(
        "Min, average and maximum are rolled up across every instance in "
        "each category (sample-weighted average; instances with no numeric "
        "samples are omitted). Percentile columns appear when a category "
        "table already carries them."
    )
    lines.append("")
    lines.extend(_category_table(categories))
    lines.append("")
    lines.extend(_artefact_section("Charts", charts, categories, "chart"))
    lines.append("")
    lines.extend(_artefact_section("Stats", stats, categories, "stats"))
    lines.append("")
    return "\n".join(lines)


def parse_category_table(text: str) -> Optional[Tuple[str, str, List[InstanceStats]]]:
    """Parse one ``<category>.txt`` written by :func:`report.write_category_report`.

    Returns ``(category, kind, rows)`` or ``None`` when ``text`` is not that
    layout. ``kind`` is ``device`` when the header says ``DEVICE``, otherwise
    ``vmdk``. Extra numeric columns (p50/p95/p99, ...) are kept by header name.
    """
    raw = text.splitlines()
    if not raw or not raw[0].startswith("Category:"):
        return None
    name = raw[0].split(":", 1)[1].strip()
    header_index = None
    fields: List[str] = []
    kind = layout.KIND_VMDK
    for index, line in enumerate(raw[1:], 1):
        parts = _SPLIT.split(line.strip())
        if len(parts) < 4:
            continue
        lowered = [p.lower() for p in parts]
        if "min" in lowered and "avg" in lowered and "max" in lowered:
            header_index = index
            fields = lowered
            if "device" in lowered:
                kind = layout.KIND_DEVICE
            break
    if header_index is None:
        return None
    index_of = _column_map(fields)
    rows = []
    for line in raw[header_index + 1:]:
        if not line.strip():
            continue
        parts = _SPLIT.split(line.strip())
        if len(parts) < 2:
            continue
        # Instance/device is everything before the first recognised numeric
        # column; the header tells us how many trailing fields there are.
        numeric_fields = [f for f in fields if f not in _INSTANCE_LABELS]
        if len(parts) < len(numeric_fields):
            continue
        instance = parts[0] if "instance" not in index_of else parts[index_of["instance"]]
        if len(parts) != len(fields):
            # Long instance names can still split into the expected width
            # when the first column is the only one that may contain spaces.
            if len(parts) > len(fields):
                extra = len(parts) - len(fields)
                instance = "  ".join(parts[: extra + 1])
                parts = [instance] + parts[extra + 1:]
            else:
                continue
        if "instance" in index_of:
            instance = parts[index_of["instance"]]
        values: Dict[str, Optional[float]] = {}
        for key in ("min", "avg", "max") + _PERCENTILES:
            if key in index_of and index_of[key] < len(parts):
                values[key] = _number(parts[index_of[key]])
        samples = None
        if "samples" in index_of and index_of["samples"] < len(parts):
            samples = _int(parts[index_of["samples"]])
        rows.append(InstanceStats(instance, values, samples))
    return name, kind, rows


def _collect_categories(run_dir: str, files: Sequence[str]) -> List[CategorySummary]:
    found: List[CategorySummary] = []
    # Category tables: the run root (VMDK categories, the pdisk report) and
    # devices/ (the full run's physical-disk tables, #53).
    root_tables = [
        f for f in files
        if _is_category_table_path(f)
        and f.lower().endswith(STATS_EXTENSION)
        and f not in {layout.INDEX_NAME, SUMMARY_INDEX_NAME}
    ]
    charts = [f for f in files if f.lower().endswith(CHART_EXTENSIONS)]
    for relative in sorted(root_tables):
        path = os.path.join(run_dir, relative)
        try:
            with open(path, encoding="utf-8") as handle:
                parsed = parse_category_table(handle.read())
        except OSError:
            continue
        if parsed is None:
            continue
        name, kind, rows = parsed
        if relative.replace("\\", "/").startswith(layout.DEVICES_DIR + "/") and any(
                f.name == name and f.kind == kind for f in found):
            continue  # the pdisk report's root table already covers it
        found.append(_summarise_category(name, kind, relative, rows, charts))
    return found


def _is_category_table_path(relative: str) -> bool:
    parts = relative.replace("\\", "/").split("/")
    return len(parts) == 1 or (len(parts) == 2 and parts[0] == layout.DEVICES_DIR)


def _summarise_category(
    name: str,
    kind: str,
    table_path: str,
    rows: List[InstanceStats],
    charts: Sequence[str],
) -> CategorySummary:
    numeric = [r for r in rows if r.values.get("avg") is not None]
    mins = [r.values["min"] for r in numeric if r.values.get("min") is not None]
    maxes = [r.values["max"] for r in numeric if r.values.get("max") is not None]
    weighted_num = 0.0
    weighted_den = 0.0
    for row in numeric:
        avg = row.values.get("avg")
        if avg is None:
            continue
        weight = float(row.samples) if row.samples else 1.0
        weighted_num += avg * weight
        weighted_den += weight
    average = (weighted_num / weighted_den) if weighted_den else None
    # Percentiles are not a true category-level quantile (we only have per-
    # instance figures). Use the highest-average instance, which is the one
    # the report already ranks first.
    percentiles: Dict[str, Optional[float]] = {}
    if numeric:
        worst = max(numeric, key=lambda r: r.values.get("avg") or float("-inf"))
        for key in _PERCENTILES:
            if any(key in r.values for r in rows):
                percentiles[key] = worst.values.get(key)
    return CategorySummary(
        name=name,
        kind=kind,
        table_path=table_path,
        chart_path=_chart_for(name, table_path, charts, kind),
        rows=rows,
        instance_count=len(rows),
        numeric_count=len(numeric),
        minimum=min(mins) if mins else None,
        average=average,
        maximum=max(maxes) if maxes else None,
        percentiles=percentiles,
    )


def _chart_for(name: str, table_path: str, charts: Sequence[str],
               kind: str = layout.KIND_VMDK) -> Optional[str]:
    stem = os.path.splitext(table_path)[0]
    wanted = {stem + ext for ext in CHART_EXTENSIONS}
    # Prefer a chart sitting next to the category table.
    for chart in charts:
        if chart in wanted or os.path.splitext(chart)[0] == stem:
            return chart
    safe = layout.safe_component(name)
    if kind == layout.KIND_DEVICE:
        # The full run draws device charts under devices/ (#53).
        device_chart = [c for c in charts if os.path.splitext(c.replace("\\", "/"))[0]
                        == f"{layout.DEVICES_DIR}/{safe}"]
        if device_chart:
            return device_chart[0]
    for chart in charts:
        base = os.path.splitext(os.path.basename(chart))[0]
        # Never pair a VMDK table with a devices/ chart of the same counter.
        if base == safe and _in_devices(chart) == (kind == layout.KIND_DEVICE):
            return chart
    return None


def _in_devices(chart: str) -> bool:
    return chart.replace("\\", "/").startswith(layout.DEVICES_DIR + "/")


def _category_table(categories: Sequence[CategorySummary]) -> List[str]:
    lines = ["## Category statistics", ""]
    if not categories:
        lines.append("No category tables were found in this run directory.")
        return lines
    show_percentiles = any(c.percentiles for c in categories)
    headers = ["Category", "Scope", "Instances", "Min", "Avg", "Max"]
    if show_percentiles:
        headers.extend(["P50", "P95", "P99"])
    headers.extend(["Stats", "Chart"])
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for category in categories:
        scope = "device" if category.kind == layout.KIND_DEVICE else "VMDK"
        instances = str(category.instance_count)
        if category.numeric_count != category.instance_count:
            instances = "%d (%d with data)" % (
                category.instance_count, category.numeric_count,
            )
        cells = [
            _md_escape(category.name),
            scope,
            instances,
            _fmt(category.minimum),
            _fmt(category.average),
            _fmt(category.maximum),
        ]
        if show_percentiles:
            for key in _PERCENTILES:
                cells.append(_fmt(category.percentiles.get(key)))
        cells.append(_md_link("table", category.table_path))
        if category.chart_path:
            cells.append(_md_link("chart", category.chart_path))
        else:
            cells.append("—")
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _artefact_section(
    title: str,
    paths: Sequence[str],
    categories: Sequence[CategorySummary],
    kind: str,
) -> List[str]:
    lines = ["## %s" % title, ""]
    if not paths:
        if kind == "chart":
            lines.append("No charts were written in this run.")
        else:
            lines.append("No stats blocks were written in this run.")
        return lines
    # Category-level files first, then per-instance, then anything else.
    category_files = {c.table_path for c in categories}
    if kind == "chart":
        category_files = {c.chart_path for c in categories if c.chart_path}
    leading = [p for p in paths if p in category_files]
    rest = [p for p in paths if p not in category_files]
    for path in list(leading) + list(rest):
        lines.append("- %s" % _md_link(path, path))
    return lines


def _column_map(fields: Sequence[str]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    for index, label in enumerate(fields):
        if label in _INSTANCE_LABELS:
            mapping["instance"] = index
            continue
        for key, aliases in _FIELD_ALIASES.items():
            if label in aliases and key not in mapping:
                mapping[key] = index
                break
    return mapping


def _number(text: str) -> Optional[float]:
    text = text.strip()
    if not text or text.lower() in {layout.NO_DATA, "na", "none", "-"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _int(text: str) -> Optional[int]:
    text = text.strip()
    if not text or text.lower() in {layout.NO_DATA, "na", "none", "-"}:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return None


def _fmt(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    return "%.4f" % value


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|")


def _md_link(label: str, path: str) -> str:
    target = path.replace("\\", "/")
    return "[%s](%s)" % (_md_escape(label), target.replace(" ", "%20"))
