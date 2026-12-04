"""Builders for small esxtop-style PDH-CSV captures, and their fixtures."""

from pathlib import Path

import pytest

from tests.support.common import HOST

def make_header(column_tails, host=HOST):
    """Build a PDH-CSV header row from ``\\category\\counter`` tails."""
    fields = ['"(PDH-CSV 4.0) (UTC)(0)"']
    for tail in column_tails:
        fields.append('"\\\\{host}\\{tail}"'.format(host=host, tail=tail))
    return ",".join(fields)


def write_csv(path, column_tails, rows=3, host=HOST):
    """Write a small esxtop-style PDH-CSV capture and return its path.

    Values are deterministic: the value in data row ``r`` of the column at
    header position ``i`` (1-based, since column 0 is the timestamp) is
    ``i + r``.
    """
    lines = [make_header(column_tails, host=host)]
    for r in range(rows):
        timestamp = '"10/03/2025 12:%02d:00"' % r
        values = ['"%.2f"' % (i + r) for i in range(1, len(column_tails) + 1)]
        lines.append(",".join([timestamp] + values))
    path = Path(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# A capture with several VMs, several VMDKs per VM and more than two counters
# per VMDK -- the shape tests/test_parser.py is required to cover.
VM_LAYOUT = {
    "vm1": ["scsi0:0", "scsi0:1"],
    "vm2": ["scsi0:0", "scsi1:3"],
    "prod-db-01": ["scsi0:0"],
}

# Deliberately more than the two latency counters the old report hardcoded,
# including counters no allowlist would know about.
VMDK_COUNTERS = [
    "Average MilliSec/Write",
    "Average MilliSec/Read",
    "Commands/sec",
    "Reads/sec",
    "MBWritten/sec",
    "Average Outstanding IO",
]

# Non-VMDK noise, including a Physical Disk column that carries one of the
# latency counter names, so discovery cannot get away with matching on the
# counter alone.
NOISE_COLUMNS = [
    "Physical Disk(naa.60000000000000000)\\Average MilliSec/Write",
    "Physical Cpu(_Total)\\% Util Time",
    "Group Cpu(1234:vm1)\\% Ready",
    "Memory\\Machine MBytes",
]


def vmdk_column_tails(layout=None, counters=None):
    """Return (column tails, expected (vm, disk, counter) keys).

    ``disk`` is ``None`` for a VM-level rollup instance.
    """
    layout = VM_LAYOUT if layout is None else layout
    counters = VMDK_COUNTERS if counters is None else counters

    tails = []
    expected = []
    for vm, disks in layout.items():
        for instance, disk in [(vm, None)] + [("%s:%s" % (vm, d), d) for d in disks]:
            for counter in counters:
                tails.append("Virtual Disk(%s)\\%s" % (instance, counter))
                expected.append((vm, disk, counter))
    return tails, expected


@pytest.fixture
def multi_vm_csv(tmp_path):
    """A capture with 3 VMs, 5 VMDKs and 6 counters per instance, plus noise."""
    tails, expected = vmdk_column_tails()
    path = write_csv(tmp_path / "multi_vm.csv", tails + NOISE_COLUMNS)
    return path, expected


@pytest.fixture
def no_vmdk_csv(tmp_path):
    """A valid capture that contains no ``Virtual Disk`` columns at all."""
    return write_csv(tmp_path / "no_vmdk.csv", NOISE_COLUMNS)
