"""
A bounded worker pool for rendering many charts (issue #55, PM-3.9).

A full run draws one chart per category (and, later, per device). Drawing is
CPU-bound matplotlib work, so doing it serially makes a many-category capture
slower than it needs to be, while an unbounded fan-out can exhaust memory (each
worker imports matplotlib) or pids. This module sits between the two:

* **Bounded.** The pool size is ``workers`` if given, else
  ``$ESXTOP_CHART_WORKERS``, else ``min(DEFAULT_WORKERS, cpu count)``. It is
  clamped to :data:`MAX_WORKERS` and to the number of jobs, so it can never be
  one process per category. ``1`` renders in-process, with no pool at all.
* **Lean.** Jobs are taken lazily from an iterable and at most
  ``2 * workers`` are in flight, so the parent holds at most that many job
  payloads, never a payload per category. A payload carries only the plotted
  lines (a timeline and the chosen columns' values), not the whole capture
  table, so sending it to a worker is cheap.
* **Failure-isolated.** An exception in one job is recorded as a
  :class:`JobFailure` and the others go on. If a worker process dies outright
  (killed, out of memory) the pool is rebuilt up to :data:`MAX_POOL_RESTARTS`
  times; the jobs that were in flight are reported failed, and what is left is
  failed rather than waited on once the restarts are used up, so a run always
  ends. The failures are plain data, ready for a run-level failure summary.

Workers are started with ``spawn``, not ``fork``: a forked child shares the
parent's pages copy-on-write, but refcounting dirties them, so the parent's
loaded capture would be duplicated in every worker.
"""

import multiprocessing
import os
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, Union

from . import describe as lib
from .load import CaptureLoad
from .report import safe_component

WORKERS_ENV = "ESXTOP_CHART_WORKERS"
#: Pool size when nothing is configured: enough to use a few cores, few enough
#: that the matplotlib import in each worker stays a small, fixed memory cost.
DEFAULT_WORKERS = 4
#: Upper bound on any configured pool size.
MAX_WORKERS = 16
#: Jobs in flight per worker (one running, one queued behind it).
IN_FLIGHT_PER_WORKER = 2
#: Times a pool that lost a worker process is rebuilt before the rest fail.
MAX_POOL_RESTARTS = 3


@dataclass
class ChartJob:
    """One chart to draw, with everything the worker needs and nothing more.

    ``rows`` are the plotted instances (legend names and column ids);
    ``values`` holds one sequence per row, aligned with ``timeline``
    (NaN = missing sample). ``total`` is how many instances the category has,
    for the "top N of M" title suffix.
    """

    name: str
    path: str
    counter: str
    rows: Sequence[lib.LatencyRow]
    timeline: Sequence
    values: Sequence[Sequence[float]]
    total: int
    fmt: str = "png"
    figsize: Tuple[float, float] = (12.0, 6.0)

    def render(self) -> str:
        """Draw the chart to :attr:`path` (in a worker, or in-process)."""
        from .category import _plot

        series = {row.column: SimpleNamespace(data=OrderedDict(zip(self.timeline, vals)))
                  for row, vals in zip(self.rows, self.values)}
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        _plot(self.path, self.counter, self.rows, series, self.total, self.fmt, self.figsize)
        return self.path


@dataclass
class JobFailure:
    """A job that did not produce its chart, and why."""

    name: str
    error: str


@dataclass
class PoolResult:
    """Outcome of :func:`render_charts`, in submission order."""

    rendered: List[str] = field(default_factory=list)
    failures: List[JobFailure] = field(default_factory=list)
    workers: int = 1

    @property
    def ok(self) -> bool:
        return not self.failures


