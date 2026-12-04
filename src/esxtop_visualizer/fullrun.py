"""Full run (#49): a stats block and a chart for every VMDK category of every VM.

``esxtop-viz all`` first writes the MIN/AVG/MAX text blocks (the ``describe``
reports) and then calls :func:`render_full_run`, which charts the same
categories into the same per-run directory (layout: :mod:`report`)::

    <run_dir>/<category>.png                    every instance (top N lines)
    <run_dir>/<vm>/<vmdk>/<category>.png        one instance, beside its .txt
    <run_dir>/<vm>/rollup/<category>.png        the VM-level rollup instance

Per-instance charts are drawn for the same ``top`` highest-average instances
that get a per-instance ``.txt``, so a wide capture produces
``categories x top`` charts, not one per column.

One failing category is logged, skipped and summarised; the run goes on and
the caller exits non-zero (PM-3.11, #57). Nothing is written for a category
that failed to extract or render.

Extension points for the other full-coverage issues; none of them needs the
core below to change:

* :data:`SOURCES` - callables ``(path) -> [Job]``. ``vmdk_jobs`` is the only
  built-in; a ``naa.*`` device source (#53) is one more entry.
* ``select`` - a ``Job -> bool`` predicate for ``--only``/``--exclude`` (#56).
* ``executor`` - ``(tasks) -> [Outcome]``, called once with a lazy stream of
  picklable :class:`Task` payloads; the default is the bounded ``spawn``
  worker pool (#55, :func:`pool_executor`), :func:`serial_executor` draws
  in-process.
* :class:`failures.FailureLog` - the failure summary and exit status (#57).
* :attr:`Job.stage_label`, :attr:`Job.kind` - which table/layout a job uses.
"""

import os
from collections import OrderedDict
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import (TYPE_CHECKING, Callable, Dict, Iterable, Iterator, List, Optional,
                    Sequence, TextIO, Tuple)

from . import describe as lib
from . import report as layout
from .extractor import NoSamplesError
from .failures import STAGE_RENDER, FailureLog, discard_outputs
from .load import CaptureLoad

#: Failure-log label of the HTML report (#75); also the name of its index link.
HTML_LABEL = "report.html"
SUMMARY_INDEX = "index.md"

if TYPE_CHECKING:  # pragma: no cover
    from .html_report import HtmlOptions


@dataclass
class RunContext:
    """What a :attr:`Job.report` hook may use: the run directory, ``top`` and output."""

    path: str
    run_dir: str
    top: int
    writer: "lib._Writer"


@dataclass
class Job:
    """One category to chart: a counter and the ``(column, instance)`` pairs.

    ``chart_dir`` is the directory (relative to the run directory) of the
    all-instances chart: ``""`` for VMDK categories, ``devices`` for
    physical-disk devices (#53), so a counter both have (``Commands/sec``)
    cannot overwrite the other's chart. ``report`` is an optional hook called
    with the job's series before its charts are queued (the device text
    tables use it, so text and charts share one read); it returns ``False``
    when there is nothing to chart. A ``skip_empty`` job without samples is
    warned about and skipped instead of failing the run.
    """

    category: str
    pairs: List[Tuple[int, str]]
    kind: str = layout.KIND_VMDK
    chart_dir: str = ""
    report: Optional[Callable[["Job", dict, RunContext], bool]] = None
    skip_empty: bool = False

    @property
    def label(self) -> str:
        return f"{self.chart_dir}/{self.category}" if self.chart_dir else self.category

    @property
    def default_name(self) -> str:
        return "unknown_device" if self.kind == layout.KIND_DEVICE else "unknown_vmdk"


@dataclass
class Task:
    """One image to render, carrying only the plotted lines (#55).

    A task is plain, picklable data (no closure over the capture), so the
    bounded worker pool can send it to a ``spawn`` worker cheaply. ``rows``
    are the instances drawn (legend names and column ids) and ``values`` one
    sample sequence per row, aligned with ``timeline``. An ``instance`` task
    draws one row of one VMDK; otherwise it is the category chart.
    """

    label: str
    relative: str
    run_dir: str
    category: str
    rows: Sequence[lib.LatencyRow]
    timeline: Sequence
    values: Sequence[Sequence[float]]
    total: int = 0
    fmt: str = "png"
    figsize: Tuple[float, float] = (12.0, 6.0)
    instance: Optional[str] = None

    @property
    def name(self) -> str:  # the pool's job interface
        return self.label

    def run(self) -> str:
        """Draw the chart; a failed draw leaves no partial file (#57)."""
        target = os.path.join(self.run_dir, self.relative)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        try:
            if self.instance is None:
                from .category import _plot

                series = {row.column: SimpleNamespace(
                    data=OrderedDict(zip(self.timeline, values)))
                    for row, values in zip(self.rows, self.values)}
                _plot(target, self.category, self.rows, series, self.total, self.fmt,
                      self.figsize)
            else:
                _plot_instance(target, self.category, self.instance, self.timeline,
                               self.values[0], self.fmt, self.figsize)
        except BaseException:
            discard_outputs(target)
            raise
        return self.relative

    render = run


