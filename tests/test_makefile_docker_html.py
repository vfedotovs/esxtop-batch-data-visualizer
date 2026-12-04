"""``make docker-html`` and ``make docker-serve`` (#94).

Both run the interactive report in the container, from a capture on the host.
``docker`` is the recording stub of ``tests/makefile_helpers.py``, so no daemon
is needed; the tests check how it is called and what reaches the terminal.
"""

import os
import shutil
import subprocess

import pytest

from tests.makefile_helpers import (
    DEFAULT_CSV_NAME,
    MAKEFILE,
    REPO_ROOT,
    STUB_REPORT_MARKER,
    Makefile,
    docker_invocations,
    docker_stub_dir,
    run_make,
    stub_env,
)

both_targets = pytest.mark.parametrize("target", ["docker-html", "docker-serve"])
IMAGE = "esxtop-analyzer:test"


@pytest.fixture
def checkout(tmp_path):
    """A directory with only the Makefile, so nothing is written to the repo."""
    path = tmp_path / "check out"
    path.mkdir()
    shutil.copy(str(MAKEFILE), str(path))
    return path


@pytest.fixture
def make(tmp_path, checkout, monkeypatch):
    """``make(target, VAR=value)`` -> the result and the docker command lines."""
    for name in ("CSV", "CSV_FILE", "REPORT_DIR", "PORT"):
        monkeypatch.delenv(name, raising=False)
    bin_dir, log = docker_stub_dir(tmp_path)
    env = stub_env(bin_dir, log)

    def run(target, **overrides):
        overrides["IMAGE"] = IMAGE
        result = run_make(target, cwd=checkout, overrides=overrides, env=env)
        return result, docker_invocations(log)

    return run


