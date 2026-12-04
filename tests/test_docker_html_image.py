"""The Docker image can run ``esxtop-viz html`` (#91).

Static checks on Dockerfile and requirements.txt, so no Docker daemon is needed:

* the image installs requirements.txt, which must pin plotly (the optional
  ``[html]`` extra) and its transitive dependency narwhals;
* ``esxtop-viz`` must be on ``PATH`` and executable, and not symlinked, because
  the script finds the repo root from ``$0``;
* the default mode must stay the upload UI.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
DOCKERFILE = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")


def _final_stage():
    """Instructions of the last build stage, as ``(NAME, arguments)`` pairs."""
    text = re.sub(r"^\s*#.*\n", "", DOCKERFILE, flags=re.MULTILINE)
    text = re.sub(r"\\\n\s*", "", text)
    instructions = [tuple(line.split(None, 1)) for line in text.splitlines() if line.strip()]
    last_from = max(i for i, (name, _) in enumerate(instructions) if name == "FROM")
    return instructions[last_from:]


def _arguments(name):
    return [args for instruction, args in _final_stage() if instruction == name]


def _final_path():
    """``PATH`` entries in the final stage, with the base image's as ``$PATH``."""
    path = "$PATH"
    for args in _arguments("ENV"):
        match = re.search(r'(?:^|\s)PATH="?([^"\s]+)"?', args)
        if match:
            path = match.group(1).replace("$PATH", path)
    return path.split(":")


@pytest.mark.parametrize("package", ["plotly", "narwhals"])
def test_requirements_pin_html_report_dependencies(package):
    pins = re.findall(r"^%s==\d+(?:\.\d+)+$" % package, REQUIREMENTS, flags=re.MULTILINE)
    assert len(pins) == 1


def test_requirements_refresh_command_includes_plotly():
    command = re.search(r"pip install -q (.+?) && pip freeze", REQUIREMENTS)
    assert command and "plotly" in command.group(1).split()


def test_esxtop_viz_directory_is_on_path():
    path = _final_path()
    assert "/app/scripts" in path
    # python3 must resolve to the venv that holds the pinned packages.
    assert path[0] == "/opt/venv/bin"
    assert ("WORKDIR", "/app") in _final_stage()
    assert ("COPY", "scripts/ scripts/") in _final_stage()
    assert ("COPY", "src/ src/") in _final_stage()


def test_esxtop_viz_is_made_executable_and_not_symlinked():
    runs = _arguments("RUN")
    assert any("chmod +x" in run and "scripts/esxtop-viz" in run for run in runs)
    assert not any(re.search(r"\bln\b", run) for run in runs)


@pytest.mark.skipif(os.name == "nt", reason="bash script")
def test_esxtop_viz_runs_by_name_from_another_directory(tmp_path):
    env = {key: value for key, value in os.environ.items()
           if key not in ("PYTHONPATH", "VIRTUAL_ENV")}
    # scripts/ goes before any installed `esxtop-viz` so that the script is
    # what runs; it has no python3, so that still comes from this interpreter.
    env["PATH"] = os.pathsep.join(
        [str(REPO_ROOT / "scripts"), str(Path(sys.executable).parent), env["PATH"]])
    result = subprocess.run(["bash", "-c", "esxtop-viz html --help"], cwd=str(tmp_path), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True)
    assert result.returncode == 0, result.stderr
    assert "usage: esxtop-viz html" in result.stdout


def test_default_mode_is_still_the_upload_ui():
    (command,) = _arguments("CMD")
    command = json.loads(command)
    assert command[0] == "gunicorn"
    assert command[-1] == "app:app"
    assert "0.0.0.0:5000" in command
    assert _arguments("ENTRYPOINT") == []
    assert _arguments("USER") == ["esxtop"]
    assert _arguments("EXPOSE") == ["5000"]
    (healthcheck,) = _arguments("HEALTHCHECK")
    assert "http://localhost:5000/health" in healthcheck
