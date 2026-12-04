"""
``esxtop-viz``: one command line for the describe pipeline.

Subcommands (plan.md PM-C.1)::

    esxtop-viz describe CAPTURE.csv [RUN_DIR] [--yes]
                                                  console summary + write/read latency
    esxtop-viz stats    CAPTURE.csv [RUN_DIR] [--scope vm|pdisk|both]
                                                  MIN/AVG/MAX per discovered counter
    esxtop-viz list     CAPTURE.csv [--pattern RE] [--limit N] [--categories]
                                                  columns (or VM VMDK categories)
    esxtop-viz chart    CAPTURE.csv COLUMN [--scale S] [--output FILE]
                        [--format png|svg] [--size WxH] [--no-reference-lines] [--show]
                                                  extract one column and chart it
    esxtop-viz all      CAPTURE.csv [RUN_DIR] [--no-charts] [--lines N]
                        [--only KIND=PATTERN] [--exclude KIND=PATTERN]
                        [--format png|svg] [--size WxH]
                                                  stats and charts for every category
    (stats, all) [--percentiles] [--thresholds|--warn-ms N --crit-ms N] [--export csv,json]
                                                  count/p50/p95/p99, WARN/CRIT flags, summary.csv/json
    (all) [--html] [--html-points N] [--html-cdn]
                                                  also write report.html (interactive Plotly report)
    esxtop-viz html     CAPTURE.csv [RUN_DIR] [--top N] [--lines N] [--html-points N]
                        [--html-cdn] [--only ...] [--exclude ...]
                                                  only report.html (needs: pip install esxtop-visualizer[html])
    esxtop-viz serve    CAPTURE.csv [RUN_DIR] [--host H] [--port N] [html options]
                                                  write report.html as `html` does, then serve it
                                                  (default http://127.0.0.1:8080/)
    esxtop-viz category CAPTURE.csv NAME [-o DIR] [--lines N]
                        [--format png|svg] [--size WxH]
                                                  chart + MIN/AVG/MAX for one category
    esxtop-viz devices  CAPTURE.csv [RUN_DIR] [--top N] [--lines N]
                        [--format png|svg] [--size WxH]
                                                  stats + charts per physical disk and counter
    esxtop-viz iops      CAPTURE.csv [RUN_DIR] [--lines N]
                        [--format png|svg] [--size WxH]
                                                  VMDK read/write commands/s (IOPS)

``describe``, ``stats`` and ``all`` write their results into one per-run
directory (layout: :mod:`esxtop_visualizer.report`): ``RUN_DIR``, else
``$ESXTOP_RUN_DIR``, else ``<capture>_report_<YYYYmmdd-HHMMSS>`` in the current
directory, created on the first write. When the run finishes it also writes
``index.md``, a Markdown summary that links every chart and stats block and
tabulates min/max/average (and percentiles, when present) across categories.
``--top N`` (or ``$ESXTOP_REPORT_TOP``,
default 20, 0 = all) sets how many per-instance files each category gets.
``all`` also honours ``--only`` / ``--exclude KIND=PATTERN`` (KIND is vm,
vmdk, device or category; PATTERN is a name or glob) to restrict the run;
a filter that matches nothing exits 2 with the closest names and writes
nothing.
``chart`` writes ``col_N.data`` and the chart (PNG by default, SVG with
``--format svg``) into ``--output-dir`` (default: .). ``--size WxH`` or
``--width``/``--height`` set the figure size in inches (default 12x6).
Min, max and average are drawn as annotated reference lines unless
``--no-reference-lines`` is given.
``category`` writes ``<category>.<fmt>`` (PNG, or SVG with ``--format svg``) and
``<category>.txt`` into ``--output-dir``, sized by ``--size``/``--width``/``--height``,
and prints the same MIN/AVG/MAX table ``stats`` prints for that category; an
unknown NAME exits 2 with the closest names and writes nothing.
``devices`` writes ``devices/<category>.{txt,png}`` and, for the ``--top`` busiest
devices, ``devices/<device>/<category>.{txt,png}`` for every latency, IOPS and
throughput counter of the physical disks (``naa.*``/``eui.*``/``t10.*`` by default,
``$ESXTOP_PDISK_PREFIXES``); ``all`` writes the same files.
``serve`` takes every option of ``html`` and serves only the report it just
wrote, until Ctrl-C or SIGTERM. There is no authentication: anyone who can
reach ``--host``/``--port`` can read the report. Categories that failed are
listed and the rest is served; without a report it exits non-zero.
``iops`` writes IOPS (``Commands/sec``, ``Reads/sec``, ``Writes/sec``) stats
and charts into the per-run directory, per VMDK per VM, and always reports
missing IOPS counters rather than skipping them silently.
Run as ``esxtop-viz`` once the package is installed, or
``python -m esxtop_visualizer`` from a checkout.

``describe`` asks before printing the latency tables, as the old script did;
``--yes`` or ``ESXTOP_NONINTERACTIVE=1`` answers yes.
"""

