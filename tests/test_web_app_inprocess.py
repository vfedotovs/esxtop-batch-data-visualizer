"""The web app runs the describe library in-process: no bash, no os.chdir."""

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"
sys.path.insert(0, str(REPO))

import app as web_app  # noqa: E402

from tests.describe_fixtures import synthetic_capture  # noqa: E402


@pytest.fixture
def no_shell(monkeypatch):
    """Fail the test if the app spawns a process or changes directory."""
    def forbidden(*args, **kwargs):
        raise AssertionError(f"unexpected call: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(os, "chdir", forbidden)
    monkeypatch.setenv("PATH", "")  # no bash, awk or python3 to find


def test_app_source_has_no_subprocess_or_chdir():
    source = (REPO / "app.py").read_text()
    assert "import subprocess" not in source
    assert "os.chdir(" not in source
    assert ".sh" not in source


@pytest.mark.parametrize("analysis_type", ["describe", "describe-pdisk", "both"])
def test_run_analysis_in_process(tmp_path, no_shell, analysis_type):
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=6)

    result = web_app.run_analysis(str(csv_path), analysis_type, str(tmp_path))

    assert result["success"] is True, result["errors"]
    assert result["errors"] == []
    assert "\x1b[" not in result["output"]
    if analysis_type != "describe-pdisk":
        assert "VMDK ANALYSIS (Virtual Disk)" in result["output"]
        assert "ESXTOP BATCH MODE SUMMARY" in result["output"]
    if analysis_type != "describe":
        assert "PHYSICAL DISK ANALYSIS" in result["output"]
        assert "report/Average_Driver_MilliSec_Read.txt" in result["files"]
    else:
        assert "report/Average_MilliSec_Write.txt" in result["files"]
    assert "report/index.txt" in result["files"]
    assert not list(tmp_path.rglob("col_*"))


def test_run_analysis_reports_each_failure(tmp_path, no_shell):
    result = web_app.run_analysis(str(FIXTURE), "both", str(tmp_path))

    assert result["success"] is False
    assert len(result["errors"]) == 1
    assert "Average Driver MilliSec/Write" in result["errors"][0]
    assert "VMDK ANALYSIS" in result["output"]


def test_concurrent_analyses_stay_in_their_own_directories(tmp_path, no_shell):
    captures = {}
    for name, vms in (("a", 1), ("b", 2)):
        directory = tmp_path / name
        directory.mkdir()
        captures[name] = (synthetic_capture(directory / "c.csv", vms=vms, rows=200), directory)
    results = {}

    def work(name):
        csv_path, directory = captures[name]
        results[name] = web_app.run_analysis(str(csv_path), "both", str(directory))

    threads = [threading.Thread(target=work, args=(name,)) for name in captures]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results["a"]["success"] and results["b"]["success"]
    a_vms = {p.name for p in (tmp_path / "a" / "report").iterdir() if p.is_dir()}
    b_vms = {p.name for p in (tmp_path / "b" / "report").iterdir() if p.is_dir()}
    assert a_vms == {"VM0", "devices"} and b_vms == {"VM0", "VM1", "devices"}
    for name in ("a", "b"):
        assert results[name]["files"] == sorted(
            str(p.relative_to(tmp_path / name))
            for p in (tmp_path / name / "report").rglob("*.txt"))


def test_upload_route_end_to_end(tmp_path, no_shell, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "OUTPUT_FOLDER", str(tmp_path))
    client = web_app.app.test_client()

    with open(FIXTURE, "rb") as handle:
        response = client.post("/upload", data={"file": (handle, "capture.csv"),
                                                "analysis_type": "describe"},
                               content_type="multipart/form-data")

    body = response.get_json()
    assert response.status_code == 200
    assert body["success"] is True, body["errors"]
    assert "Average MilliSec/Write" in body["output"]
    assert "report/VM0/scsi0_0/Average_MilliSec_Write.txt" in body["files"]
    download = client.get(
        f"/download/{body['output_dir']}/report/VM0/scsi0_0/Average_MilliSec_Write.txt")
    assert download.status_code == 200
    assert download.data.startswith(b"Category: Average MilliSec/Write\nInstance: VM0:scsi0:0\n")
