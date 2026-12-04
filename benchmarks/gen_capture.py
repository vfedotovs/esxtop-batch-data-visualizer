"""Write a synthetic esxtop batch-mode (PDH-CSV) capture for benchmarks.

    python benchmarks/gen_capture.py OUT.csv --vms 1500 --rows 1560    # ~400 MB
    python benchmarks/gen_capture.py OUT.csv --vms 1500 --size-mb 1024 # ~1 GB

Each VM gets three virtual disks with seven counters each plus two VM-level
rollups, and the host eight physical devices -- 23 columns per VM, 17 fixed --
the layout of the captures the describe reports are built for. Values are
seeded, so a given argument list always writes the same bytes. Rows are
written as they are generated: memory stays flat whatever the size.
"""

import argparse
import random
import sys
from datetime import datetime, timedelta

HOST = "esx01.example.com"
VMDK_COUNTERS = (
    "Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec",
    "Reads/sec", "Writes/sec", "MBytes Read/sec", "MBytes Written/sec",
)
VM_COUNTERS = ("Average MilliSec/Read", "Average MilliSec/Write")
PDISK_COUNTERS = ("Average Driver MilliSec/Read", "Average Driver MilliSec/Write")


def header(vms: int, disks: int = 3, devices: int = 8):
    cols = ["(PDH-CSV 4.0) (UTC)(0)"]
    for v in range(vms):
        for d in range(disks):
            cols += [f"\\\\{HOST}\\Virtual Disk(VM{v}:scsi0:{d})\\{c}" for c in VMDK_COUNTERS]
        cols += [f"\\\\{HOST}\\Virtual Disk(VM{v})\\{c}" for c in VM_COUNTERS]
    for n in range(devices):
        cols += [f"\\\\{HOST}\\Physical Disk SCSI Device(naa.6005{n:04d})\\{c}"
                 for c in PDISK_COUNTERS]
    return cols


def write_capture(path: str, vms: int, rows: int = 0, size_mb: float = 0,
                  seed: int = 62, interval: int = 2) -> int:
    """Write the capture; returns the number of data rows written."""
    rng = random.Random(seed)
    cols = header(vms)
    # Pre-render a pool of cells: the per-cell cost is then one choice().
    pool = [f'"{rng.random() * 20:.2f}"' for _ in range(4096)]
    start = datetime(2026, 11, 1, 10, 0, 0)
    target = size_mb * 1024 * 1024
    written = 0
    with open(path, "w", newline="") as out:
        out.write(",".join(f'"{c}"' for c in cols) + "\n")
        size = out.tell()
        n = len(cols) - 1
        while (rows and written < rows) or (not rows and size < target):
            stamp = (start + timedelta(seconds=interval * written)).strftime("%m/%d/%Y %H:%M:%S")
            line = f'"{stamp}",' + ",".join(rng.choices(pool, k=n)) + "\n"
            out.write(line)
            size += len(line)
            written += 1
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output")
    parser.add_argument("--vms", type=int, default=1500, help="VMs (23 columns each)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--rows", type=int, help="number of samples")
    group.add_argument("--size-mb", type=float, help="write rows until the file reaches this size")
    parser.add_argument("--seed", type=int, default=62)
    args = parser.parse_args(argv)
    rows = write_capture(args.output, args.vms, rows=args.rows or 0,
                         size_mb=args.size_mb or 0, seed=args.seed)
    print(f"{args.output}: {len(header(args.vms))} columns, {rows} rows", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