@dataclass
class Outcome:
    """What a task did: the relative path it wrote, or the error it raised."""

    label: str
    path: Optional[str] = None
    error: Optional[BaseException] = None


@dataclass
class FullRunResult:
    """Charts written (paths relative to the run directory) and failures."""

    charts: List[str] = field(default_factory=list)
    failures: FailureLog = field(default_factory=FailureLog)
    categories: int = 0
    workers: int = 1
    html: Optional[str] = None  # report.html, relative to the run directory (#75)

    @property
    def ok(self) -> bool:
        return not self.failures


def vmdk_jobs(path: str) -> List[Job]:
    """One job per VM VMDK counter (every category, whatever it measures)."""
    return [Job(counter, pairs) for counter, pairs in lib.vm_counter_columns(path) if pairs]


def device_jobs(path: str) -> List[Job]:
    """One job per latency/IOPS/throughput counter of the physical disk devices (#53)."""
    from .devices import device_jobs as jobs

    return jobs(path)


#: Where jobs come from: VM VMDK categories, then physical-disk devices (#53).
SOURCES: List[Callable[[str], List[Job]]] = [vmdk_jobs, device_jobs]


def collect_jobs(path: str, select: Optional[Callable[[Job], bool]] = None,
                 sources: Optional[Sequence[Callable[[str], List[Job]]]] = None) -> List[Job]:
    jobs = [job for source in (SOURCES if sources is None else sources)
            for job in source(path)]
    return [job for job in jobs if select is None or select(job)]


Executor = Callable[[Iterable[Task]], List[Outcome]]


def serial_executor(tasks: Iterable[Task]) -> List[Outcome]:
    """Run ``tasks`` in order, in-process; a raising task is an outcome, not an abort."""
    outcomes = []
    for task in tasks:
        try:
            outcomes.append(Outcome(task.label, path=task.run()))
        except Exception as error:  # noqa: BLE001 - one bad chart must not stop the run
            outcomes.append(Outcome(task.label, error=error))
    return outcomes


class _RenderError(RuntimeError):
    """A chart that failed in a pool worker (the worker sends back only text)."""


def pool_executor(workers: Optional[int] = None) -> Executor:
    """An executor that draws with the bounded ``spawn`` pool of :mod:`pool` (#55).

    ``workers`` as for :func:`pool.resolve_workers` (``$ESXTOP_CHART_WORKERS``,
    default ``min(4, CPUs)``, at most 16; 1 = in-process). Tasks are consumed
    lazily, so at most ``2 * workers`` payloads are alive at a time.
    """
    from .pool import render_charts, resolve_workers

    size = resolve_workers(workers)

    def run(tasks: Iterable[Task]) -> List[Outcome]:
        if size == 1:
            return serial_executor(tasks)
        result = render_charts(tasks, workers=size)
        run.workers = result.workers
        return ([Outcome(path, path=path) for path in result.rendered]
                + [Outcome(f.name, error=_RenderError(f.error)) for f in result.failures])

    run.workers = size
    return run


def _plot_instance(path: str, category: str, instance: str, timeline, values, fmt: str,
                   figsize: Tuple[float, float]) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from .visualizer import y_axis_label

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    axes.plot(list(timeline), [float("nan") if v is None else v for v in values])
    axes.set_title(f"{category}: {instance}")
    axes.set_xlabel("Timestamp")
    axes.set_ylabel(y_axis_label(counter=category))
    axes.grid(True)
    for label in axes.get_xticklabels():
        label.set_rotation(45)
    figure.tight_layout()
    figure.savefig(path, format=fmt, dpi=100)


def _unique(relative: str, taken: Dict[str, int]) -> str:
    """Never let two raw names that sanitise alike overwrite one chart."""
    if relative not in taken:
        taken[relative] = 1
        return relative
    base, ext = os.path.splitext(relative)
    taken[relative] += 1
    return f"{base}-{taken[relative]}{ext}"


