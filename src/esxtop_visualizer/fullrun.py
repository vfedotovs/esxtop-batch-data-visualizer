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
* ``executor`` - ``(tasks) -> [Outcome]``; the default runs tasks one after
  another, a bounded pool (#55) is a drop-in replacement.
* :class:`FailureLog` - the failure summary (#57).
* :attr:`Job.stage_label`, :attr:`Job.kind` - which table/layout a job uses.
"""

import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, TextIO, Tuple

from . import describe as lib
from . import report as layout
from .extractor import NoSamplesError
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
    """One unit of work for the executor (one image to render)."""

    label: str
    run: Callable[[], str]


@dataclass
class Outcome:
    """What a task did: the relative path it wrote, or the error it raised."""

    label: str
    path: Optional[str] = None
    error: Optional[BaseException] = None


@dataclass
class Failure:
    label: str
    reason: str


@dataclass
class FailureLog:
    """Failures collected over one run, for the summary and the exit status."""

    failures: List[Failure] = field(default_factory=list)

    def record(self, label: str, error) -> None:
        reason = getattr(error, "message", "") or str(error) or type(error).__name__
        self.failures.append(Failure(label, reason))

    def __bool__(self) -> bool:
        return bool(self.failures)

    def summary_lines(self) -> List[str]:
        lines = [f"{len(self.failures)} chart(s) failed and were skipped:"]
        lines.extend(f"  {f.label}: {f.reason}" for f in self.failures)
        return lines


@dataclass
class FullRunResult:
    """Charts written (paths relative to the run directory) and failures."""

    charts: List[str] = field(default_factory=list)
    failures: FailureLog = field(default_factory=FailureLog)
    categories: int = 0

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


def serial_executor(tasks: Sequence[Task]) -> List[Outcome]:
    """Run ``tasks`` in order; a raising task is an outcome, not an abort."""
    outcomes = []
    for task in tasks:
        try:
            outcomes.append(Outcome(task.label, path=task.run()))
        except Exception as error:  # noqa: BLE001 - one bad chart must not stop the run
            outcomes.append(Outcome(task.label, error=error))
    return outcomes


def _plot_instance(path: str, category: str, instance: str, series, fmt: str,
                   figsize: Tuple[float, float]) -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from .visualizer import y_axis_label

    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    data = series.data
    axes.plot(list(data.keys()),
              [float("nan") if v is None else v for v in data.values()])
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
    """The category chart plus the ``top`` per-instance charts for ``job``."""
    from .category import _plot

    names = dict(job.pairs)
    rows = lib._rows(series, names, "unknown_vmdk")
    drawable = sorted((r for r in rows if r.average is not None),
                      key=lambda r: r.average, reverse=True)
    if not drawable:
        raise lib.DescribeError(f"no numeric samples for '{job.category}'; nothing to chart")

    def write(relative: str, draw: Callable[[str], None]) -> Callable[[], str]:
        def run() -> str:
            target = os.path.join(run_dir, relative)
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            draw(target)
            return relative
        return run

    taken: Dict[str, int] = {}
    chosen = drawable[:lines] if lines else drawable
    relative = _unique(layout.category_path(job.category, fmt), taken)
    tasks = [Task(job.label, write(relative, lambda target, chosen=chosen: _plot(
        target, job.category, chosen, series, len(drawable), fmt, figsize)))]
    for row in drawable[:top if top else len(drawable)]:
        relative = _unique(layout.instance_path(row.name, job.category, fmt, job.kind), taken)
        tasks.append(Task(f"{job.label} [{row.name}]", write(
            relative, lambda target, row=row: _plot_instance(
                target, job.category, row.name, series[row.column], fmt, figsize))))
    return tasks


def render_full_run(path: str, run_dir: str, out: TextIO, err: Optional[TextIO] = None,
                    top: Optional[int] = None, lines: Optional[int] = None,
                    fmt: Optional[str] = None, size: Optional[str] = None,
                    width: Optional[float] = None, height: Optional[float] = None,
                    load: Optional[CaptureLoad] = None,
                    select: Optional[Callable[[Job], bool]] = None,
                    executor: Callable[[Sequence[Task]], List[Outcome]] = serial_executor,
                    ) -> FullRunResult:
    """Chart every category into ``run_dir``; never raises for one bad category.

    ``top`` is the per-instance chart count per category (as for the text
    files: ``$ESXTOP_REPORT_TOP``, default 20, 0 = every instance), ``lines``
    the instances drawn on a category chart (default 10, 0 = all).

    Raises:
        DescribeError: only for unusable input or options (no capture, bad
            ``--size``); nothing is written then.
    """
    from .category import DEFAULT_LINES
    from .visualizer import resolve_figsize, resolve_output_format

    lib.check_input_file(path)
    top = lib.resolve_top(top)
    lines = DEFAULT_LINES if lines is None else lines
    try:
        image_format = resolve_output_format(fmt=fmt)
        figsize = resolve_figsize(size, width, height)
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

    for job in jobs:
        columns = [column for column, _instance in job.pairs]
        try:
            try:
                series = load.get(columns)
            except NoSamplesError as error:
                raise lib.DescribeError(str(error)) from error
            tasks = _job_tasks(job, series, run_dir, top, lines, image_format, figsize)
        except Exception as error:  # noqa: BLE001 - log, skip, carry on (PM-3.11)
            result.failures.record(job.label, error)
            continue
        finally:
            load.release(columns)
        for outcome in executor(tasks):
            if outcome.error is not None:
                result.failures.record(outcome.label, outcome.error)
            else:
                result.charts.append(outcome.path)

    out.write(f"Charts written: {len(result.charts)} in {run_dir}\n")
    if result.charts:
        files = layout.write_index(run_dir, path)
        out.write(f"Index updated ({len(files)} files)\n")
    if result.failures and err is not None:
        err.write("\n".join(result.failures.summary_lines()) + "\n")
    return result
