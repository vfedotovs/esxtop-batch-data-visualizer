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
from typing import (Callable, Dict, Iterable, Iterator, List, Optional, Sequence, TextIO,
                    Tuple)

from . import describe as lib
from . import report as layout
from .extractor import NoSamplesError
from .failures import STAGE_RENDER, FailureLog, discard_outputs
from .load import CaptureLoad


@dataclass
class Job:
    """One category to chart: a counter and the ``(column, instance)`` pairs."""

    category: str
    pairs: List[Tuple[int, str]]
    kind: str = layout.KIND_VMDK

    @property
    def label(self) -> str:
        return self.category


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

    @property
    def ok(self) -> bool:
        return not self.failures


def vmdk_jobs(path: str) -> List[Job]:
    """One job per VM VMDK counter (every category, whatever it measures)."""
    return [Job(counter, pairs) for counter, pairs in lib.vm_counter_columns(path) if pairs]


#: Where jobs come from; append a source to chart more kinds of instance (#53).
SOURCES: List[Callable[[str], List[Job]]] = [vmdk_jobs]


def collect_jobs(path: str, select: Optional[Callable[[Job], bool]] = None) -> List[Job]:
    jobs = [job for source in SOURCES for job in source(path)]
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
               figsize: Tuple[float, float]) -> List[Task]:
    """The category chart plus the ``top`` per-instance charts for ``job``.

    Each task copies only the samples it plots, so the category's series can
    be released before its charts are drawn.
    """
    names = dict(job.pairs)
    rows = lib._rows(series, names, "unknown_vmdk")
    drawable = sorted((r for r in rows if r.average is not None),
                      key=lambda r: r.average, reverse=True)
    if not drawable:
        raise lib.DescribeError(f"no numeric samples for '{job.category}'; nothing to chart")

    timeline = list(series[drawable[0].column].timestamps())
    taken: Dict[str, int] = {}
    chosen = drawable[:lines] if lines else drawable
    tasks = [Task(job.label, _unique(layout.category_path(job.category, fmt), taken), run_dir,
                  job.category, chosen, timeline, [series[r.column].values() for r in chosen],
                  total=len(drawable), fmt=fmt, figsize=figsize)]
    for row in drawable[:top if top else len(drawable)]:
        relative = _unique(layout.instance_path(row.name, job.category, fmt, job.kind), taken)
        tasks.append(Task(f"{job.label} [{row.name}]", relative, run_dir, job.category, [row],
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
                    ) -> FullRunResult:
    """Chart every category into ``run_dir``; never raises for one bad category.

    ``top`` is the per-instance chart count per category (as for the text
    files: ``$ESXTOP_REPORT_TOP``, default 20, 0 = every instance), ``lines``
    the instances drawn on a category chart (default 10, 0 = all). Charts are
    drawn by ``executor`` (default: the bounded worker pool with ``workers``),
    which is called once with a lazy stream of every category's tasks.

    Raises:
        DescribeError: only for unusable input or options (no capture, bad
            ``--size``, bad worker count); nothing is written then.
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

    result = FullRunResult()
    jobs = collect_jobs(path, select)
    result.categories = len(jobs)
    if not jobs:
        return result
    load = load or CaptureLoad(path)
    load.plan(column for job in jobs for column, _instance in job.pairs)
    out.write(f"\nCharting {len(jobs)} categories...\n")

    def tasks() -> Iterator[Task]:
        for job in jobs:
            columns = [column for column, _instance in job.pairs]
            try:
                try:
                    series = load.get(columns)
                except NoSamplesError as error:
                    raise lib.DescribeError(str(error)) from error
                batch = _job_tasks(job, series, run_dir, top, lines, image_format, figsize)
            except Exception as error:  # noqa: BLE001 - log, skip, carry on (PM-3.11)
                result.failures.record(job.label, error)
                continue
            finally:
                series = None
                load.release(columns)
            yield from batch

    for outcome in executor(tasks()):
        if outcome.error is not None:
            result.failures.record(outcome.label, outcome.error,
                                   STAGE_RENDER if isinstance(outcome.error, _RenderError)
                                   else None)
        else:
            result.charts.append(outcome.path)
    result.workers = getattr(executor, "workers", 1)

    out.write(f"Charts written: {len(result.charts)} in {run_dir}\n")
    if result.charts:
        files = layout.write_index(run_dir, path)
        out.write(f"Index updated ({len(files)} files)\n")
    if result.failures and err is not None:
        err.write(result.failures.summary() + "\n")
    return result
