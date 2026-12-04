#!/usr/bin/env python3
"""
Write one category's summary into a per-run output directory.

Usage:
    ./scripts/write_category_report.py --run-dir DIR --category NAME \
        [--kind vmdk|device] [--top N] ROWS.tsv
    ./scripts/write_category_report.py --run-dir DIR --index [--capture FILE]

ROWS.tsv holds one tab separated line per column:
    sort_key  min  avg  max  column  instance  samples
which is what the describe scripts already build for their tables.

--top N   Also write the N worst instances (highest average) to their own
          <vm>/<vmdk>/<category>.txt (devices/<device>/... for --kind device).
          0 writes every instance. Default: 20.
--index   Rewrite index.txt listing the files in DIR and print the file count.

The layout lives in esxtop_visualizer.report. Consumed by
scripts/describe_extop.sh, describe_extop_web.sh and describe_physical_disk.sh.
"""

import argparse
import sys
from pathlib import Path

# Add src/ to path for development mode (allows running without installation)
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from esxtop_visualizer.report import (  # noqa: E402
    DEFAULT_TOP,
    KIND_DEVICE,
    KIND_VMDK,
    parse_rows,
    write_category_report,
    write_index,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--category")
    parser.add_argument("--kind", choices=(KIND_VMDK, KIND_DEVICE),
                        default=KIND_VMDK)
    parser.add_argument("--top", type=int, default=DEFAULT_TOP)
    parser.add_argument("--index", action="store_true")
    parser.add_argument("--capture")
    parser.add_argument("rows", nargs="?")
    args = parser.parse_args(argv)

    if args.top < 0:
        parser.error("--top must be 0 or more")

    if args.index:
        print(len(write_index(args.run_dir, args.capture)))
        return 0

    if not args.category or not args.rows:
        parser.error("--category and ROWS.tsv are required (or use --index)")

    try:
        with open(args.rows, encoding="utf-8") as handle:
            rows = parse_rows(handle)
        paths = write_category_report(args.run_dir, args.category, rows,
                                      args.kind, args.top)
    except (OSError, ValueError) as error:
        print("Error: %s" % error, file=sys.stderr)
        return 1

    print("Wrote %d files for '%s' to %s" % (len(paths), args.category,
                                             args.run_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
