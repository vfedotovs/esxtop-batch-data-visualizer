"""Per-run output directory for the report-only describe runs.

A report-only run summarises every column of a counter (min / avg / max) but
needs no per-column files: it used to write a ``col_<n>.data`` and a
``col_<n>.meta`` for each one, which is about 69,000 files on a 34,000-column
capture. Results now go into one *run directory* with this layout::

    <run_dir>/
        index.md                         Markdown summary: links and min/avg/max table
        index.txt                        what the run covers and the files in it
        <category>.txt                   the full table for one category
        <vm>/<vmdk>/<category>.txt       one instance, worst ``top`` per category
        <vm>/rollup/<category>.txt      the VM-level rollup instance
        devices/<device>/<category>.txt  one physical disk device

The per-category tables hold every instance, so nothing is lost. The
per-instance files are written for the ``top`` worst instances of each
category (highest average first), which keeps the file count in the order of
``categories x top`` however wide the capture is. The same layout is meant for
charts (``<category>.png`` beside the ``.txt``).

This module is the one place that knows the layout, so the CLI scripts and the
web app (which shells out to them) cannot drift apart.
"""

import os
import re
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

#: Instances written individually per category unless the caller says otherwise.
DEFAULT_TOP = 20

#: Directory under the run directory that holds physical disk devices.
DEVICES_DIR = "devices"

#: Directory name for a VM's own (VM-level) instance, beside its VMDK dirs.
ROLLUP_DIR = "rollup"

#: Written last; lists what the run produced.
INDEX_NAME = "index.txt"

KIND_VMDK = "vmdk"
KIND_DEVICE = "device"

_VMDK_INSTANCE = re.compile(r"^(?P<vm>.*):(?P<vmdk>scsi\d+:\d+)$")
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")

#: Same ordering as ``sort -k1,1nr`` in the describe scripts; no-data rows,
#: whose sort key is -1, fall to the bottom.
NO_DATA = "n/a"


class ReportRow(NamedTuple):
    """One column's statistics, as the describe scripts hand them over."""

    sort_key: float
    minimum: str
    average: str
    maximum: str
    column: str
    instance: str
    samples: str


def safe_component(name: str) -> str:
    """Make ``name`` usable as one path component.

    Anything outside ``A-Za-z0-9._-`` becomes ``_`` (so ``/`` and ``:`` cannot
    add path levels), and leading/trailing ``.`` and ``_`` are dropped so
    ``..`` and hidden names cannot escape or hide. The result is never empty.
    This is exactly the form ``werkzeug.utils.secure_filename`` leaves
    unchanged, so the web download route round-trips these names.
    """
    return _UNSAFE.sub("_", name).strip("._") or "unnamed"


def split_instance(instance: str) -> Tuple[str, Optional[str]]:
    """Split a Virtual Disk instance into ``(vm, vmdk)``.

    ``"vm1:scsi0:0"`` -> ``("vm1", "scsi0:0")``; the VM-level rollup ``"vm1"``
    -> ``("vm1", None)``.
    """
    match = _VMDK_INSTANCE.match(instance)
    if match:
        return match.group("vm"), match.group("vmdk")
    return instance, None


def instance_dir(instance: str, kind: str = KIND_VMDK) -> str:
    """Relative directory of one instance within a run directory."""
    if kind == KIND_DEVICE:
        return os.path.join(DEVICES_DIR, safe_component(instance))
    vm, vmdk = split_instance(instance)
    return os.path.join(
        safe_component(vm), safe_component(vmdk) if vmdk else ROLLUP_DIR
    )


def instance_path(instance: str, category: str, ext: str = "txt",
                  kind: str = KIND_VMDK) -> str:
    """Relative path of ``<instance>/<category>.<ext>`` within a run directory."""
    return os.path.join(
        instance_dir(instance, kind), "%s.%s" % (safe_component(category), ext)
    )


def category_path(category: str, ext: str = "txt") -> str:
    """Relative path of the all-instances table for ``category``."""
    return "%s.%s" % (safe_component(category), ext)


