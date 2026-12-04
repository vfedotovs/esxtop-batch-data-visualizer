"""Smoke tests for the Makefile / README Quick Start workflow.

The documented Quick Start was broken in three ways:

* ``make extract`` wrote ``col_<id>.data`` (the extractor default) while
  ``make plot`` / ``make plot-save`` read ``<csv>_col_<id>.data``.
* ``make find-column`` passed ``--limit 10``, so matches past the first ten
  columns were silently dropped.
* ``find-column``, ``extract``, and ``plot`` depend on the phony ``venv``
  target, and ``uv venv`` failed if ``.venv`` already existed, so the
  documented ``make venv`` then ``make find-column`` sequence failed.

These tests lock the Makefile contract to the README commands and, when GNU
make is installed, run the Quick Start flow against a committed fixture CSV.
The fixture's first ``scsi.*Write`` column sits at index 10, which the old
limit would have missed. The interactive ``make plot`` / ``make describe``
steps are represented by ``plot-save`` (non-interactive PNG output). The
test is skipped if ``make`` is not on PATH.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
MAKEFILE = REPO_ROOT / "Makefile"
README = REPO_ROOT / "README.md"
FIXTURE_CSV = Path(__file__).resolve().parent / "fixtures" / "quickstart.csv"

# First scsi.*Write column in tests/fixtures/quickstart.csv. Index 10 is past
# the old `find-column --limit 10` window (columns 0-9).
FIXTURE_WRITE_COL = 10
SEARCH_PATTERN = "scsi.*Write"
DEFAULT_CSV_NAME = "esxtop_batch_data.csv"


def _recipe_for(target):
    """Return the tab-stripped recipe lines of a top-level Makefile target."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    recipe = []
    in_target = False
    prefix = target + ":"
    for line in lines:
        if line.startswith(prefix):
            in_target = True
            continue
        if in_target:
            if line.startswith("\t"):
                recipe.append(line[1:])
            elif line.strip() == "" or line.startswith("#"):
                continue
            else:
                break
    return recipe


def test_quickstart_fixture_is_present_with_write_column_past_limit():
    assert FIXTURE_CSV.is_file(), (
        "expected committed fixture at %s" % FIXTURE_CSV
    )
    header = FIXTURE_CSV.read_text(encoding="utf-8").splitlines()[0]
    columns = header.split(",")
    assert len(columns) > FIXTURE_WRITE_COL
    assert re.search(SEARCH_PATTERN, columns[FIXTURE_WRITE_COL]), (
        "fixture column %d must match %r so the smoke test can prove "
        "find-column searches past the first 10 columns; got %r"
        % (FIXTURE_WRITE_COL, SEARCH_PATTERN, columns[FIXTURE_WRITE_COL])
    )
    for index, col in enumerate(columns[:FIXTURE_WRITE_COL]):
        assert not re.search(SEARCH_PATTERN, col), (
            "columns 0-%d must not match %r, but column %d did: %r"
            % (FIXTURE_WRITE_COL - 1, SEARCH_PATTERN, index, col)
        )


def test_makefile_extract_writes_the_plot_data_file():
    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert "DATA_FILE = $(basename $(CSV_FILE))_col_$(COL_ID).data" in makefile
    recipe = "\n".join(_recipe_for("extract"))
    assert "extract_column.py $(CSV_FILE) $(COL_ID) $(DATA_FILE)" in recipe, (
        "make extract must pass $(DATA_FILE) so plot can read the same file:\n%s"
        % recipe
    )


def test_makefile_find_column_searches_all_columns():
    recipe = "\n".join(_recipe_for("find-column"))
    assert "find_column_idx.py" in recipe
    assert "--limit" not in recipe, (
        "make find-column must search every column, not a --limit window:\n%s"
        % recipe
    )