def capture(directory, name="capture.csv"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text('"(PDH-CSV 4.0) (UTC)(0)"\n', encoding="utf-8")
    return path


def container_run(result, invocations):
    """Options and command of the ``docker run`` that follows the build."""
    assert result.returncode == 0, result
    build, run = [i["argv"] for i in invocations]
    assert build == ["build", "-t", IMAGE, "."]
    assert run[:2] == ["run", "--rm"]
    image = run.index(IMAGE)
    return run[1:image], run[image + 1:]


def option(options, name):
    assert options.count(name) == 1, options
    return options[options.index(name) + 1]


def mounts(options):
    """``{container path: (host path, read only)}``; host paths are absolute."""
    found = {}
    for name, value in zip(options, options[1:]):
        if name == "--mount":
            fields = dict(f.partition("=")[::2] for f in value.split(","))
            assert fields["type"] == "bind"
            assert os.path.isabs(fields["source"]), value
            found[fields["target"]] = (os.path.realpath(fields["source"]), "readonly" in fields)
    return found


# --------------------------------------------------------------------------
# Both targets
# --------------------------------------------------------------------------

@both_targets
def test_target_is_phony_and_needs_no_host_venv(target):
    makefile = Makefile(MAKEFILE)

    assert target in makefile.phony
    assert makefile.rules[target].prereqs == []
    assert "$(PYTHON)" not in makefile.rules[target].recipe_text


@both_targets
def test_help_lists_the_target(target):
    result = run_make("help")

    assert result.returncode == 0, result
    assert "make %s CSV=<file>" % target in result.stdout


@both_targets
@pytest.mark.parametrize("name", [
    "capture.csv",
    "my host  capture.csv",
    "capture 10:30.csv",  # -v would split this one
])
def test_capture_is_mounted_read_only_under_its_own_name(make, tmp_path, target, name):
    csv = capture(tmp_path / "my captures", name)

    options, command = container_run(*make(target, CSV=str(csv)))

    in_container = "/data/" + name
    assert mounts(options)[in_container] == (os.path.realpath(str(csv)), True)
    assert command[:3] == ["esxtop-viz", target.split("-")[1], in_container]


@both_targets
def test_relative_capture_path(make, checkout, target):
    csv = capture(checkout / "my captures")

    options, _command = container_run(*make(target, CSV="my captures/capture.csv"))

    assert mounts(options)["/data/capture.csv"] == (os.path.realpath(str(csv)), True)


@both_targets
def test_default_capture(make, checkout, target):
    csv = capture(checkout, DEFAULT_CSV_NAME)

    options, _command = container_run(*make(target))

    assert mounts(options)["/data/" + DEFAULT_CSV_NAME] == (os.path.realpath(str(csv)), True)


@both_targets
def test_missing_capture_fails_before_docker_is_called(make, checkout, tmp_path, target):
    missing = tmp_path / "my captures" / "missing.csv"

    result, invocations = make(target, CSV=str(missing))

    assert result.returncode != 0
    assert "'%s' does not exist" % missing in result.stderr
    assert "make %s CSV=" % target in result.stderr
    assert invocations == []
    assert not (checkout / "report").exists()


@both_targets
def test_container_output_is_shown_and_no_terminal_is_required(make, tmp_path, target):
    result, invocations = make(target, CSV=str(capture(tmp_path)))
    options, _command = container_run(result, invocations)

    assert STUB_REPORT_MARKER in result.stdout
    assert not {"-t", "-it", "-ti", "--tty", "-d", "--detach"} & set(options)


# --------------------------------------------------------------------------
# docker-html
# --------------------------------------------------------------------------

@pytest.mark.parametrize("report_dir", [None, "my reports/new", "{tmp}/my reports/new"])
def test_html_creates_and_mounts_report_dir(make, checkout, tmp_path, report_dir):
    """Created on the host by make: the container must not create it as root."""
    overrides = {"CSV": str(capture(tmp_path))}
    if report_dir:
        report_dir = overrides["REPORT_DIR"] = report_dir.format(tmp=tmp_path)
    shown = report_dir or "report"

    result, invocations = make("docker-html", **overrides)
    options, command = container_run(result, invocations)

    on_host = checkout / shown  # an absolute path replaces the checkout
    assert on_host.is_dir()
    assert mounts(options)["/report"] == (os.path.realpath(str(on_host)), False)
    assert command == ["esxtop-viz", "html", "/data/capture.csv", "/report"]
    assert "Report: %s/report.html" % shown in result.stdout


def test_html_runs_as_the_host_user(make, tmp_path):
    options, _command = container_run(*make("docker-html", CSV=str(capture(tmp_path))))

    assert option(options, "--user") == "%d:%d" % (os.getuid(), os.getgid())


@pytest.mark.parametrize("path", ["report/report.html", "my reports/report.html"])
def test_git_ignores_the_report(path):
    if not (REPO_ROOT / ".git").exists() or not shutil.which("git"):
        pytest.skip("not a git checkout")

    ignored = subprocess.run(["git", "check-ignore", "-q", path], cwd=str(REPO_ROOT))

    assert ignored.returncode == 0


def test_docker_build_context_leaves_the_report_out():
    patterns = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()

    assert {"report/", "**/report.html"} <= set(patterns)


# --------------------------------------------------------------------------
# docker-serve
# --------------------------------------------------------------------------

@pytest.mark.parametrize("overrides, port", [({}, "8080"), ({"PORT": "9123"}, "9123")])
def test_serve_publishes_on_loopback_and_prints_the_host_url_first(
        make, tmp_path, overrides, port):
    result, invocations = make("docker-serve", CSV=str(capture(tmp_path)), **overrides)
    options, command = container_run(result, invocations)

    assert option(options, "-p") == "127.0.0.1:%s:5000" % port
    assert command[-4:] == ["--host", "0.0.0.0", "--port", "5000"]
    # The container prints a URL as well, but with its own port.
    url = result.stdout.index("http://localhost:%s" % port)
    assert url < result.stdout.index(STUB_REPORT_MARKER)


def test_serve_limits_and_init(make, tmp_path):
    """``--init``: else ``docker stop`` is ignored while the report is generated."""
    options, command = container_run(*make("docker-serve", CSV=str(capture(tmp_path))))

    assert option(options, "--memory") == "2g"
    assert option(options, "--pids-limit") == "256"
    assert "--init" in options
    assert list(mounts(options)) == ["/data/capture.csv"]  # nothing is written to the host
    assert command[3].startswith("/tmp/esxtop_output/")  # writable for the app user
