"""The web app writes the same per-run layout as the CLI (issue #40).

An upload's output directory holds the uploaded CSV and a ``report/`` run
directory. The upload response lists the results as paths inside the output
directory, and ``/download`` serves those nested paths. The reports run
in-process (``esxtop_visualizer.describe``), so no bash is needed.
"""

import io
import sys
from pathlib import Path

import pytest

pytest.importorskip("flask")

from tests.conftest import write_csv  # noqa: E402

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT))

import app as web_app  # noqa: E402

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "OUTPUT_FOLDER", str(tmp_path / "out"))
    web_app.app.config["TESTING"] = True
    return web_app.app.test_client()


@pytest.fixture
def upload_csv(tmp_path):
    tails = []
    for vm in range(3):
        for instance in ["vm%d" % vm, "vm%d:scsi0:0" % vm]:
            tails += ["Virtual Disk(%s)\\%s" % (instance, c)
                      for c in ("Average MilliSec/Read", "Average MilliSec/Write")]
    tails += ["Physical Disk SCSI Device(naa.60050001)\\Average Driver MilliSec/%s" % d
              for d in ("Read", "Write")]
    return write_csv(tmp_path / "capture.csv", tails).read_bytes()


def upload(client, data, analysis_type="both"):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(data), "capture.csv"),
              "analysis_type": analysis_type},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    return response.get_json()


def test_upload_writes_a_run_directory_and_no_column_files(client, tmp_path, upload_csv):
    result = upload(client, upload_csv)
    assert result["success"], result["errors"]

    output = tmp_path / "out" / result["output_dir"]
    on_disk = sorted(p.name for p in output.iterdir())
    assert on_disk == ["capture.csv", "report"]
    assert not list(output.rglob("col_*"))
    assert not list(output.rglob("*_col_ids"))

    report = output / "report"
    assert (report / "Average_MilliSec_Write.txt").is_file()
    assert (report / "vm1" / "scsi0_0" / "Average_MilliSec_Write.txt").is_file()
    assert (report / "vm1" / "rollup" / "Average_MilliSec_Write.txt").is_file()
    assert (report / "devices" / "naa.60050001" /
            "Average_Driver_MilliSec_Read.txt").is_file()


def test_upload_lists_results_as_paths_inside_the_output_dir(client, upload_csv):
    result = upload(client, upload_csv)
    files = result["files"]

    assert files == sorted(files)
    assert "report/Average_MilliSec_Write.txt" in files
    assert "report/vm1/scsi0_0/Average_MilliSec_Write.txt" in files
    assert "report/devices/naa.60050001/Average_Driver_MilliSec_Read.txt" in files
    assert all(f.startswith("report/") and f.endswith((".txt", ".png")) for f in files)


def test_every_listed_result_downloads(client, upload_csv):
    result = upload(client, upload_csv)
    assert result["files"]
    for relative in result["files"]:
        response = client.get("/download/%s/%s" % (result["output_dir"], relative))
        assert response.status_code == 200, relative
        assert response.data.startswith((b"Category: ", b"esxtop-visualizer run"))


def test_describe_only_upload_has_no_device_results(client, upload_csv):
    result = upload(client, upload_csv, analysis_type="describe")
    assert result["success"], result["errors"]
    assert not any(f.startswith("report/devices/") for f in result["files"])


@pytest.mark.parametrize("path", [
    "report/../capture.csv",
    "../capture.csv",
    "report/%2e%2e/capture.csv",
    "report//Average_MilliSec_Write.txt",
    "report/vm1",
    "report/nope.txt",
])
def test_download_stays_inside_the_run_directory(client, upload_csv, path):
    result = upload(client, upload_csv)
    response = client.get("/download/%s/%s" % (result["output_dir"], path))
    # Never a 200 with the uploaded capture, and never outside the output folder.
    assert response.status_code == 404 or (
        response.status_code in (301, 308) and "capture.csv" not in response.headers.get("Location", "")
    )


def test_download_rejects_a_traversing_output_dir(client, tmp_path, upload_csv):
    upload(client, upload_csv)
    (tmp_path / "secret.txt").write_text("secret")
    response = client.get("/download/..%2F/secret.txt")
    # 404, or a redirect to the normalised URL; never the file.
    assert response.status_code in (404, 308)
    assert response.data != b"secret"