import argparse
import os
import sys
from typing import TYPE_CHECKING, List, Optional

from . import describe as lib
from . import serve, stats_export
from .extractor import NoSamplesError, extract_and_save
from .filters import (add_filter_arguments, filters_from_args, resolve_selection,
                      selected_sources)
from .html_report import DEFAULT_POINTS as DEFAULT_HTML_POINTS
from .load import debug_enabled
from .parser import (
    discover_vmdk_categories,
    format_vmdk_categories,
    parse_csv_header,
    print_column_info,
)

if TYPE_CHECKING:  # pragma: no cover
    from .fullrun import FullRunResult


def _run_dir(args) -> str:
    # Resolved once, so `stats --scope both` / `all` share one directory.
    if not getattr(args, "resolved_run_dir", None):
        args.resolved_run_dir = lib.resolve_run_dir(args.csv, args.run_dir)
    return args.resolved_run_dir


def _output_dir(args) -> str:
    os.makedirs(args.output_dir, exist_ok=True)
    return args.output_dir


def _color(args) -> bool:
    return not args.no_color


def _load(args) -> lib.CaptureLoad:
    """The run's one :class:`~esxtop_visualizer.load.CaptureLoad`."""
    if not getattr(args, "capture_load", None):
        args.capture_load = lib.CaptureLoad(args.csv)
    return args.capture_load


def _cmd_describe(args) -> int:
    answer = None
    if args.yes or os.environ.get("ESXTOP_NONINTERACTIVE") == "1":
        answer = lambda _prompt: "y"  # noqa: E731
    lib.describe_report(args.csv, sys.stdout, sys.stderr, run_dir=_run_dir(args),
                        top=args.top, color=_color(args), answer=answer,
                        load=_load(args))
    return 0


def _extended(args) -> Optional[stats_export.SummaryCollector]:
    """The collector for --percentiles/--thresholds/--export, or None (plain tables)."""
    formats = tuple(f for f in (args.export or "").split(",") if f)
    wants_thresholds = (args.thresholds or args.warn_ms is not None
                        or args.crit_ms is not None)
    if not (args.percentiles or wants_thresholds or formats):
        return None
    thresholds = None
    if wants_thresholds:
        thresholds = stats_export.Thresholds(
            stats_export.DEFAULT_WARN_MS if args.warn_ms is None else args.warn_ms,
            stats_export.DEFAULT_CRIT_MS if args.crit_ms is None else args.crit_ms,
            args.threshold_stat)
    return stats_export.SummaryCollector(thresholds, formats)


