"""Bounded worker pool for chart rendering (#55)."""

import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from esxtop_visualizer import pool
from esxtop_visualizer.cli import main
from esxtop_visualizer.describe import LatencyRow
from esxtop_visualizer.pool import ChartJob, JobFailure, render_charts, resolve_workers
from tests.describe_fixtures import synthetic_capture

PNG = b"\x89PNG\r\n\x1a\n"


def _job(tmp_path, name="Average MilliSec/Write", cls=ChartJob):
    start = datetime(2026, 11, 1, 10, 0, 0)
    timeline = [start + timedelta(seconds=i) for i in range(20)]
    rows = [LatencyRow(3, "VM0:scsi0:0", 20, 1.0, 2.0, 3.0)]
    values = [[float(i) if i != 4 else float("nan") for i in range(20)]]
    safe = name.replace("/", "_")
    return cls(name=name, path=str(tmp_path / f"{safe}.png"), counter=name, rows=rows,
               timeline=timeline, values=values, total=1)


@dataclass
class Raising(ChartJob):
    def render(self):
        raise RuntimeError("boom")


@dataclass
class Dying(ChartJob):
    def render(self):
        os._exit(13)


@dataclass
class Sleeping(ChartJob):
    def render(self):
        time.sleep(0.5)
        open(self.path, "wb").close()
        return self.path


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(pool.WORKERS_ENV, raising=False)


def test_default_workers_are_bounded():
    assert 1 <= resolve_workers() <= pool.DEFAULT_WORKERS


def test_configured_workers_are_capped_at_the_hard_limit():
    assert resolve_workers(1000) == pool.MAX_WORKERS


def test_workers_never_exceed_the_job_count():
    assert resolve_workers(8, jobs=3) == 3
    assert resolve_workers(8, jobs=0) == 1


def test_env_sets_the_pool_size_and_an_argument_wins(monkeypatch):
    monkeypatch.setenv(pool.WORKERS_ENV, "3")
    assert resolve_workers() == 3
    assert resolve_workers(2) == 2


@pytest.mark.parametrize("bad", ["zero", "0", "-2", "1.5"])
def test_invalid_env_is_rejected(monkeypatch, bad):
    monkeypatch.setenv(pool.WORKERS_ENV, bad)
    with pytest.raises(ValueError, match=pool.WORKERS_ENV if not bad.lstrip("-").isdigit()
                       else "1 or more"):
        resolve_workers()


def test_invalid_argument_is_rejected():
    with pytest.raises(ValueError, match="1 or more"):
        resolve_workers(0)


def test_no_jobs_spawns_nothing():
    assert render_charts([], workers=4).ok


def test_serial_mode_draws_in_process(tmp_path):
    result = render_charts([_job(tmp_path)], workers=1)
    assert result.ok and result.workers == 1
    assert open(result.rendered[0], "rb").read(8) == PNG


def test_pool_draws_every_chart(tmp_path):
    jobs = [_job(tmp_path, f"Counter {i}") for i in range(6)]
    result = render_charts(jobs, workers=2)
    assert result.ok and result.workers == 2
    assert sorted(result.rendered) == sorted(j.path for j in jobs)
    assert all(open(p, "rb").read(8) == PNG for p in result.rendered)


def test_one_failing_chart_does_not_stop_the_others(tmp_path):
    jobs = [_job(tmp_path, "A"), _job(tmp_path, "B", Raising), _job(tmp_path, "C"),
            _job(tmp_path, "D")]
    result = render_charts(jobs, workers=2)
    assert [f.name for f in result.failures] == ["B"]
    assert "RuntimeError: boom" in result.failures[0].error
    assert len(result.rendered) == 3


def test_failure_in_serial_mode_is_isolated_too(tmp_path):
    result = render_charts([_job(tmp_path, "B", Raising), _job(tmp_path, "A")], workers=1)
    assert [f.name for f in result.failures] == ["B"] and len(result.rendered) == 1


def test_a_dying_worker_is_reported_and_the_pool_recovers(tmp_path):
    jobs = [_job(tmp_path, "A"), _job(tmp_path, "X", Dying)]
    jobs += [_job(tmp_path, f"Z{i}") for i in range(4)]
    result = render_charts(jobs, workers=2)
    assert "X" in {f.name for f in result.failures}
    assert len(result.rendered) + len(result.failures) == len(jobs)
    assert len(result.rendered) >= 1


def test_a_pool_that_keeps_dying_still_ends(tmp_path):
    jobs = [_job(tmp_path, f"X{i}", Dying) for i in range(8)]
    result = render_charts(jobs, workers=2)
    assert not result.rendered
    assert sorted(f.name for f in result.failures) == sorted(j.name for j in jobs)


def test_prepared_failures_pass_through(tmp_path):
    result = render_charts([JobFailure("bad", "no samples"), _job(tmp_path, "A"),
                            _job(tmp_path, "B")], workers=2)
    assert [f.name for f in result.failures] == ["bad"] and len(result.rendered) == 2


def test_jobs_are_consumed_lazily_with_a_bounded_number_in_flight(tmp_path):
    workers = 2
    limit = workers * pool.IN_FLIGHT_PER_WORKER
    seen = []

    def gen():
        for i in range(14):
            # Jobs handed out so far, less those already drawn, is what is in flight.
            drawn = len([n for n in os.listdir(tmp_path) if n.endswith(".png")])
            seen.append(i - drawn)
            yield _job(tmp_path, f"L{i}", Sleeping)

    result = render_charts(gen(), workers=workers)
    assert result.ok and len(result.rendered) == 14
    assert max(seen) <= limit


def test_pool_is_faster_than_serial_on_sleepy_jobs(tmp_path):
    jobs = lambda: [_job(tmp_path, f"S{i}", Sleeping) for i in range(8)]  # noqa: E731
    start = time.monotonic()
    render_charts(jobs(), workers=1)
    serial = time.monotonic() - start
    start = time.monotonic()
    render_charts(jobs(), workers=4)
    parallel = time.monotonic() - start
    assert serial >= 4.0
    assert parallel < serial


def test_category_jobs_cover_every_category_and_match_category_files(tmp_path):
    capture = synthetic_capture(tmp_path / "c.csv", vms=2, rows=30)
    out = tmp_path / "out"
    result = pool.render_category_charts(str(capture), str(out), workers=2)
    assert result.ok
    assert len(result.rendered) == 7  # one per VMDK counter in the fixture
    assert sorted(os.listdir(out)) == sorted(os.path.basename(p) for p in result.rendered)


def test_category_jobs_respect_a_category_filter(tmp_path):
    capture = synthetic_capture(tmp_path / "c.csv", vms=2, rows=30)
    result = pool.render_category_charts(
        str(capture), str(tmp_path / "o"), workers=1, categories=["average millisec/write"])
    assert len(result.rendered) == 1


def test_cli_charts_exit_codes_and_workers(tmp_path, capsys):
    capture = synthetic_capture(tmp_path / "c.csv", vms=1, rows=20)
    out = tmp_path / "o"
    assert main(["charts", str(capture), "-o", str(out), "--workers", "2",
                 "--lines", "2"]) == 0
    text = capsys.readouterr().out
    assert "7 charts written" in text and "2 workers" in text and "0 failed" in text
    assert main(["charts", str(capture), "-o", str(out), "--workers", "0"]) == 1
    assert "1 or more" in capsys.readouterr().err


def test_cli_charts_missing_file_fails_cleanly(tmp_path, capsys):
    assert main(["charts", str(tmp_path / "nope.csv"), "-o", str(tmp_path)]) != 0
