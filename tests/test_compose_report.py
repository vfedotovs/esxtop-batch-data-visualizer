"""docker-compose.report.yml serves the HTML report of one capture (#95).

Most checks read the file as text, so they need neither Docker nor a YAML
parser. Those that ask ``docker compose config`` need the CLI, but no daemon,
and are skipped without it.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORT_FILE = REPO_ROOT / "docker-compose.report.yml"
MAIN_FILE = REPO_ROOT / "docker-compose.yml"


def _lines(path=REPORT_FILE):
    """The lines of a compose file, without comments and blank lines."""
    lines = [re.sub(r"(^|\s)#.*", "", line).rstrip()
             for line in path.read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line]


def _block(key, path=REPORT_FILE):
    """The stripped lines nested under the only ``key:`` line."""
    lines = _lines(path)
    (start,) = [i for i, line in enumerate(lines) if line.strip() == key + ":"]
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for line in lines[start + 1:]:
        if len(line) - len(line.lstrip()) <= indent:
            break
        block.append(line.strip())
    return block


def _value(key, path=REPORT_FILE):
    """The value of the only ``key: value`` line."""
    (value,) = [line.strip()[len(key) + 1:].strip() for line in _lines(path)
                if line.strip().startswith(key + ": ")]
    return value


def test_service_and_project_name():
    assert _lines().count("  esxtop-report:") == 1
    # A project of its own: `down` must not remove the upload UI, whose
    # project is named after the directory.
    assert "name: esxtop-report" in _lines()
    assert not any(line.startswith("name:") for line in _lines(MAIN_FILE))


def test_runs_serve_on_the_port_of_the_image_healthcheck():
    command = [line[2:].strip('"') for line in _block("command")]
    assert command[:3] == ["esxtop-viz", "serve", "/data/capture.csv"]
    # The app user can write below this directory only.
    assert command[3].startswith("/tmp/esxtop_output/")
    assert command[4:] == ["--host", "0.0.0.0", "--port", "5000"]


def test_published_on_loopback_only():
    assert _block("ports") == ['- "127.0.0.1:${ESXTOP_REPORT_PORT:-8080}:5000"']


def test_capture_is_a_required_read_only_bind_mount():
    mount = _block("volumes")
    assert mount[0] == "- type: bind"
    assert re.match(r"source: \$\{ESXTOP_CSV:\?.+\}$", mount[1])
    # create_host_path: a mistyped path is an error, not a new directory.
    assert mount[2:] == ["target: /data/capture.csv", "read_only: true",
                         "bind:", "create_host_path: false"]


def test_same_limits_as_the_upload_ui():
    for key in ("mem_limit", "pids_limit"):
        assert _value(key) == _value(key, MAIN_FILE)


def test_stops_while_the_report_is_written_and_never_restarts():
    assert _value("init") == "true"
    assert not any(line.strip().startswith("restart:") for line in _lines())


def test_upload_ui_needs_no_capture():
    assert "ESXTOP_CSV" not in MAIN_FILE.read_text(encoding="utf-8")


def _compose_config(path, **variables):
    """``docker compose config`` on ``path``, with only these ESXTOP_ variables."""
    if not shutil.which("docker"):
        pytest.skip("docker is not installed")
    version = subprocess.run(["docker", "compose", "version"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if version.returncode != 0:
        pytest.skip("the docker compose plugin is not installed")
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("ESXTOP_", "COMPOSE_"))}
    env.update(variables)
    return subprocess.run(["docker", "compose", "-f", str(path), "config"],
                          cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True)


def test_compose_accepts_the_file_with_a_capture():
    result = _compose_config(REPORT_FILE, ESXTOP_CSV="/captures/one.csv",
                             ESXTOP_REPORT_PORT="18080")
    assert result.returncode == 0, result.stderr
    assert "/captures/one.csv" in result.stdout
    assert "18080" in result.stdout


@pytest.mark.parametrize("variables", [{}, {"ESXTOP_CSV": ""}], ids=["unset", "empty"])
def test_compose_names_the_missing_variable(variables):
    result = _compose_config(REPORT_FILE, **variables)
    assert result.returncode != 0
    assert "ESXTOP_CSV=/path/to/capture.csv" in result.stderr


def test_compose_accepts_the_main_file_without_a_capture():
    result = _compose_config(MAIN_FILE)
    assert result.returncode == 0, result.stderr
