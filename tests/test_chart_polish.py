"""CLI and Makefile coverage for chart polish (issue #46 / D16)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from esxtop_visualizer.cli import main

from tests.makefile_helpers import MAKEFILE, README, REPO_ROOT

os.environ.setdefault("MPLBACKEND", "Agg")

FIXTURE = REPO_ROOT / "tests" / "fixtures" / "quickstart.csv"


def _write_data(tmp_path):
    data_file = tmp_path / "col_10.data"
    data_file.write_text(
        "11/01/2026 10:00:00: 10.0\n"
        "11/01/2026 10:00:05: 10.25\n"
        "11/01/2026 10:00:10: 10.5\n"
        "11/01/2026 10:00:15: 10.75\n"
    )
    data_file.with_suffix(".meta").write_text("VM0:scsi0:0 - Average MilliSec/Write\n")
    return data_file


def test_visualize_data_cli_writes_svg_and_png(tmp_path):
    pytest.importorskip("matplotlib")
    data_file = _write_data(tmp_path)
    script = REPO_ROOT / "scripts" / "visualize_data.py"
    env = dict(os.environ, MPLBACKEND="Agg", PYTHONPATH=str(REPO_ROOT / "src"))

    png = tmp_path / "out.png"
    svg = tmp_path / "out.svg"
    png_run = subprocess.run(
        [sys.executable, str(script), str(data_file), "-o", str(png),
         "--size", "8x4", "--no-show"],
        capture_output=True, text=True, env=env,
    )
    svg_run = subprocess.run(
        [sys.executable, str(script), str(data_file), "-o", str(svg),
         "--format", "svg", "--width", "8", "--height", "4", "--no-show"],
        capture_output=True, text=True, env=env,
    )

    assert png_run.returncode == 0, png_run.stderr
    assert svg_run.returncode == 0, svg_run.stderr
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    svg_text = svg.read_text(encoding="utf-8")
    assert "<svg" in svg_text
    assert "Average MilliSec/Write" in svg_text
    assert "Timestamp" in svg_text


def test_visualize_data_cli_rejects_bad_size(tmp_path):
    data_file = _write_data(tmp_path)
    script = REPO_ROOT / "scripts" / "visualize_data.py"
    env = dict(os.environ, MPLBACKEND="Agg", PYTHONPATH=str(REPO_ROOT / "src"))
    run = subprocess.run(
        [sys.executable, str(script), str(data_file), "-o", str(tmp_path / "x.png"),
         "--size", "wide", "--no-show"],
        capture_output=True, text=True, env=env,
    )
    assert run.returncode == 1
    assert "WIDTHxHEIGHT" in run.stderr


def test_esxtop_viz_chart_format_and_size(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    monkeypatch.setenv("MPLBACKEND", "Agg")

    rc = main([
        "chart", str(FIXTURE), "10",
        "-o", str(tmp_path),
        "--format", "svg",
        "--size", "8x4",
    ])

    assert rc == 0
    svg = tmp_path / "esxtop_col_10.svg"
    assert not (tmp_path / "esxtop_col_10.png").exists()
    text = svg.read_text(encoding="utf-8")
    assert "<svg" in text
    assert "Average MilliSec/Write" in text
    assert "Timestamp" in text
    assert "Max 10.75" in text or "Max" in text


def test_makefile_and_readme_document_format_size_and_reference_lines():
    makefile = MAKEFILE.read_text(encoding="utf-8")
    readme = README.read_text(encoding="utf-8")

    assert "FORMAT ?= png" in makefile
    assert "WIDTH ?= 12" in makefile
    assert "HEIGHT ?= 6" in makefile
    assert "OUTPUT ?= esxtop_col_$(COL_ID).$(FORMAT)" in makefile
    assert "REFLINES ?= 1" in makefile
    assert "--format $(FORMAT)" in makefile
    assert "--output $(OUTPUT)" in makefile
    assert "--width $(WIDTH)" in makefile
    assert "--height $(HEIGHT)" in makefile
    assert "--size $(SIZE)" in makefile
    assert "--no-reference-lines" in makefile

    # Existing Quick Start lines the smoke test already pins must stay.
    assert "make plot DATA_FILE=esxtop_batch_data_col_51446.data" in readme
    assert "make plot-save CSV_FILE=esxtop_batch_data.csv COL_ID=51446" in readme
    assert "FORMAT=svg" in readme
    assert "--format svg" in readme
    assert "--size 12x6" in readme
    assert "--no-reference-lines" in readme
    assert "REFLINES=0" in readme
    assert "Average MilliSec/Write (ms)" in readme


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_make_plot_save_can_request_svg(tmp_path):
    pytest.importorskip("matplotlib")
    workdir = tmp_path / "checkout"
    workdir.mkdir()
    shutil.copy2(MAKEFILE, workdir / "Makefile")
    shutil.copytree(REPO_ROOT / "src", workdir / "src")
    shutil.copytree(REPO_ROOT / "scripts", workdir / "scripts")
    data_file = _write_data(workdir)

    env = os.environ.copy()
    env["MPLBACKEND"] = "Agg"
    saved = subprocess.run(
        [
            "make", "-o", "venv",
            "PYTHON=%s" % sys.executable,
            "plot-save",
            "DATA_FILE=%s" % data_file.name,
            "COL_ID=10",
            "FORMAT=svg",
            "OUTPUT=chart.svg",
            "SIZE=8x4",
        ],
        cwd=workdir, env=env, text=True, capture_output=True, timeout=120,
    )
    assert saved.returncode == 0, (
        "make plot-save FORMAT=svg failed:\nstdout:\n%s\nstderr:\n%s"
        % (saved.stdout, saved.stderr)
    )
    svg = workdir / "chart.svg"
    assert svg.is_file(), (
        "expected chart.svg, directory contains: %s\nstdout:\n%s"
        % (sorted(p.name for p in workdir.iterdir()), saved.stdout)
    )
    text = svg.read_text(encoding="utf-8")
    assert "<svg" in text
    assert "Average MilliSec/Write" in text