def test_makefile_venv_recipe_is_idempotent():
    """A second make venv (or extract after venv) must not rerun bare uv venv."""
    recipe = "\n".join(_recipe_for("venv"))
    assert "uv venv" in recipe
    assert "uv venv --clear" not in recipe
    # Recreating the venv only when the interpreter is missing keeps
    # find-column / extract / plot from failing on an existing .venv.
    assert "[ ! -x" in recipe or "[ ! -x \"$(PYTHON)\" ]" in recipe, (
        "make venv must skip uv venv when $(PYTHON) already exists:\n%s"
        % recipe
    )


def test_readme_quick_start_matches_makefile_contract():
    readme = README.read_text(encoding="utf-8")
    makefile = MAKEFILE.read_text(encoding="utf-8")

    assert "make extract CSV_FILE=esxtop_batch_data.csv COL_ID=51446" in readme
    assert "make plot DATA_FILE=esxtop_batch_data_col_51446.data" in readme
    assert "make plot-save CSV_FILE=esxtop_batch_data.csv COL_ID=51446" in readme

    assert "DATA_FILE = $(basename $(CSV_FILE))_col_$(COL_ID).data" in makefile
    help_recipe = "\n".join(_recipe_for("help"))
    assert "make extract CSV_FILE=esxtop_batch_data.csv COL_ID=51446" in help_recipe
    assert "make plot DATA_FILE=esxtop_batch_data_col_51446.data" in help_recipe


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_makefile_quickstart_flow_on_fixture(tmp_path):
    """Run the README/Makefile Quick Start commands on the committed fixture."""
    workdir = tmp_path / "checkout"
    workdir.mkdir()
    shutil.copy2(MAKEFILE, workdir / "Makefile")
    shutil.copytree(REPO_ROOT / "src", workdir / "src")
    shutil.copytree(REPO_ROOT / "scripts", workdir / "scripts")
    shutil.copy2(FIXTURE_CSV, workdir / DEFAULT_CSV_NAME)

    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"

    def run_make(*args):
        cmd = [
            "make",
            "-o",
            "venv",
            "PYTHON=%s" % sys.executable,
            *args,
        ]
        result = subprocess.run(
            cmd,
            cwd=workdir,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
        return result

    found = run_make(
        "find-column",
        "CSV_FILE=%s" % DEFAULT_CSV_NAME,
        "SEARCH_PATTERN=%s" % SEARCH_PATTERN,
    )
    assert found.returncode == 0, (
        "make find-column failed:\nstdout:\n%s\nstderr:\n%s"
        % (found.stdout, found.stderr)
    )
    matched_ids = []
    for line in (found.stdout + "\n" + found.stderr).splitlines():
        if re.search(SEARCH_PATTERN, line):
            match = re.search(r"Column (\d+) RAW", line)
            if match:
                matched_ids.append(int(match.group(1)))
    assert FIXTURE_WRITE_COL in matched_ids, (
        "find-column did not report fixture column %d (matches: %s):\n%s"
        % (FIXTURE_WRITE_COL, matched_ids, found.stdout)
    )

    col_id = str(FIXTURE_WRITE_COL)
    data_file = "%s_col_%s.data" % (Path(DEFAULT_CSV_NAME).stem, col_id)

    extracted = run_make(
        "extract",
        "CSV_FILE=%s" % DEFAULT_CSV_NAME,
        "COL_ID=%s" % col_id,
    )
    assert extracted.returncode == 0, (
        "make extract failed:\nstdout:\n%s\nstderr:\n%s"
        % (extracted.stdout, extracted.stderr)
    )
    data_path = workdir / data_file
    assert data_path.is_file(), (
        "make extract did not write %s (the name make plot reads). "
        "Directory contains: %s\nstdout:\n%s"
        % (data_file, sorted(p.name for p in workdir.iterdir()), extracted.stdout)
    )
    data_text = data_path.read_text(encoding="utf-8")
    data_lines = [line for line in data_text.splitlines() if line.strip()]
    assert len(data_lines) == 4, (
        "expected 4 extracted samples, got %d:\n%s" % (len(data_lines), data_text)
    )
    # The fixture must not be written only under the old extractor default name
    # without also writing DATA_FILE. A leftover col_<id>.data is harmless if
    # DATA_FILE exists; plot must be able to read DATA_FILE either way.
    assert "11/01/2026" in data_text

    saved = run_make(
        "plot-save",
        "CSV_FILE=%s" % DEFAULT_CSV_NAME,
        "COL_ID=%s" % col_id,
        "SCALE=1.0",
    )
    assert saved.returncode == 0, (
        "make plot-save failed:\nstdout:\n%s\nstderr:\n%s"
        % (saved.stdout, saved.stderr)
    )
    png_path = workdir / ("esxtop_col_%s.png" % col_id)
    assert png_path.is_file(), (
        "make plot-save did not write %s. Directory contains: %s\nstdout:\n%s"
        % (png_path.name, sorted(p.name for p in workdir.iterdir()), saved.stdout)
    )
    assert png_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # README also invokes plot with an explicit DATA_FILE= override (the
    # interactive target). Exercise the same filename contract via plot-save
    # so the test stays headless.
    saved_by_name = run_make(
        "plot-save",
        "DATA_FILE=%s" % data_file,
        "COL_ID=%s" % col_id,
        "SCALE=1.0",
    )
    assert saved_by_name.returncode == 0, (
        "make plot-save DATA_FILE=%s failed:\nstdout:\n%s\nstderr:\n%s"
        % (data_file, saved_by_name.stdout, saved_by_name.stderr)
    )

@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_makefile_quickstart_venv_then_find_column(tmp_path):
    """README order: make venv, make venv again, then make find-column.

    The flow test uses ``make -o venv`` so it can inject PYTHON=. This test
    exercises the real venv prerequisite: a second setup must succeed, and
    find-column must not fail just because .venv already exists.
    """
    workdir = tmp_path / "checkout"
    workdir.mkdir()
    shutil.copy2(MAKEFILE, workdir / "Makefile")
    shutil.copytree(REPO_ROOT / "src", workdir / "src")
    shutil.copytree(REPO_ROOT / "scripts", workdir / "scripts")
    shutil.copy2(FIXTURE_CSV, workdir / DEFAULT_CSV_NAME)
    # Bare venv is enough: find-column only needs the stdlib plus src/.
    (workdir / "requirements.txt").write_text("", encoding="utf-8")

    def run_make(*args):
        result = subprocess.run(
            ["make", *args],
            cwd=workdir,
            text=True,
            capture_output=True,
            timeout=120,
        )
        return result

    first = run_make("venv")
    assert first.returncode == 0, (
        "first make venv failed:\nstdout:\n%s\nstderr:\n%s"
        % (first.stdout, first.stderr)
    )
    python_path = workdir / ".venv" / "bin" / "python3"
    assert python_path.is_file(), "make venv did not create %s" % python_path

    second = run_make("venv")
    assert second.returncode == 0, (
        "second make venv failed (must be idempotent):\nstdout:\n%s\nstderr:\n%s"
        % (second.stdout, second.stderr)
    )

    found = run_make(
        "find-column",
        "CSV_FILE=%s" % DEFAULT_CSV_NAME,
        "SEARCH_PATTERN=%s" % SEARCH_PATTERN,
    )
    assert found.returncode == 0, (
        "make find-column after make venv failed:\nstdout:\n%s\nstderr:\n%s"
        % (found.stdout, found.stderr)
    )
    combined = found.stdout + "\n" + found.stderr
    assert "Using existing virtual environment" in combined, (
        "find-column should reuse the existing venv, not recreate it:\n%s"
        % combined
    )
    matched_ids = []
    for line in combined.splitlines():
        if re.search(SEARCH_PATTERN, line):
            match = re.search(r"Column (\d+) RAW", line)
            if match:
                matched_ids.append(int(match.group(1)))
    assert FIXTURE_WRITE_COL in matched_ids, (
        "find-column did not report fixture column %d (matches: %s):\n%s"
        % (FIXTURE_WRITE_COL, matched_ids, found.stdout)
    )
