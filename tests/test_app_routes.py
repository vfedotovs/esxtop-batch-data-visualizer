"""
Tests for app.py Flask routes, using the committed fixture CSVs.

/upload runs the describe reports in-process (esxtop_visualizer.describe). Those
are covered by tests/test_describe_library.py and tests/test_web_run_dir.py;
here run_analysis is stubbed so the route tests stay fast and self-contained.
"""

import sys
from io import BytesIO
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app as esxtop_app  # noqa: E402
from tests.support.fixture_csvs import FIXTURES_DIR  # noqa: E402

STANDARD_US_CSV = FIXTURES_DIR / "standard_us.csv"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Flask test client with a disposable output folder."""
    output = tmp_path / "esxtop_output"
    output.mkdir()
    monkeypatch.setitem(esxtop_app.app.config, "OUTPUT_FOLDER", str(output))
    monkeypatch.setitem(esxtop_app.app.config, "OUTPUT_RETENTION_HOURS", 0)
    esxtop_app.app.config["TESTING"] = True
    esxtop_app.ensure_dirs()
    with esxtop_app.app.test_client() as test_client:
        yield test_client, output


def test_health_route(client):
    test_client, _output = client
    response = test_client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "healthy"}


def test_upload_rejects_missing_file(client):
    test_client, _output = client
    response = test_client.post("/upload")
    assert response.status_code == 400
    assert response.get_json()["error"] == "No file provided"


def test_upload_rejects_empty_filename(client):
    test_client, _output = client
    response = test_client.post(
        "/upload",
        data={"file": (BytesIO(b""), ""), "analysis_type": "describe"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "No file selected"


def test_upload_rejects_non_csv(client):
    test_client, _output = client
    response = test_client.post(
        "/upload",
        data={
            "file": (BytesIO(b"not a csv"), "notes.txt"),
            "analysis_type": "describe",
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "Only CSV files are allowed"


def test_upload_with_fixture_csv_mocks_analysis(client, monkeypatch):
    """/upload stores the fixture CSV and returns the mocked analysis payload."""
    test_client, output = client
    saved = {}

    def fake_run_analysis(csv_path, analysis_type, output_dir, **_kwargs):
        saved["csv_path"] = Path(csv_path)
        saved["analysis_type"] = analysis_type
        saved["output_dir"] = Path(output_dir)
        # Mimic a generated artefact so /download can be exercised later.
        artefact = Path(output_dir) / "col_2.data"
        artefact.write_text("11/01/2026 10:00:00: 2.0\n", encoding="utf-8")
        return {
            "output": "mocked analysis",
            "success": True,
            "files": ["col_2.data"],
            "errors": [],
        }

    monkeypatch.setattr(esxtop_app, "run_analysis", fake_run_analysis)

    with STANDARD_US_CSV.open("rb") as handle:
        response = test_client.post(
            "/upload",
            data={
                "file": (handle, "standard_us.csv"),
                "analysis_type": "describe",
            },
            content_type="multipart/form-data",
        )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    assert payload["files"] == ["col_2.data"]
    assert payload["filename"] == "standard_us.csv"
    assert payload["output"] == "mocked analysis"
    assert payload["output_dir"]

    uploaded = saved["csv_path"]
    assert uploaded.is_file()
    assert uploaded.name == "standard_us.csv"
    assert saved["analysis_type"] == "describe"
    assert saved["output_dir"].name == payload["output_dir"]
    assert (saved["output_dir"] / "col_2.data").is_file()


def test_download_returns_generated_file(client):
    test_client, output = client
    analysis_dir = output / "tmpanalysis1"
    analysis_dir.mkdir()
    artefact = analysis_dir / "col_2.data"
    artefact.write_text("11/01/2026 10:00:00: 2.0\n", encoding="utf-8")

    response = test_client.get("/download/tmpanalysis1/col_2.data")
    assert response.status_code == 200
    assert response.data == b"11/01/2026 10:00:00: 2.0\n"
    disposition = response.headers.get("Content-Disposition", "")
    assert "col_2.data" in disposition


def test_download_missing_file_returns_404(client):
    test_client, _output = client
    response = test_client.get("/download/no-such-dir/missing.data")
    assert response.status_code == 404
    assert response.get_json()["error"] == "File not found"


def test_upload_then_download_round_trip(client, monkeypatch):
    """Upload a fixture, then download the artefact produced for that analysis."""
    test_client, _output = client

    def fake_run_analysis(csv_path, analysis_type, output_dir, **_kwargs):
        Path(output_dir, "esxtop_col_2.png").write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"fake-png"
        )
        return {
            "output": "ok",
            "success": True,
            "files": ["esxtop_col_2.png"],
            "errors": [],
        }

    monkeypatch.setattr(esxtop_app, "run_analysis", fake_run_analysis)

    with STANDARD_US_CSV.open("rb") as handle:
        upload = test_client.post(
            "/upload",
            data={
                "file": (handle, "standard_us.csv"),
                "analysis_type": "both",
            },
            content_type="multipart/form-data",
        )

    assert upload.status_code == 200
    output_dir = upload.get_json()["output_dir"]

    download = test_client.get(f"/download/{output_dir}/esxtop_col_2.png")
    assert download.status_code == 200
    assert download.data.startswith(b"\x89PNG")