def resolve_workers(workers: Optional[int] = None, jobs: Optional[int] = None) -> int:
    """The pool size: ``workers``, else ``$ESXTOP_CHART_WORKERS``, else a default.

    The result is at least 1 and at most :data:`MAX_WORKERS`, and no more than
    ``jobs`` when that is known.

    Raises:
        ValueError: a configured value that is not a whole number, or is
            below 1.
    """
    if workers is None:
        text = os.environ.get(WORKERS_ENV, "").strip()
        if text:
            try:
                workers = int(text)
            except ValueError:
                raise ValueError(f"{WORKERS_ENV} must be a whole number, got {text!r}")
    if workers is None:
        workers = min(DEFAULT_WORKERS, os.cpu_count() or 1)
    if workers < 1:
        raise ValueError(f"the number of chart workers must be 1 or more, got {workers}")
    workers = min(workers, MAX_WORKERS)
    if jobs is not None:
        workers = min(workers, max(jobs, 1))
    return workers


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


def _render_safely(job: ChartJob) -> Union[str, JobFailure]:
    """Run one job and turn any exception into a :class:`JobFailure`."""
    try:
        return job.render()
    except Exception as error:  # noqa: BLE001 - one chart must not stop the run
        return JobFailure(job.name, _describe(error))


def _shutdown(pool: ProcessPoolExecutor, wait_: bool) -> None:
    try:
        pool.shutdown(wait=wait_, cancel_futures=True)
    except TypeError:  # Python 3.8 has no cancel_futures
        pool.shutdown(wait=wait_)


def _make_pool(workers: int) -> ProcessPoolExecutor:
    return ProcessPoolExecutor(max_workers=workers,
                               mp_context=multiprocessing.get_context("spawn"))


def render_charts(jobs: Iterable[Union[ChartJob, JobFailure]],
                  workers: Optional[int] = None) -> PoolResult:
    """Draw every job with a bounded pool; never raises for a failed chart.

    ``jobs`` may be a generator: it is consumed lazily, a few jobs ahead of the
    workers. An item that is already a :class:`JobFailure` (a category that
    could not be prepared) is passed through to the result.

    Args:
        workers: pool size; see :func:`resolve_workers`. With one worker, or
            one job, nothing is spawned and the charts are drawn in-process.

    Raises:
        ValueError: ``workers`` (or the environment) is not a valid size.
    """
    size = resolve_workers(workers)
    result = PoolResult(workers=size)
    source: Iterator = iter(jobs)

    def record(outcome: Union[str, JobFailure]) -> None:
        if isinstance(outcome, JobFailure):
            result.failures.append(outcome)
        else:
            result.rendered.append(outcome)

    if size == 1:
        for job in source:
            record(job if isinstance(job, JobFailure) else _render_safely(job))
        return result

    # The pool is created on the first real job, so a run with nothing to draw
    # (or one job) spawns nothing; with one job it runs in-process.
    first = None
    for job in source:
        if isinstance(job, JobFailure):
            record(job)
            continue
        first = job
        break
    if first is None:
        return result
    peeked = next(source, None)
    if peeked is None:
        record(_render_safely(first))
        result.workers = 1
        return result

    def chained() -> Iterator:
        yield first
        yield peeked
        yield from source

    _run_pool(chained(), size, result, record)
    return result


def _run_pool(source: Iterator, size: int, result: PoolResult, record) -> None:
    limit = size * IN_FLIGHT_PER_WORKER
    pool = _make_pool(size)
    restarts = 0
    pending: Dict = {}  # future -> job name
    exhausted = False
    try:
        while True:
            while not exhausted and len(pending) < limit:
                job = next(source, None)
                if job is None:
                    exhausted = True
                elif isinstance(job, JobFailure):
                    record(job)
                else:
                    try:
                        pending[pool.submit(_render_safely, job)] = job.name
                    except BrokenProcessPool:
                        pool, restarts = _restart(pool, size, restarts, result, record,
                                                  pending, job.name, source)
            if not pending:
                break
            done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
            broken = False
            for future in done:
                name = pending.pop(future)
                try:
                    record(future.result())
                except BrokenProcessPool:
                    record(JobFailure(name, "worker process died while drawing this chart"))
                    broken = True
                except Exception as error:  # noqa: BLE001
                    record(JobFailure(name, _describe(error)))
            if broken:
                pool, restarts = _restart(pool, size, restarts, result, record,
                                          pending, None, source)
                if restarts > MAX_POOL_RESTARTS:
                    exhausted = True
                    break
    finally:
        _shutdown(pool, True)