def _cmd_stats(args) -> int:
    extended = _extended(args)
    extra = {} if extended is None else {"extended": extended}
    failed = False
    reports = {"vm": ["describe"], "pdisk": ["describe-pdisk"],
               "both": ["describe", "describe-pdisk"]}[args.scope]
    selection = getattr(args, "selection", None)
    lib.plan_report_columns(_load(args), reports, selection=selection)
    if args.scope in ("vm", "both"):
        try:
            lib.vm_stats_report(args.csv, sys.stdout, sys.stderr, run_dir=_run_dir(args),
                                top=args.top, color=_color(args), load=_load(args),
                                selection=selection, **extra)
        except lib.DescribeError as error:
            if args.scope == "vm":
                raise
            _report_error(error)
            failed = True
    if args.scope in ("pdisk", "both"):
        try:
            lib.pdisk_report(args.csv, sys.stdout, sys.stderr, run_dir=_run_dir(args),
                             top=args.top, color=_color(args), load=_load(args),
                             selection=selection, **extra)
        except lib.DescribeError as error:
            if args.scope == "pdisk":
                raise
            _report_error(error)
            failed = True
    return 1 if failed else 0


def _cmd_devices(args) -> int:
    from .devices import device_report

    result = device_report(args.csv, sys.stdout, sys.stderr, run_dir=_run_dir(args),
                           top=args.top, lines=args.lines, color=_color(args), fmt=args.fmt,
                           size=args.size, width=args.width, height=args.height,
                           load=_load(args), workers=args.workers)
    return result.failures.exit_code() if result.failures is not None else 0


def _html_options(args):
    """:class:`HtmlOptions` for ``--html`` / the ``html`` command, or ``None``.

    Fails with a clear message (exit 2) before any work when plotly is missing.
    """
    if not getattr(args, "html", False):
        return None
    from .html_report import HtmlOptions, HtmlReportError, require_plotly

    try:
        require_plotly()
        return HtmlOptions(points=args.html_points, cdn=args.html_cdn)
    except HtmlReportError as error:
        raise lib.DescribeError(str(error), exit_code=2) from error


def _write_html(args) -> "FullRunResult":
    """Write only ``report.html`` (and refresh ``index.md`` when the run has one)."""
    args.html = True
    options = _html_options(args)
    selection = None
    filters = filters_from_args(args)
    if filters:
        selection = resolve_selection(args.csv, filters)
    from .fullrun import render_full_run

    return render_full_run(args.csv, _run_dir(args), sys.stdout, sys.stderr, top=args.top,
                           lines=args.lines, load=_load(args), color=_color(args),
                           sources=selected_sources(selection), html=options,
                           html_only=True)


def _cmd_html(args) -> int:
    return _write_html(args).failures.exit_code()


def _cmd_serve(args) -> int:
    """``html``, then serve the report this run wrote until SIGINT or SIGTERM."""
    result = _write_html(args)
    # Not "does the file exist": RUN_DIR may hold the report of an earlier run.
    if result.html is None:
        if result.failures:  # already listed on stderr
            return result.failures.exit_code()
        raise lib.DescribeError("nothing to serve: no VMDK or physical disk counters "
                                f"to report in '{args.csv}'")
    sys.stdout.flush()  # a container log shows it now, not when the server stops
    try:
        return serve.serve_report(os.path.join(_run_dir(args), result.html),
                                  host=args.host, port=args.port)
    except OSError as error:
        raise lib.DescribeError(f"cannot serve on {args.host}:{args.port}: "
                                f"{error.strerror or error}") from error


