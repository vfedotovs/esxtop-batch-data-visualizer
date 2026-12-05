"""``make up`` and ``make down``: the upload site, and optionally a report server.

``docker`` is the recording stub of ``tests/makefile_helpers.py``, so no daemon
is needed; the tests check how Compose is called and what reaches the terminal.
"""

import shutil

import pytest

from tests.makefile_helpers import (
    COMPOSE_FILE,
    MAKEFILE,
    REPO_ROOT,
    docker_invocations,
    docker_stub_dir,
    run_make,
    stub_env,
)

UP = ["compose", "up", "-d", "--build", "--wait"]
REPORT_UP = ["compose", "-f", "docker-compose.report.yml", "up", "-d", "--build", "--wait"]


@pytest.fixture
def checkout(tmp_path):
    """A directory with only the Makefile, so nothing is written to the repo."""
    path = tmp_path / "check out"
    path.mkdir()
    shutil.copy(str(MAKEFILE), str(path))
    return path


@pytest.fixture
def make(tmp_path, checkout, monkeypatch):
    """``make(target, VAR=value)`` -> the result and the docker invocations."""
    for name in ("CSV", "CSV_FILE", "PORT", "COMPOSE"):
        monkeypatch.delenv(name, raising=False)
    bin_dir, log = docker_stub_dir(tmp_path)
    env = stub_env(bin_dir, log)

    def run(target, **overrides):
        result = run_make(target, cwd=checkout, overrides=overrides, env=env)
        return result, docker_invocations(log)

    return run


def capture(directory, name="capture.csv"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text('"(PDH-CSV 4.0) (UTC)(0)"\n', encoding="utf-8")
    return path


def test_up_starts_only_the_upload_site_and_waits_for_it(make):
    result, calls = make("up")

    assert result.returncode == 0, result
    assert [c["argv"] for c in calls] == [UP]
    assert "http://localhost:5000" in result.stdout
    assert "make down" in result.stdout


def test_the_default_capture_of_other_targets_starts_no_report(make, checkout):
    # CSV_FILE (and so the default CSV) is set, but CSV itself was not given.
    capture(checkout, "esxtop_batch_data.csv")
    result, calls = make("up", CSV_FILE="esxtop_batch_data.csv")

    assert result.returncode == 0, result
    assert [c["argv"] for c in calls] == [UP]


def test_up_with_a_capture_also_serves_its_report(make, checkout):
    path = capture(checkout / "my captures", "host 10:30.csv")
    result, calls = make("up", CSV="my captures/host 10:30.csv", PORT="9090")

    assert result.returncode == 0, result
    assert [c["argv"] for c in calls] == [UP, REPORT_UP]
    # Compose resolves a relative bind source against the compose file, not the
    # caller's directory, so the target hands it an absolute path.
    assert calls[1]["env"]["ESXTOP_CSV"] == str(path)
    assert "http://localhost:9090" in result.stdout


def test_a_missing_capture_fails_before_anything_starts(make, checkout):
    result, calls = make("up", CSV=str(checkout / "missing.csv"))

    assert result.returncode != 0
    assert calls == []
    assert "does not exist" in result.stderr


def test_down_stops_both_compose_projects(make):
    result, calls = make("down")

    assert result.returncode == 0, result
    assert [c["argv"] for c in calls] == [
        ["compose", "down"],
        ["compose", "-f", "docker-compose.report.yml", "down"],
    ]


def test_up_and_down_are_phony_and_in_the_help():
    phony = [line for line in MAKEFILE.read_text(encoding="utf-8").splitlines()
             if line.startswith(".PHONY:")]
    assert len(phony) == 1
    assert {"up", "down"} <= set(phony[0].split()[1:])

    help_text = run_make("help", cwd=REPO_ROOT).stdout
    assert "make up" in help_text and "make down" in help_text


def test_upload_site_health_check_polls_every_second_while_starting():
    # `make up` waits for "healthy"; without this the first probe of a
    # compose-defined health check comes only after the default 5 s.
    assert "start_interval: 1s" in COMPOSE_FILE.read_text(encoding="utf-8")