def _restart(pool, size, restarts, result, record, pending, extra_name, source):
    """Replace a broken pool; fail what was in flight, and the rest once spent."""
    _shutdown(pool, False)
    for future, name in list(pending.items()):
        pending.pop(future)
        record(JobFailure(name, "worker process died while drawing this chart"))
    if extra_name is not None:
        record(JobFailure(extra_name, "worker process died while drawing this chart"))
    restarts += 1
    if restarts > MAX_POOL_RESTARTS:
        for job in source:
            name = job.name
            record(JobFailure(name, "not drawn: the worker pool kept losing its processes"))
        return pool, restarts
    return _make_pool(size), restarts


def category_jobs(path: str, output_dir: str, categories: Optional[Sequence[str]] = None,
                  lines: Optional[int] = None, fmt: Optional[str] = None,
                  size: Optional[str] = None, width: Optional[float] = None,
                  height: Optional[float] = None,
                  load: Optional[CaptureLoad] = None) -> Iterator[Union[ChartJob, JobFailure]]:
    """Lazily prepare one :class:`ChartJob` per category of ``path``.

    The capture is read through one shared :class:`CaptureLoad`; each category's
    series are reduced to the plotted lines before the next category is read,
    so only a few small payloads are alive at a time. A category that cannot be
    prepared (no samples, a load error) comes out as a :class:`JobFailure`.
    Bad options (``lines``, ``fmt``, ``size``) raise
    :class:`describe.DescribeError` when the first item is requested.
    """
    from .category import DEFAULT_LINES
    from .visualizer import resolve_figsize, resolve_output_format

    lines = DEFAULT_LINES if lines is None else lines
    if lines < 0:
        raise lib.DescribeError("the number of chart lines must be 0 or more")
    try:
        image_format = resolve_output_format(None, fmt)
        figsize = resolve_figsize(size=size, width=width, height=height)
    except ValueError as error:
        raise lib.DescribeError(str(error)) from error
    lib.check_input_file(path)
    capture = load or CaptureLoad(path)
    available = lib.vm_counter_columns(path)
    if categories is not None:
        wanted = {c.lower() for c in categories}
        available = [(c, p) for c, p in available if c.lower() in wanted]

    for counter, pairs in available:
        try:
            columns = [column for column, _instance in pairs]
            series = capture.get(columns)
            rows = lib._rows(series, dict(pairs), "unknown_vmdk")
            drawable = sorted((r for r in rows if r.average is not None),
                              key=lambda r: r.average, reverse=True)
            if not drawable:
                yield JobFailure(counter, f"no numeric samples for '{counter}'")
                continue
            chosen = drawable[:lines] if lines else drawable
            first = series[chosen[0].column]
            yield ChartJob(
                name=counter,
                path=os.path.join(output_dir, safe_component(counter) + "." + image_format),
                counter=counter, rows=chosen, timeline=list(first.timestamps()),
                values=[series[r.column].values() for r in chosen],
                total=len(drawable), fmt=image_format, figsize=figsize)
        except Exception as error:  # noqa: BLE001 - one category must not stop the run
            yield JobFailure(counter, _describe(error))
        finally:
            series = rows = drawable = chosen = first = None


def render_category_charts(path: str, output_dir: str, workers: Optional[int] = None,
                           **options) -> PoolResult:
    """Chart every VM VMDK category of ``path`` into ``output_dir``, in parallel.

    ``options`` are those of :func:`category_jobs` (``categories``, ``lines``,
    ``fmt``, ``size``, ``width``, ``height``, ``load``).
    """
    return render_charts(category_jobs(path, output_dir, **options), workers=workers)