def _cmd_all(args) -> int:
    html_options = _html_options(args)  # plotly missing: stop before the stats
    args.scope = "both"
    filters = filters_from_args(args)
    selection = None
    if filters:
        # Resolved from the header before anything is written (#56).
        selection = resolve_selection(args.csv, filters)
        args.selection = selection
        if not selection.include_vms:
            args.scope = "pdisk"
        elif not selection.include_devices:
            args.scope = "vm"
    status = _cmd_stats(args)
    from .devices import discover_devices, print_inventory
    from .fullrun import coverage_notes, render_full_run

    # Which latency/IOPS/throughput counters the VMDKs have (#50-#52), and
    # which physical disks are covered (#47, #53); header-only.
    coverage_notes(args.csv, sys.stdout, sys.stderr, color=_color(args))
    inventory = discover_devices(args.csv)
    if (selection is None or selection.include_devices) and (
            inventory.devices or inventory.skipped):
        print_inventory(lib._Writer(sys.stdout, sys.stderr, _color(args)), inventory)

    # Charts for every VMDK category (#49) and every device counter (#53),
    # plus the device text tables (also with --no-charts). A category that
    # fails is logged and skipped; the run still finishes and exits non-zero.
    result = render_full_run(args.csv, _run_dir(args), sys.stdout, sys.stderr,
                             top=args.top, lines=args.lines, fmt=args.fmt, size=args.size,
                             width=args.width, height=args.height, load=_load(args),
                             workers=args.workers, charts=not args.no_charts,
                             color=_color(args), sources=selected_sources(selection),
                             html=html_options)
    return 1 if status else result.failures.exit_code()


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
    from .visualizer import generate_output_filename, visualize

    output_dir = _output_dir(args)
    by_index = {c.index: c for c in parse_csv_header(args.csv)}
    title = by_index[args.column].get_friendly_name() if args.column in by_index else None
    data_file = extract_and_save(
        args.csv, args.column,
        output_file=os.path.join(output_dir, f"col_{args.column}.data"),
        column_title=title,
    )
    default_name = generate_output_filename(
        f"col_{args.column}.data", fmt=args.fmt or "png"
    )
    output = args.output or os.path.join(output_dir, default_name)
    visualize(
        data_file,
        scale=args.scale,
        output_file=output,
        show=args.show,
        fmt=args.fmt,
        size=args.size,
        width=args.width,
        height=args.height,
        reference_lines=args.reference_lines,
    )
    return 0


def _cmd_category(args) -> int:
    from .category import category_report

    category_report(args.csv, args.name, sys.stdout, sys.stderr,
                    output_dir=args.output_dir, lines=args.lines, color=_color(args),
                    fmt=args.fmt, size=args.size, width=args.width, height=args.height,
                    load=_load(args))
    return 0


def _cmd_iops(args) -> int:
    from .iops import iops_report

    iops_report(args.csv, sys.stdout, sys.stderr, run_dir=_run_dir(args),
                top=args.top, lines=args.lines, color=_color(args),
                fmt=args.fmt, size=args.size, width=args.width, height=args.height,
                load=_load(args))
    return 0


def _add_html_args(cmd, *, flag: bool = True) -> None:
    group = cmd.add_argument_group("interactive HTML report (#75; needs the [html] extra)")
    if flag:
        group.add_argument("--html", action="store_true",
                           help="also write report.html: a self-contained interactive "
                                "Plotly report, linked from index.md")
    group.add_argument("--html-points", type=int, default=DEFAULT_HTML_POINTS, metavar="N",
                       help="samples kept per plotted series; longer series become a "
                            f"min/max envelope (default {DEFAULT_HTML_POINTS})")
    group.add_argument("--html-cdn", action="store_true",
                       help="load plotly.js from the CDN instead of inlining its ~4.8 MB "
                            "(a much smaller file that then needs internet to open)")


def _add_workers_arg(cmd) -> None:
    cmd.add_argument("--workers", type=int, default=None, metavar="N",
                     help="chart worker processes (default: $ESXTOP_CHART_WORKERS, "
                          "else min(4, CPUs); at most 16; 1 = draw in-process)")


def _add_style_args(cmd, *, output_hint="taken from --output, else png") -> None:
    """Chart-size and image-format options shared by ``chart`` and ``category``."""
    cmd.add_argument("--format", dest="fmt", choices=("png", "svg"),
                     help=f"image format (default: {output_hint})")
    cmd.add_argument("--width", type=float, help="chart width in inches (default: 12)")
    cmd.add_argument("--height", type=float, help="chart height in inches (default: 6)")
    cmd.add_argument("--size", help="chart size as WIDTHxHEIGHT inches (e.g. 12x6)")