def _job_tasks(job: Job, series, run_dir: str, top: int, lines: int, fmt: str,
               figsize: Tuple[float, float], collect=None) -> List[Task]:
    """The category chart plus the ``top`` per-instance charts for ``job``.

    Each task copies only the samples it plots, so the category's series can
    be released before its charts are drawn.
    """
    names = dict(job.pairs)
    rows = lib._rows(series, names, job.default_name)
    drawable = sorted((r for r in rows if r.average is not None),
                      key=lambda r: r.average, reverse=True)
    if not drawable:
        raise lib.DescribeError(f"no numeric samples for '{job.category}'; nothing to chart")

    timeline = list(series[drawable[0].column].timestamps())
    if collect is not None:  # the HTML report (#75) takes what it needs now
        collect(job, rows, timeline, series)
    taken: Dict[str, int] = {}
    chosen = drawable[:lines] if lines else drawable
    category_chart = os.path.join(job.chart_dir, layout.category_path(job.category, fmt))
    tasks = [Task(job.label, _unique(category_chart, taken), run_dir,
                  job.category, chosen, timeline, [series[r.column].values() for r in chosen],
                  total=len(drawable), fmt=fmt, figsize=figsize)]
    for row in drawable[:top if top else len(drawable)]:
        relative = _unique(layout.instance_path(row.name, job.category, fmt, job.kind), taken)
        tasks.append(Task(f"{job.category} [{row.name}]", relative, run_dir, job.category, [row],
                          timeline, [series[row.column].values()], fmt=fmt, figsize=figsize,
                          instance=row.name))
    return tasks


