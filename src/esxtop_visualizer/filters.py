"""``--only`` / ``--exclude`` filters for a full run (issue #56, PM-3.10).

A full run over every VM, VMDK, device and category of a wide capture is
expensive and noisy. These filters restrict it to a subset. Each flag is
``KIND=PATTERN`` (a colon ``KIND:PATTERN`` is also accepted), where ``KIND``
is ``vm``, ``vmdk``, ``device`` or ``category`` and ``PATTERN`` is an exact
name or a glob (``*``, ``?``, ``[seq]``). Matching is case-insensitive.
Flags may be repeated; several patterns of one kind are combined with OR,
and different kinds with AND. Comma-separated patterns in one flag are
treated as several flags of the same kind.

``--only`` is a whitelist. ``--only vm=web01`` emits that VM (all of its
categories and VMDKs) and not physical-disk output; ``--only device=naa.*``
emits only matching devices; ``--only category='*Write'`` keeps that
category on both sides. ``--exclude`` subtracts from whatever ``--only``
selected, or from the whole capture when ``--only`` is omitted.

A filter that matches nothing raises :class:`FilterError` (exit status 2)
with the closest names, or the names that do exist when none are close --
the same behaviour ``esxtop-viz category`` uses for an unknown category.
The selection is resolved from the header before any report is written.

The full-run command (today ``esxtop-viz all``; later the PM-3.1 command
that also charts every category) honours these filters. Sibling work can
reuse :func:`parse_filters`, :func:`resolve_selection` and
:class:`Selection` without re-implementing the matching rules.
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import describe as lib
from .parser import discover_vmdk_categories, parse_csv_header
from .report import split_instance


KINDS = ("vm", "vmdk", "device", "category")
UNKNOWN_EXIT_CODE = 2

_PDISK_CATEGORY = re.compile(
    r"^Physical Disk (?:SCSI|NVMe) Device\((?P<name>[^)]+)\)$", re.I
)


class FilterError(lib.DescribeError):
    """A ``--only`` / ``--exclude`` filter matched nothing, or was malformed."""

    def __init__(self, message: str):
        super().__init__(message, exit_code=UNKNOWN_EXIT_CODE)


@dataclass(frozen=True)
class FilterClause:
    """One ``KIND=PATTERN`` token from the command line."""

    kind: str
    pattern: str
    action: str  # "only" or "exclude"

    def source(self) -> str:
        return f"--{self.action} {self.kind}={self.pattern}"


@dataclass
class RunFilters:
    """The parsed ``--only`` / ``--exclude`` flags of one run."""

    clauses: List[FilterClause] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.clauses)

    def of(self, kind: str, action: str) -> List[FilterClause]:
        return [c for c in self.clauses if c.kind == kind and c.action == action]

    def patterns(self, kind: str, action: str) -> List[str]:
        return [c.pattern for c in self.of(kind, action)]

    def has(self, kind: str, action: str = "only") -> bool:
        return bool(self.of(kind, action))


@dataclass
class Inventory:
    """Header-derived names a filter can match, for one capture."""

    vms: List[str]
    vmdks: List[str]
    instances: List[str]
    devices: List[str]
    categories: List[str]
    vm_categories: List[str]
    device_categories: List[str]

    def names(self, kind: str) -> List[str]:
        if kind == "vm":
            return self.vms
        if kind == "vmdk":
            # Disk part and full instance, so both ``scsi0:0`` and
            # ``VM0:scsi0:0`` are valid patterns.
            seen = list(self.vmdks)
            for instance in self.instances:
                if instance not in seen:
                    seen.append(instance)
            return seen
        if kind == "device":
            return self.devices
        return self.categories


@dataclass
class Selection:
    """What a resolved filter set will emit for one capture."""

    vms: Tuple[str, ...]
    instances: Tuple[str, ...]
    devices: Tuple[str, ...]
    categories: Tuple[str, ...]
    include_vms: bool
    include_devices: bool
    filters: RunFilters

    def allows_category(self, counter: str) -> bool:
        return counter in self.categories

    def allows_vm(self, vm: str) -> bool:
        return self.include_vms and vm in self.vms

    def allows_instance(self, instance: str) -> bool:
        return self.include_vms and instance in self.instances

    def allows_device(self, device: str) -> bool:
        return self.include_devices and device in self.devices

    def allows_listing(self, entry: str) -> bool:
        """A ``VirtualDisk(vm)`` / ``VirtualDisk(vm:scsi0:0)`` list entry."""
        start, end = entry.find("("), entry.rfind(")")
        instance = entry[start + 1:end] if start >= 0 and end > start else entry
        vm, vmdk = split_instance(instance)
        if vmdk:
            return self.allows_instance(instance)
        return self.allows_vm(vm) and self.allows_instance(instance)

    def filter_vm_counters(
        self, counters: Sequence[Tuple[str, List[Tuple[int, str]]]]
    ) -> List[Tuple[str, List[Tuple[int, str]]]]:
        """Keep selected categories and ``(column, instance)`` pairs."""
        out = []
        for counter, pairs in counters:
            if not self.allows_category(counter):
                continue
            kept = [(column, instance) for column, instance in pairs
                    if self.allows_instance(instance)]
            if kept:
                out.append((counter, kept))
        return out

    def filter_job(self, job):
        """A full-run :class:`~esxtop_visualizer.fullrun.Job` cut to the selection.

        Returns ``None`` when nothing of the job is selected. VMDK jobs keep
        the selected instances, device jobs (#53) the selected devices.
        """
        from dataclasses import replace

        from .report import KIND_DEVICE

        if not self.allows_category(job.category):
            return None
        allows = self.allows_device if job.kind == KIND_DEVICE else self.allows_instance
        kept = [(column, name) for column, name in job.pairs if allows(name)]
        return replace(job, pairs=kept) if kept else None


def selected_sources(selection: Optional[Selection], sources=None):
    """:data:`fullrun.SOURCES` (or ``sources``) limited to ``selection``.

    ``None`` (no filters) gives ``None``, which means the full run's defaults.
    """
    if selection is None:
        return sources
    from . import fullrun

    def wrap(source):
        def selected(path: str):
            return [kept for kept in (selection.filter_job(job) for job in source(path))
                    if kept is not None]
        return selected

    return [wrap(source) for source in (fullrun.SOURCES if sources is None else sources)]


def name_matches(name: str, pattern: str) -> bool:
    """True when ``name`` equals or glob-matches ``pattern``, ignoring case."""
    return fnmatch.fnmatchcase(name.lower(), pattern.lower())


def closest_names(pattern: str, names: Sequence[str], limit: int = 5) -> List[str]:
    """Names nearest to ``pattern``: substring hits first, then fuzzy matches."""
    # A glob like ``*Writ`` is a poor fuzzy input; strip glob punctuation.
    needle = pattern.lower().strip("*?[]")
    hits = [n for n in names if needle and needle in n.lower()]
    by_lower = {}
    for name in names:
        by_lower.setdefault(name.lower(), name)
    for match in difflib.get_close_matches(needle or pattern.lower(),
                                           list(by_lower), n=limit, cutoff=0.4):
        original = by_lower[match]
        if original not in hits:
            hits.append(original)
    return hits[:limit]


def add_filter_arguments(parser: argparse.ArgumentParser) -> None:
    """Add ``--only`` / ``--exclude`` to a subparser (the full-run command)."""
    parser.add_argument(
        "--only", action="append", default=None, metavar="KIND=PATTERN",
        help="include only matching vms, vmdks, devices or categories "
             "(KIND is vm, vmdk, device or category; PATTERN is a name or "
             "glob). Repeatable; different KINDs combine with AND",
    )
    parser.add_argument(
        "--exclude", action="append", default=None, metavar="KIND=PATTERN",
        help="omit matching vms, vmdks, devices or categories "
             "(same KIND=PATTERN form as --only). Repeatable",
    )


def parse_clause(text: str, action: str) -> List[FilterClause]:
    """Parse one ``KIND=PATTERN`` flag value into one or more clauses.

    A comma-separated PATTERN list becomes one clause per pattern.
    """
    raw = (text or "").strip()
    if not raw:
        raise FilterError(
            "a filter is empty; expected KIND=PATTERN "
            "(KIND is vm, vmdk, device or category)"
        )
    kind = pattern = ""
    if "=" in raw:
        kind, pattern = raw.split("=", 1)
    elif ":" in raw:
        kind, pattern = raw.split(":", 1)
    else:
        raise FilterError(
            f"filter {raw!r} is missing KIND=; expected KIND=PATTERN "
            "(KIND is vm, vmdk, device or category)"
        )
    kind = kind.strip().lower()
    if kind not in KINDS:
        raise FilterError(
            f"unknown filter kind {kind!r}; expected vm, vmdk, device or category"
        )
    parts = [p.strip() for p in pattern.split(",") if p.strip()]
    if not parts:
        raise FilterError(f"filter '{kind}=' has an empty pattern")
    return [FilterClause(kind, part, action) for part in parts]


def parse_filters(only: Optional[Sequence[str]] = None,
                  exclude: Optional[Sequence[str]] = None) -> RunFilters:
    """Build a :class:`RunFilters` from the raw ``--only`` / ``--exclude`` lists."""
    clauses: List[FilterClause] = []
    for text in only or ():
        clauses.extend(parse_clause(text, "only"))
    for text in exclude or ():
        clauses.extend(parse_clause(text, "exclude"))
    return RunFilters(clauses)


def filters_from_args(args) -> Optional[RunFilters]:
    """Return parsed filters from a parsed CLI namespace, or None if unused."""
    only = getattr(args, "only", None)
    exclude = getattr(args, "exclude", None)
    if not only and not exclude:
        return None
    return parse_filters(only, exclude)


def capture_inventory(path: str) -> Inventory:
    """Collect filterable names from the capture header (no data rows)."""
    lib.check_input_file(path)
    categories = discover_vmdk_categories(path)
    vms = _unique(c.vm for c in categories if c.vm)
    vmdks = _unique(c.vmdk for c in categories if c.vmdk)
    instances = _unique(c.instance for c in categories if c.instance)
    vm_categories = _unique(c.counter for c in categories if c.counter)
    devices = list(lib.physical_devices(path))
    device_set = set(devices)
    device_categories = []
    for column in parse_csv_header(path):
        match = _PDISK_CATEGORY.match(column.category)
        if not match or not column.counter:
            continue
        if match.group("name") in device_set and column.counter not in device_categories:
            device_categories.append(column.counter)
    all_categories = _unique(list(vm_categories) + device_categories)
    return Inventory(
        vms=vms,
        vmdks=vmdks,
        instances=instances,
        devices=devices,
        categories=all_categories,
        vm_categories=list(vm_categories),
        device_categories=device_categories,
    )


def resolve_selection(path: str, filters: RunFilters) -> Selection:
    """Resolve ``filters`` against ``path``, or raise :class:`FilterError`.

    Nothing is written. Each clause must match at least one name of its
    kind; an empty result after combining the clauses is also an error.
    """
    inventory = capture_inventory(path)
    for clause in filters.clauses:
        _require_clause_match(clause, inventory)

    selected_vms = _apply_names(inventory.vms, filters, "vm")
    selected_devices = _apply_names(inventory.devices, filters, "device")
    selected_categories = _apply_names(inventory.categories, filters, "category")
    selected_instances = _apply_instances(inventory, filters, selected_vms)

    include_vms, include_devices = _sides(filters)

    vm_categories = [c for c in selected_categories if c in inventory.vm_categories]
    device_categories = [c for c in selected_categories
                         if c in inventory.device_categories]
    if include_vms and (not selected_instances or not vm_categories):
        include_vms = False
    if include_devices and (not selected_devices or not device_categories):
        include_devices = False
    if not include_vms and not include_devices:
        raise FilterError(
            "filters matched nothing: %s selected no categories, VMs, "
            "VMDKs or devices to report" % _clause_list(filters.clauses)
        )
    return Selection(
        vms=tuple(vm for vm in selected_vms
                  if any(split_instance(i)[0] == vm for i in selected_instances))
        if include_vms else (),
        instances=tuple(selected_instances) if include_vms else (),
        devices=tuple(selected_devices) if include_devices else (),
        categories=tuple(selected_categories),
        include_vms=include_vms,
        include_devices=include_devices,
        filters=filters,
    )


def _sides(filters: RunFilters) -> Tuple[bool, bool]:
    """Whether the VM-side and device-side reports should run."""
    vm_only = filters.has("vm") or filters.has("vmdk")
    device_only = filters.has("device")
    if vm_only and device_only:
        return True, True
    if vm_only:
        return True, False
    if device_only:
        return False, True
    return True, True


def _apply_names(names: Sequence[str], filters: RunFilters, kind: str) -> List[str]:
    selected = list(names)
    only = filters.patterns(kind, "only")
    if only:
        selected = [n for n in selected if any(name_matches(n, p) for p in only)]
    exclude = filters.patterns(kind, "exclude")
    if exclude:
        selected = [n for n in selected
                    if not any(name_matches(n, p) for p in exclude)]
    return selected


def _vmdk_matches(instance: str, pattern: str) -> bool:
    vm, vmdk = split_instance(instance)
    return name_matches(instance, pattern) or (bool(vmdk) and name_matches(vmdk, pattern))


def _apply_instances(inventory: Inventory, filters: RunFilters,
                     selected_vms: Sequence[str]) -> List[str]:
    selected = [i for i in inventory.instances
                if split_instance(i)[0] in set(selected_vms)]
    only = filters.patterns("vmdk", "only")
    if only:
        selected = [i for i in selected if any(_vmdk_matches(i, p) for p in only)]
    exclude = filters.patterns("vmdk", "exclude")
    if exclude:
        selected = [i for i in selected
                    if not any(_vmdk_matches(i, p) for p in exclude)]
    return selected


def _require_clause_match(clause: FilterClause, inventory: Inventory) -> None:
    names = inventory.names(clause.kind)
    if clause.kind == "vmdk":
        hits = [n for n in names if name_matches(n, clause.pattern)
                or (n in inventory.instances and _vmdk_matches(n, clause.pattern))]
    else:
        hits = [n for n in names if name_matches(n, clause.pattern)]
    if hits:
        return
    label = {"vm": "vm", "vmdk": "vmdk", "device": "device",
             "category": "category"}[clause.kind]
    plural = {"vm": "vms", "vmdk": "vmdks", "device": "devices",
              "category": "categories"}[clause.kind]
    close = closest_names(clause.pattern, names)
    if close:
        hint = f"closest {plural}: " + ", ".join(f"'{n}'" for n in close)
    elif names:
        hint = f"available {plural}: " + ", ".join(f"'{n}'" for n in names)
    else:
        hint = f"the capture has no {plural}"
    raise FilterError(f"no {label} matched '{clause.source()}'; {hint}")


def _clause_list(clauses: Sequence[FilterClause]) -> str:
    return ", ".join(f"'{c.source()}'" for c in clauses)


def _unique(values: Iterable[str]) -> List[str]:
    seen: Dict[str, None] = {}
    for value in values:
        if value not in seen:
            seen[value] = None
    return list(seen)
