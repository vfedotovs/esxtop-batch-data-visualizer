"""
``esxtop-viz``: one command line for the describe pipeline.

Subcommands (plan.md PM-C.1)::

    esxtop-viz describe CAPTURE.csv [--yes]       console summary + write/read latency
    esxtop-viz stats    CAPTURE.csv [--scope vm|pdisk|both]
                                                  MIN/AVG/MAX per discovered counter
    esxtop-viz list     CAPTURE.csv [--pattern RE] [--limit N] [--categories]
                                                  columns (or VM VMDK categories)
    esxtop-viz chart    CAPTURE.csv COLUMN [--scale S] [--output PNG] [--show]
                                                  extract one column and chart it
    esxtop-viz all      CAPTURE.csv               stats for VMs and physical disks

Every subcommand that writes ``col_*.data`` files takes ``--output-dir``
(default: the current directory). Run as ``esxtop-viz`` once the package is
installed, or ``python -m esxtop_visualizer`` from a checkout.

``describe`` asks before printing the latency tables, as the old script did;
``--yes`` or ``ESXTOP_NONINTERACTIVE=1`` answers yes.
"""

import argparse
import os
import sys
from typing import List, Optional

from . import describe as lib
from .extractor import NoSamplesError, extract_and_save
from .parser import (
    discover_vmdk_categories,
    format_vmdk_categories,
    parse_csv_header,
    print_column_info,
)


def _output_dir(args) -> str:
    os.makedirs(args.output_dir, exist_ok=True)
    return args.output_dir


def _color(args) -> bool:
    return not args.no_color


def _cmd_describe(args) -> int:
    answer = None
    if args.yes or os.environ.get("ESXTOP_NONINTERACTIVE") == "1":
        answer = lambda _prompt: "y"  # noqa: E731
    lib.describe_report(args.csv, sys.stdout, sys.stderr, output_dir=_output_dir(args),
                        color=_color(args), answer=answer)
    return 0


def _cmd_stats(args) -> int:
    failed = False
    if args.scope in ("vm", "both"):
        try:
            lib.vm_stats_report(args.csv, sys.stdout, sys.stderr,
                                output_dir=_output_dir(args), color=_color(args))
        except lib.DescribeError as error:
            if args.scope == "vm":
                raise
            _report_error(error)
            failed = True
    if args.scope in ("pdisk", "both"):
        try:
            lib.pdisk_report(args.csv, sys.stdout, sys.stderr,
                             output_dir=_output_dir(args), color=_color(args))
        except lib.DescribeError as error:
            if args.scope == "pdisk":
                raise
            _report_error(error)
            failed = True
    return 1 if failed else 0


def _cmd_all(args) -> int:
    args.scope = "both"
    return _cmd_stats(args)


def _cmd_list(args) -> int:
    if args.categories:
        for line in format_vmdk_categories(discover_vmdk_categories(args.csv)):
            print(line)
        return 0
    columns = parse_csv_header(args.csv)
    if args.pattern:
        columns = [c for c in columns if c.matches_pattern(args.pattern)]
    for column in columns[: args.limit] if args.limit else columns:
        print_column_info(column, verbose=False)
    return 0


def _cmd_chart(args) -> int:
    from .visualizer import visualize

    output_dir = _output_dir(args)
    by_index = {c.index: c for c in parse_csv_header(args.csv)}
    title = by_index[args.column].get_friendly_name() if args.column in by_index else None
    data_file = extract_and_save(
        args.csv, args.column,
        output_file=os.path.join(output_dir, f"col_{args.column}.data"),
        column_title=title,
    )
    output = args.output or os.path.join(output_dir, f"esxtop_col_{args.column}.png")
    visualize(data_file, scale=args.scale, output_file=output, show=args.show)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="esxtop-viz",
        description="Describe, summarise and chart esxtop batch-mode captures.",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    def add(name, func, help_text, writes=True):
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("csv", nargs="?", default="", metavar="CAPTURE.csv",
                         help="esxtop batch-mode capture (PDH-CSV)")
        if writes:
            cmd.add_argument("-o", "--output-dir", default=".",
                             help="directory for col_*.data files (default: .)")
            cmd.add_argument("--no-color", action="store_true",
                             help="no ANSI bold in headings")
        cmd.set_defaults(func=func)
        return cmd

    cmd = add("describe", _cmd_describe,
              "Capture summary, VM/VMDK lists and write/read latency tables.")
    cmd.add_argument("-y", "--yes", action="store_true",
                     help="do not ask before the latency tables "
                          "(also ESXTOP_NONINTERACTIVE=1)")

    cmd = add("stats", _cmd_stats,
              "MIN/AVG/MAX table for every VM VMDK counter, and/or physical disks.")
    cmd.add_argument("--scope", choices=("vm", "pdisk", "both"), default="vm",
                     help="vm: VM VMDK counters (default); pdisk: naa.* devices; both")

    add("all", _cmd_all, "VM VMDK stats followed by the physical-disk report.")

    cmd = add("list", _cmd_list, "List header columns, or VM VMDK categories.", writes=False)
    cmd.add_argument("--pattern", help="only columns whose header matches this regex")
    cmd.add_argument("--limit", type=int, help="print at most N columns")
    cmd.add_argument("--categories", action="store_true",
                     help='print "vm<TAB>vmdk<TAB>counter" per VM VMDK category')

    cmd = add("chart", _cmd_chart, "Extract one column and save its chart as PNG.")
    cmd.add_argument("column", type=int, help="zero-based column index (see `list`)")
    cmd.add_argument("--scale", type=float, default=1.0, help="multiply values by this")
    cmd.add_argument("--output", help="PNG path (default: OUTPUT_DIR/esxtop_col_N.png)")
    cmd.add_argument("--show", action="store_true", help="also open an interactive window")
    return parser


def _report_error(error: Exception) -> None:
    message = getattr(error, "message", str(error))
    if message:
        print(f"Error: {message}", file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command not in ("describe", "stats", "all"):
            lib.check_input_file(args.csv)
        return args.func(args)
    except lib.DescribeError as error:
        sys.stdout.flush()
        _report_error(error)
        return error.exit_code
    except NoSamplesError as error:
        _report_error(error)
        return 1
    except (OSError, ValueError) as error:
        _report_error(error)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