def _add_extended_args(cmd) -> None:
    group = cmd.add_argument_group("percentiles, thresholds and export (#48)")
    group.add_argument("--percentiles", action="store_true",
                       help="tables show count, min, avg, p50, p95, p99 and max")
    group.add_argument("--thresholds", action="store_true",
                       help="flag latency rows above --warn-ms / --crit-ms "
                            f"(defaults {stats_export.DEFAULT_WARN_MS:g} / "
                            f"{stats_export.DEFAULT_CRIT_MS:g} ms)")
    group.add_argument("--warn-ms", type=float, default=None, metavar="MS",
                       help="WARN above this latency (implies --thresholds)")
    group.add_argument("--crit-ms", type=float, default=None, metavar="MS",
                       help="CRIT above this latency (implies --thresholds)")
    group.add_argument("--threshold-stat", choices=stats_export.THRESHOLD_STATS,
                       default=stats_export.DEFAULT_THRESHOLD_STAT,
                       help="statistic compared with the thresholds "
                            f"(default {stats_export.DEFAULT_THRESHOLD_STAT})")
    group.add_argument("--export", default=None, metavar="FORMAT[,FORMAT]",
                       help="also write summary.csv and/or summary.json (csv, json) "
                            "into the run directory")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="esxtop-viz",
        description="Describe, summarise and chart esxtop batch-mode captures.",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    def top_count(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a whole number: {text!r}")
        if value < 0:
            raise argparse.ArgumentTypeError("must be 0 or more")
        return value

    def port_number(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a whole number: {text!r}")
        if not 0 <= value <= 65535:
            raise argparse.ArgumentTypeError("must be 0 to 65535")
        return value

    def add(name, func, help_text, writes=None):
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument("csv", nargs="?", default="", metavar="CAPTURE.csv",
                         help="esxtop batch-mode capture (PDH-CSV)")
        if writes == "run_dir":
            cmd.add_argument("run_dir", nargs="?", default=None, metavar="RUN_DIR",
                             help="per-run results directory (default: $ESXTOP_RUN_DIR, "
                                  "else <capture>_report_<time>)")
            cmd.add_argument("--top", type=top_count, default=None, metavar="N",
                             help="per-instance files per category "
                                  "(default: $ESXTOP_REPORT_TOP or 20; 0 = all)")
        elif writes == "output_dir":
            cmd.add_argument("-o", "--output-dir", default=".",
                             help="directory for the chart and its data/stats files (default: .)")
        if writes:
            cmd.add_argument("--no-color", action="store_true",
                             help="no ANSI bold in headings")
        cmd.set_defaults(func=func)
        return cmd

    cmd = add("describe", _cmd_describe,
              "Capture summary, VM/VMDK lists and write/read latency tables.",
              writes="run_dir")
    cmd.add_argument("-y", "--yes", action="store_true",
                     help="do not ask before the latency tables "
                          "(also ESXTOP_NONINTERACTIVE=1)")

    cmd = add("stats", _cmd_stats,
              "MIN/AVG/MAX table for every VM VMDK counter, and/or physical disks.",
              writes="run_dir")
    cmd.add_argument("--scope", choices=("vm", "pdisk", "both"), default="vm",
                     help="vm: VM VMDK counters (default); pdisk: naa.*/eui.*/t10.* devices; both")
    _add_extended_args(cmd)

    cmd = add("all", _cmd_all,
              "Full run: stats and a chart for every VM VMDK category, then physical disks.",
              writes="run_dir")
    _add_style_args(cmd, output_hint="png")
    cmd.add_argument("--lines", type=top_count, default=None, metavar="N",
                     help="instances drawn on each category chart, highest average first "
                          "(default 10; 0 = all)")
    cmd.add_argument("--no-charts", action="store_true",
                     help="text stats only, no charts")
    _add_workers_arg(cmd)
    _add_extended_args(cmd)
    _add_html_args(cmd)
    add_filter_arguments(cmd)

    def add_html_command(name, func, help_text):
        cmd = add(name, func, help_text, writes="run_dir")
        cmd.add_argument("--lines", type=top_count, default=None, metavar="N",
                         help="instances plotted when a category opens, highest average "
                              "first (default 10; 0 = all)")
        _add_html_args(cmd, flag=False)
        add_filter_arguments(cmd)
        return cmd

    add_html_command("html", _cmd_html,
                     "Only the interactive HTML report (report.html) of every category.")

    cmd = add_html_command("serve", _cmd_serve,
                           "Write the interactive HTML report like `html`, then serve it "
                           "over HTTP until Ctrl-C.")
    group = cmd.add_argument_group("server (no authentication)")
    group.add_argument("--host", default=serve.DEFAULT_HOST, metavar="H",
                       help="address to listen on (default %(default)s, this machine only; "
                            "0.0.0.0 = every interface)")
    group.add_argument("--port", type=port_number, default=serve.DEFAULT_PORT, metavar="N",
                       help="port to listen on (default %(default)s; 0 = any free port)")

    cmd = add("devices", _cmd_devices,
              "Stats and charts for every latency, IOPS and throughput counter of physical disks.",
              writes="run_dir")
    _add_style_args(cmd, output_hint="png")
    cmd.add_argument("--lines", type=top_count, default=None, metavar="N",
                     help="devices drawn on each cross-device chart, highest average "
                          "first (default 10; 0 = all)")
    _add_workers_arg(cmd)

    cmd = add("list", _cmd_list, "List header columns, or VM VMDK categories.")
    cmd.add_argument("--pattern", help="only columns whose header matches this regex")
    cmd.add_argument("--limit", type=int, help="print at most N columns")
    cmd.add_argument("--categories", action="store_true",
                     help='print "vm<TAB>vmdk<TAB>counter" per VM VMDK category')

    cmd = add("chart", _cmd_chart, "Extract one column and save its chart (PNG or SVG).",
              writes="output_dir")
    cmd.add_argument("column", type=int, help="zero-based column index (see `list`)")
    cmd.add_argument("--scale", type=float, default=1.0, help="multiply values by this")
    cmd.add_argument("--output", help="chart path (default: OUTPUT_DIR/esxtop_col_N.png or .svg)")
    _add_style_args(cmd)
    ref = cmd.add_mutually_exclusive_group()
    ref.add_argument("--reference-lines", dest="reference_lines", action="store_true",
                     help="draw annotated min/max/avg lines (the default)")
    ref.add_argument("--no-reference-lines", dest="reference_lines", action="store_false",
                     help="do not draw min, max and average reference lines")
    cmd.set_defaults(reference_lines=True)
    cmd.add_argument("--show", action="store_true", help="also open an interactive window")

    cmd = add("category", _cmd_category,
              "Chart one VM VMDK category and print its MIN/AVG/MAX table, in one run.",
              writes="output_dir")
    cmd.add_argument("name", metavar="CATEGORY",
                     help='counter name, e.g. "Average MilliSec/Write" '
                          "(see `list --categories`)")
    _add_style_args(cmd, output_hint="png")
    cmd.add_argument("--lines", type=top_count, default=None, metavar="N",
                     help="instances drawn on the chart, highest average first "
                          "(default 10; 0 = all; the table always lists every instance)")

    cmd = add("iops", _cmd_iops,
              "Stats and charts for VMDK read/write commands/s (IOPS).",
              writes="run_dir")
    _add_style_args(cmd, output_hint="png")
    cmd.add_argument("--lines", type=top_count, default=None, metavar="N",
                     help="instances drawn on the category chart, highest average first "
                          "(default 10; 0 = all)")
    return parser


def _report_error(error: Exception) -> None:
    message = getattr(error, "message", str(error))
    if message:
        print(f"Error: {message}", file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command not in ("describe", "stats", "all", "category", "devices", "iops",
                                "html", "serve"):
            lib.check_input_file(args.csv)
        try:
            return args.func(args)
        finally:
            if getattr(args, "capture_load", None) and debug_enabled():
                print(args.capture_load.summary(), file=sys.stderr)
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
