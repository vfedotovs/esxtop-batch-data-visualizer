"""Capture builders shared by the describe pipeline tests.

``synthetic_capture`` mirrors the generator used to size the describe work
(VMs x 3 disks x 7 counters, VM-level rollups and 8 naa.* devices), seeded so
every run writes the same file. ``edge_case_capture`` packs the awkward cases
the bash scripts had to agree on: CRLF line endings, a non-ASCII VM name,
blank / "x" / "nan" / "inf" / "1e-05" cells, negative values, a repeated
timestamp, a short final row, tied averages and a non-naa physical device.
"""

import random
import re
from datetime import datetime, timedelta
from pathlib import Path

HOST = "esx01.example.com"
VMDK_COUNTERS = (
    "Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec", "Reads/sec",
    "Writes/sec", "MBytes Read/sec", "MBytes Written/sec",
)


def _col(category, counter):
    return f'"\\\\{HOST}\\{category}\\{counter}"'


def synthetic_capture(path, vms=3, rows=40, timestamps="us", seed=7):
    """Write a synthetic capture; ``timestamps`` is "us", "ms" or "iso"."""
    rng = random.Random(seed)
    cols = ['"(PDH-CSV 4.0) (UTC)(0)"']
    for vm in range(vms):
        for disk in range(3):
            cols += [_col(f"Virtual Disk(VM{vm}:scsi0:{disk})", c) for c in VMDK_COUNTERS]
        cols += [_col(f"Virtual Disk(VM{vm})", c)
                 for c in ("Average MilliSec/Read", "Average MilliSec/Write")]
    for dev in range(8):
        cols += [_col(f"Physical Disk SCSI Device(naa.6005{dev:04d})", c)
                 for c in ("Average Driver MilliSec/Read", "Average Driver MilliSec/Write")]
    start = datetime(2026, 11, 1, 10, 0, 0)
    lines = [",".join(cols)]
    for row in range(rows):
        moment = start + timedelta(seconds=2 * row)
        if timestamps == "iso":
            stamp = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            stamp = moment.strftime("%m/%d/%Y %H:%M:%S") + (".123" if timestamps == "ms" else "")
        values = [f'"{rng.random() * 20:.2f}"' for _ in cols[1:]]
        lines.append(",".join([f'"{stamp}"'] + values))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(path)


def edge_case_capture(path):
    spec = [
        ("Virtual Disk(VMa)", "Average MilliSec/Write"),
        ("Virtual Disk(VMa:scsi0:0)", "Average MilliSec/Write"),
        ("Virtual Disk(VMa:scsi0:1)", "Average MilliSec/Write"),
        ("Virtual Disk(VMb:scsi0:0)", "Average MilliSec/Write"),
        ("Virtual Disk(VMa)", "Average MilliSec/Read"),
        ("Virtual Disk(VMa:scsi0:0)", "Average MilliSec/Read"),
        ("Virtual Disk(VMa:scsi0:1)", "Average MilliSec/Read"),
        ("Virtual Disk(VMb:scsi0:0)", "Average MilliSec/Read"),
        ("Virtual Disk(VMb:scsi0:0)", "Commands/sec"),
        ("Virtual Disk(V\u00e9-\u00fc:scsi1:0)", "Average MilliSec/Write"),
        ("Virtual Disk(V\u00e9-\u00fc:scsi1:0)", "Average MilliSec/Read"),
        ("Physical Disk SCSI Device(naa.6005A)", "Average Driver MilliSec/Read"),
        ("Physical Disk SCSI Device(naa.6005A)", "Average Driver MilliSec/Write"),
        ("Physical Disk SCSI Device(naa.6005B)", "Average Driver MilliSec/Read"),
        ("Physical Disk SCSI Device(naa.6005B)", "Average Driver MilliSec/Write"),
        ("Physical Disk SCSI Device(mpx.vmhba32)", "Average Driver MilliSec/Read"),
        ("Physical Disk(naa.6005A)", "Average MilliSec/Write"),
    ]
    rows = [
        ["11/01/2026 10:00:00", "1.5", "2", "2", "0", "1", "", "nan", "0", "5", "1e-05",
         "-3", "0", "0", "4", "4", "1", "9"],
        ["11/01/2026 10:00:02", "2.5", "2", "2", "0", "1", "x", "inf", "0", "5", "2",
         "-1", "0", "0", "4", "4", "1", "9"],
        ["11/01/2026 10:00:02", "3.5", "2", "2", "0", "1", "", "1", "0", "5", "2",
         "-2", "0", "0", "4", "4", "1", "9"],
        ["11/01/2026 10:01:07", "1.5", "2", "2", "0", "1", "", "1", "0", "5"],
    ]
    header = ",".join(['"(PDH-CSV 4.0) (UTC)(0)"'] + [_col(c, k) for c, k in spec])
    body = "".join(",".join(f'"{v}"' for v in row) + "\r\n" for row in rows)
    Path(path).write_bytes((header + "\r\n" + body).encode("utf-8"))
    return Path(path)


ANSI = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text):
    return ANSI.sub("", text)
