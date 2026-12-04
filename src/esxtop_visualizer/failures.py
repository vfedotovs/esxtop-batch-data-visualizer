"""Skip a failing category, keep going, and summarise failures (issue #57 / PM-3.11).

A full run must not abort on the first bad category, and it must not exit 0
after skipping one. This module is that behaviour:

* :class:`FailureLog` records each failure, formats the human-readable
  summary, and supplies the non-zero exit status.
* :func:`run_each` calls a function once per item, logs and skips on
  exception, and continues with the rest.
* :func:`render_category_batch` is the same loop around
  :func:`category.category_report`, and
  :func:`reverting_outputs` / :func:`discard_outputs` make sure a failed
  extract or render leaves no empty or partial chart behind.

The full-run command (#49 / PM-3.1) should use :class:`FailureLog` (and
:func:`discard_outputs`) in its extract/render loop; a bounded worker pool
(#55) can feed the same log. This module does not invent that command.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    Callable,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    TextIO,
    Tuple,
    TypeVar,
)

from .extractor import NoSamplesError

FAILED_EXIT_CODE = 1

STAGE_EXTRACT = "extract"
STAGE_RENDER = "render"
STAGE_UNKNOWN = "unknown"

T = TypeVar("T")
R = TypeVar("R")


@dataclass(frozen=True)
class Failure:
    """One skipped unit of work (a category, or one of its charts)."""

    label: str
    reason: str
    stage: Optional[str] = None


@dataclass
class FailureLog:
    """Failures collected over one run, for the summary and the exit status.

    ``record`` accepts either an exception or a ready-made reason string, so a
    caller with its own job/task model (#49) can use this log unchanged.
    """

    failures: List[Failure] = field(default_factory=list)

    def record(self, label: str, error, stage: Optional[str] = None) -> Failure:
        if stage is None and not isinstance(error, str):
            stage = classify_stage(error)
        reason = _reason(error)
        failure = Failure(label, reason, stage)
        self.failures.append(failure)
        return failure

    def __bool__(self) -> bool:
        return bool(self.failures)

    def __len__(self) -> int:
        return len(self.failures)

    def exit_code(self, failed: int = FAILED_EXIT_CODE, ok: int = 0) -> int:
        return failed if self.failures else ok

    def summary_lines(self, completed: Optional[int] = None) -> List[str]:
        n = len(self.failures)
        noun = "failure" if n == 1 else "failures"
        verb = "was" if n == 1 else "were"
        if completed is None:
            head = f"Failure summary: {n} {noun} {verb} skipped:"
        else:
            done = "category" if completed == 1 else "categories"
            head = f"Failure summary: {n} {noun} ({completed} {done} completed):"
        lines = [head]
        lines.extend(_format_failure(f) for f in self.failures)
        return lines

    def summary(self, completed: Optional[int] = None) -> str:
        return "\n".join(self.summary_lines(completed))


def _reason(error) -> str:
    if isinstance(error, str):
        return error
    return getattr(error, "message", "") or str(error) or type(error).__name__


def _format_failure(failure: Failure) -> str:
    stage = f" [{failure.stage}]" if failure.stage else ""
    return f"  - {failure.label}{stage}: {failure.reason}"


def classify_stage(error: BaseException) -> str:
    """``extract``, ``render``, or ``unknown``, from the exception that stopped work."""
    # Imported late so importing this module does not pull in matplotlib.
    from .category import UnknownCategoryError

    if isinstance(error, UnknownCategoryError):
        return STAGE_UNKNOWN
    if isinstance(error, NoSamplesError):
        return STAGE_EXTRACT
    message = _reason(error).lower()
    if any(needle in message for needle in (
            "nothing to chart", "no numeric samples",
            "no matching columns", "no samples")):
        return STAGE_EXTRACT
    return STAGE_RENDER


def format_skip(failure: Failure) -> str:
    """One-line log entry written as the failure happens."""
    stage = f" ({failure.stage})" if failure.stage else ""
    return f"Warning: skipped '{failure.label}'{stage}: {failure.reason}"


def write_summary(log: FailureLog, stream: TextIO,
                  completed: Optional[int] = None) -> None:
    """Write the human-readable summary when, and only when, something failed."""
    if log:
        stream.write(log.summary(completed) + "\n")


def discard_outputs(*paths: Optional[str]) -> None:
    """Unlink any of ``paths`` that exist, including empty or partial charts."""
    for path in paths:
        if not path:
            continue
        try:
            os.remove(path)
        except FileNotFoundError:
            continue


@contextmanager
def reverting_outputs(*paths: Optional[str]) -> Iterator[None]:
    """Unlink ``paths`` if the block raises, so a failed render leaves no file."""
    try:
        yield
    except Exception:
        discard_outputs(*paths)
        raise


@contextmanager
def no_new_files(directory: str) -> Iterator[None]:
    """If the block raises, remove files created under ``directory``.

    Used when the exact output path is not known up front (an unknown
    category never resolves a filename; a render may write a partial
    chart before raising). Existing files from earlier categories stay.
    """
    root = Path(directory)
    before = set(root.rglob("*")) if root.exists() else set()
    existed = root.exists()
    try:
        yield
    except Exception:
        if root.exists():
            for path in list(root.rglob("*")):
                if path.is_file() and path not in before:
                    discard_outputs(str(path))
            if not existed:
                _rm_empty_dirs(root)
        raise


def _rm_empty_dirs(root: Path) -> None:
    if not root.exists() or not root.is_dir():
        return
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir():
            try:
                path.rmdir()
            except OSError:
                pass
    try:
        root.rmdir()
    except OSError:
        pass


def run_each(items: Iterable[T], process: Callable[[T], R],
             log: Optional[FailureLog] = None, *,
             label: Callable[[T], str] = lambda item: str(item),
             stream: Optional[TextIO] = None,
             ) -> Tuple[List[R], FailureLog]:
    """Call ``process`` for each item; log, skip, and continue on failure.

    :exc:`KeyboardInterrupt` and :exc:`SystemExit` still abort the run.
    Everything else is recorded on ``log`` and skipped. When ``stream`` is
    given, each skip is logged immediately.
    """
    log = log or FailureLog()
    results: List[R] = []
    for item in items:
        name = label(item)
        try:
            results.append(process(item))
        except Exception as error:
            failure = log.record(name, error)
            if stream is not None:
                stream.write(format_skip(failure) + "\n")
    return results, log


def render_category_batch(path: str, categories: Optional[Sequence[str]],
                          out: TextIO, err: Optional[TextIO] = None,
                          output_dir: str = ".", **report_kwargs,
                          ) -> Tuple[list, FailureLog]:
    """Run :func:`category.category_report` for each name with skip-and-summarise.

    ``categories`` of ``None`` means every VM VMDK counter in the capture.
    An unknown name, a failed extract, or a failed render is logged and
    skipped; other categories still complete. No empty or partial chart is
    left behind for a failed name. The caller should exit with
    ``log.exit_code()``.
    """
    from .category import available_categories, category_report

    if categories is None:
        categories = available_categories(path)
    log = FailureLog()

    def process(name: str):
        with no_new_files(output_dir):
            return category_report(path, name, out, err, output_dir=output_dir,
                                   **report_kwargs)

    results, log = run_each(categories, process, log, stream=err)
    if err is not None:
        write_summary(log, err, completed=len(results))
    return results, log
