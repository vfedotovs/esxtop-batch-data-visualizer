"""VMDK stat-category discovery helpers.

Most of what lives here supports the VM VMDK stat-category discovery tests
(``tests/test_parser.py``), the container report tests
(``tests/test_describe_extop_web.py``) and the ``--list-categories`` CLI tests
(``tests/test_list_categories.py``).

Discovery contract exercised by those tests
-------------------------------------------
``esxtop_visualizer.parser`` exposes a discovery function -- canonically
``discover_vmdk_categories(filename)`` -- that reads only the CSV header and
returns one entry per *distinct* VM VMDK stat category, i.e. per
``(vm, vmdk instance, counter)`` triple found in a ``Virtual Disk(...)``
column. Each entry carries:

    vm       - the VM name ("vm1")
    vmdk     - the VMDK instance; either the full header instance
               ("vm1:scsi0:0") or just the disk part ("scsi0:0"). For a
               VM-level rollup column -- ``Virtual Disk(vm1)`` -- the VMDK is
               empty/None (or simply repeats the VM name).
    scope    - "vmdk" for a per-VMDK instance, "vm" for a VM-level rollup,
               matching the SCOPE column of the report table
               (scripts/describe_extop_web.sh:34)
    counter  - the counter name ("Average MilliSec/Write", "Commands/sec", ...)
    columns  - the zero-based column indices the category was found at

Entries may be plain objects (dataclass/namedtuple) or mappings; the helpers
below read either, and tolerate the field-name variations listed in
``_FIELD_ALIASES``."""

import pytest


# Candidate names for the discovery function, most canonical first.
DISCOVERY_FUNCTION_NAMES = (
    "discover_vmdk_categories",
    "discover_vm_vmdk_categories",
    "discover_vmdk_stat_categories",
    "discover_vmdk_stats",
    "find_vmdk_categories",
)

_FIELD_ALIASES = {
    "vm": ("vm", "vm_name", "virtual_machine"),
    "vmdk": ("vmdk", "vmdk_instance", "instance", "disk", "vmdk_name"),
    "counter": ("counter", "counter_name", "stat_name", "stat"),
    "scope": ("scope", "level", "kind"),
    "columns": ("columns", "column_indices", "column_indexes", "indices", "column_ids"),
}


def get_discovery_function():
    """Return the parser's VMDK category discovery function.

    Fails the calling test (rather than erroring at import time) while the
    function does not exist yet.
    """
    from esxtop_visualizer import parser

    for name in DISCOVERY_FUNCTION_NAMES:
        func = getattr(parser, name, None)
        if callable(func):
            return func

    pytest.fail(
        "esxtop_visualizer.parser has no VM VMDK category discovery function; "
        "expected one of: %s" % ", ".join(DISCOVERY_FUNCTION_NAMES)
    )


def _field(entry, field):
    """Read ``field`` from a discovery entry (mapping or object)."""
    aliases = _FIELD_ALIASES[field]
    if hasattr(entry, "keys"):
        for alias in aliases:
            if alias in entry:
                return entry[alias]
    else:
        for alias in aliases:
            if hasattr(entry, alias):
                return getattr(entry, alias)
    pytest.fail(
        "discovery entry %r carries no %r field (tried %s)"
        % (entry, field, ", ".join(aliases))
    )


def entry_scope(entry):
    """Normalised scope label of a discovery entry: "vm" or "vmdk"."""
    return str(_field(entry, "scope")).strip().lower()


def entry_columns(entry):
    """Sorted list of zero-based column indices of a discovery entry."""
    value = _field(entry, "columns")
    if isinstance(value, int):
        value = [value]
    try:
        return sorted(int(v) for v in value)
    except (TypeError, ValueError):
        pytest.fail("discovery entry %r has non-integer column indices: %r" % (entry, value))


def entry_key(entry):
    """Return the ``(vm, disk, counter)`` identity of a discovery entry.

    ``disk`` is ``None`` for VM-level rollups. The VMDK field is accepted
    either as the full header instance ("vm1:scsi0:0") or as the bare disk
    ("scsi0:0").
    """
    vm = str(_field(entry, "vm")).strip()
    counter = str(_field(entry, "counter")).strip()

    raw = _field(entry, "vmdk")
    disk = None if raw is None else str(raw).strip()
    if not disk or disk == vm:
        disk = None
    elif disk.startswith(vm + ":"):
        disk = disk[len(vm) + 1:]

    return (vm, disk, counter)


def discovery_keys(entries):
    return [entry_key(e) for e in entries]
