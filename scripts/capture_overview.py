#!/usr/bin/env python3
"""
CLI wrapper for esxtop_visualizer.summary.capture_overview.

Usage:
    ./scripts/capture_overview.py <esxtop-batch.csv> [--json]

Prints the capture overview (hostname(s), sample count, first and last
timestamp, duration) from one pass over the header and timestamp column.

Default output is one ``key<TAB>value`` line per field, which the describe
shell scripts read without needing jq. ``--json`` prints the same fields as a
JSON object. Exits non-zero, with the reason on stderr, if the file is missing,
empty, or has no recognised timestamps.
"""

import argparse
import json
import sys
from pathlib import Path

# Add src/ to path for development mode (allows running without installation)
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from esxtop_visualizer.summary import capture_overview


def main(argv=None):
    parser = argparse.ArgumentParser(description="Overview of an esxtop batch capture.")
    parser.add_argument("csv_file", help="esxtop batch mode CSV file")
    parser.add_argument("--json", action="store_true", help="print JSON instead of key<TAB>value lines")
    args = parser.parse_args(argv)

    try:
        overview = capture_overview(args.csv_file)
    except (OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    fields = overview.as_dict()
    if args.json:
        print(json.dumps(fields, indent=2))
        return 0

    fields["hostnames"] = " ".join(fields["hostnames"])
    fields["duration_seconds"] = int(overview.duration_seconds)
    interval = fields["sample_interval_seconds"]
    fields["sample_interval_seconds"] = "" if interval is None else f"{interval:g}"
    for key, value in fields.items():
        print(f"{key}\t{value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