def render_full_run(path: str, run_dir: str, out: TextIO, err: Optional[TextIO] = None,
                    top: Optional[int] = None, lines: Optional[int] = None,
                    fmt: Optional[str] = None, size: Optional[str] = None,
                    width: Optional[float] = None, height: Optional[float] = None,
                    load: Optional[CaptureLoad] = None,
                    select: Optional[Callable[[Job], bool]] = None,
                    executor: Optional[Executor] = None,
                    workers: Optional[int] = None,
                    sources: Optional[Sequence[Callable[[str], List[Job]]]] = None,
                    charts: bool = True, color: bool = False,
                    html: Optional["HtmlOptions"] = None, html_only: bool = False,
                    ) -> FullRunResult:
    """Chart every category into ``run_dir``; never raises for one bad category.

    ``top`` is the per-instance chart count per category (as for the text
    files: ``$ESXTOP_REPORT_TOP``, default 20, 0 = every instance), ``lines``
    the instances drawn on a category chart (default 10, 0 = all). Charts are
    drawn by ``executor`` (default: the bounded worker pool with ``workers``),
    which is called once with a lazy stream of every category's tasks.
    ``sources`` replaces :data:`SOURCES`; with ``charts=False`` only the jobs'
    :attr:`Job.report` hooks run (the text of a ``--no-charts`` run).

    ``html`` (:class:`html_report.HtmlOptions`) also writes the interactive
    ``report.html`` (#75) from the same loads, jobs and filters; it needs
    plotly and fails before any work when that is missing. ``html_only`` skips
    the charts and the jobs' text hooks, so only that report is written.

    Raises:
        DescribeError: only for unusable input or options (no capture, bad
            ``--size``, bad worker count, plotly missing for ``html``);
            nothing is written then.
    """
    from .category import DEFAULT_LINES
    from .visualizer import resolve_figsize, resolve_output_format

    lib.check_input_file(path)
    top = lib.resolve_top(top)
    lines = DEFAULT_LINES if lines is None else lines
    try:
        image_format = resolve_output_format(fmt=fmt)
        figsize = resolve_figsize(size, width, height)
        executor = executor or pool_executor(workers)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error
    html_report = None
    if html is not None:
        from dataclasses import replace

        from .html_report import HtmlReport, HtmlReportError

        try:
            html_report = HtmlReport(path, replace(html, top=top, lines=lines))
        except HtmlReportError as error:
            raise lib.DescribeError(str(error)) from error
        if html_only:
            charts = False

    result = FullRunResult()
    jobs = collect_jobs(path, select, sources)
    if not charts and not html_report:
        jobs = [job for job in jobs if job.report is not None]
    result.categories = len(jobs)
    if not jobs:
        return result
    load = load or CaptureLoad(path)
    load.plan(column for job in jobs for column, _instance in job.pairs)
    writer = lib._Writer(out, err, color)
    context = RunContext(path, run_dir, top, writer)
    if charts:
        out.write(f"\nCharting {len(jobs)} categories...\n")

    def collect(job: Job, rows, timeline, series) -> None:
        if html_report is not None:
            html_report.add_category(job.category, job.kind, rows, timeline, series)

    def write_html() -> None:
        if html_report is None:
            return
        try:
            result.html = html_report.write(run_dir)
        except Exception as error:  # noqa: BLE001 - the PNG run is still good
            result.failures.record(HTML_LABEL, error)
            return
        size = os.path.getsize(os.path.join(run_dir, result.html))
        out.write(f"HTML report written: {result.html} ({size / 1e6:.1f} MB, "
                  f"{len(html_report.categories)} categories)\n")

    def tasks() -> Iterator[Task]:
        for job in jobs:
            columns = [column for column, _instance in job.pairs]
            batch: List[Task] = []
            try:
                try:
                    series = load.get(columns)
                except NoSamplesError as error:
                    if job.skip_empty:
                        writer.warn(f"Warning: no numeric samples for '{job.label}'; skipped.")
                        continue
                    raise lib.DescribeError(str(error)) from error
                if (job.report is not None and not html_only
                        and job.report(job, series, context) is False):
                    continue
                if charts or html_report:
                    batch = _job_tasks(job, series, run_dir, top, lines, image_format,
                                       figsize, collect=collect)
                    if not charts:
                        batch = []
            except Exception as error:  # noqa: BLE001 - log, skip, carry on (PM-3.11)
                result.failures.record(job.label, error)
                continue
            finally:
                series = None
                load.release(columns)
            yield from batch

    if not charts:
        for _task in tasks():
            pass
        write_html()
        if html_only and not os.path.isfile(os.path.join(run_dir, SUMMARY_INDEX)):
            pass  # a lone report.html; no index to refresh
        elif os.path.isdir(run_dir):
            from .summary_index import write_summary_index

            write_summary_index(run_dir, path)
            layout.write_index(run_dir, path)
        if result.failures and err is not None:
            err.write(result.failures.summary() + "\n")
        return result

    for outcome in executor(tasks()):
        if outcome.error is not None:
            result.failures.record(outcome.label, outcome.error,
                                   STAGE_RENDER if isinstance(outcome.error, _RenderError)
                                   else None)
        else:
            result.charts.append(outcome.path)
    result.workers = getattr(executor, "workers", 1)

    out.write(f"Charts written: {len(result.charts)} in {run_dir}\n")
    write_html()
    if result.charts or os.path.isdir(run_dir):
        from .summary_index import write_summary_index

        # index.md (#54) is rebuilt from the run directory, so it now links
        # the charts (VMDK and devices/) and the device tables too.
        write_summary_index(run_dir, path)
        files = layout.write_index(run_dir, path)
        out.write(f"Index updated ({len(files)} files)\n")
    if result.failures and err is not None:
        err.write(result.failures.summary() + "\n")
    return result


def coverage_notes(path: str, out: TextIO, err: Optional[TextIO] = None,
                   color: bool = False) -> None:
    """What the full run covers per counter family, and what the capture lacks.

    Header-only (no samples are read). The charts themselves come from
    :func:`render_full_run`, which already charts every VMDK category; this
    names the latency directions (#50), IOPS counters (#51) and throughput
    directions (#52) that are missing, so an absent family is reported rather
    than silently producing no chart.
    """
    from .iops import format_iops_coverage, iops_coverage
    from .throughput import _print_coverage, discover_throughput
    from .vmdk_latency import _missing_directions, latency_categories

    w = lib._Writer(out, err, color)
    w.line()
    w.line(w.bold("VMDK coverage (latency, IOPS, throughput)"))
    w.line("-" * 41)
    categories = latency_categories(path)
    if not categories:
        w.line("No Virtual Disk read/write latency counters "
               "(Average MilliSec/Read, Average MilliSec/Write) in this capture.")
    else:
        missing = _missing_directions(categories)
        w.line(f"Read/write latency: {len({(c.vm, c.vmdk) for c in categories})} "
               f"VMDK instances, {len(missing)} missing a direction.")
        if missing:
            w.warn("Missing latency counters (reported, not charted):")
            for item in missing:
                w.warn(f"  {item.instance or item.vm}: {item.counter}")
    for line in format_iops_coverage(iops_coverage(path)):
        w.line(line)
    _print_coverage(w, discover_throughput(path)[0])