def parse_rows(lines: Iterable[str]) -> List[ReportRow]:
    """Parse the tab separated rows the describe scripts build.

    ``sort_key  min  avg  max  column  instance  samples``. Blank lines are
    skipped; a malformed line is an error rather than a silently dropped row.
    """
    rows = []
    for number, line in enumerate(lines, 1):
        line = line.rstrip("\n")
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            raise ValueError(
                "row %d: expected 7 tab separated fields, got %d"
                % (number, len(fields))
            )
        try:
            sort_key = float(fields[0])
        except ValueError:
            raise ValueError("row %d: sort key %r is not a number"
                             % (number, fields[0]))
        rows.append(ReportRow(sort_key, *fields[1:]))
    return rows


def _write_text(run_dir: str, relative: str, text: str,
                written: Dict[str, str]) -> str:
    """Write ``text`` at ``relative``, never overwriting another instance.

    Two raw names can sanitise to the same path; the second gets a numeric
    suffix rather than silently replacing the first.
    """
    base, ext = os.path.splitext(relative)
    candidate, n = relative, 1
    while candidate in written and written[candidate] != text:
        n += 1
        candidate = "%s-%d%s" % (base, n, ext)
    written[candidate] = text
    path = os.path.join(run_dir, candidate)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return candidate


def _table(category: str, rows: List[ReportRow], kind: str) -> str:
    label = "DEVICE" if kind == KIND_DEVICE else "INSTANCE"
    lines = [
        "Category: %s" % category,
        "%-40s  %9s  %9s  %9s  %8s  %7s"
        % (label, "MIN", "AVG", "MAX", "COLUMN", "SAMPLES"),
    ]
    for row in rows:
        lines.append(
            "%-40s  %9s  %9s  %9s  %8s  %7s"
            % (row.instance, row.minimum, row.average, row.maximum,
               row.column, row.samples)
        )
    return "\n".join(lines) + "\n"


def _instance_text(category: str, row: ReportRow) -> str:
    return (
        "Category: %s\nInstance: %s\nColumn: %s\nMin: %s\nAvg: %s\nMax: %s\n"
        "Samples: %s\n"
        % (category, row.instance, row.column, row.minimum, row.average,
           row.maximum, row.samples)
    )


def write_category_report(run_dir: str, category: str,
                          rows: Iterable[ReportRow], kind: str = KIND_VMDK,
                          top: Optional[int] = DEFAULT_TOP) -> List[str]:
    """Write one category's results into ``run_dir``; return relative paths.

    ``<category>.txt`` always carries every row, worst first. The ``top``
    highest-average instances also get their own ``<vm>/<vmdk>/<category>.txt``
    (or ``devices/<device>/...``). ``top`` of ``None`` or 0 writes them all,
    one file per column, which is what a caller who wants everything asks for.
    Instances with no numeric samples are only in the table.
    """
    ordered = sorted(rows, key=lambda row: row.sort_key, reverse=True)
    written: Dict[str, str] = {}
    paths = [_write_text(run_dir, category_path(category),
                         _table(category, ordered, kind), written)]

    limit = top if top else len(ordered)
    for row in [r for r in ordered if r.average != NO_DATA][:limit]:
        paths.append(_write_text(
            run_dir, instance_path(row.instance, category, "txt", kind),
            _instance_text(category, row), written))
    return paths


def list_run_files(run_dir: str) -> List[str]:
    """Relative paths of every file in ``run_dir``, sorted."""
    found = []
    for root, _dirs, files in os.walk(run_dir):
        for name in files:
            found.append(os.path.relpath(os.path.join(root, name), run_dir))
    return sorted(found)


def write_index(run_dir: str, source: Optional[str] = None) -> List[str]:
    """(Re)write ``index.txt`` listing the run's files, itself included.

    Returns that list, so its length is the number of files in the run.
    """
    files = sorted(set(list_run_files(run_dir)) | {INDEX_NAME})
    lines = ["esxtop-visualizer run directory"]
    if source:
        lines.append("Capture: %s" % os.path.basename(source))
    lines.append("Files: %d" % len(files))
    lines.append("")
    lines.extend(files)
    with open(os.path.join(run_dir, INDEX_NAME), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return files
