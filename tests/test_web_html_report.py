"""The web upload can also write the interactive HTML report (``html_report=1``).

Contract: ``/upload`` takes ``html_report`` = ``"1"`` (also write the report)
or ``"0"``/absent (no report, the response is otherwise unchanged); anything
else is a 400. The response always has ``report_url``: ``/report/<output_dir>``
when ``report/report.html`` was written, else null. A report that cannot be
built is an entry in ``errors`` (``success`` false) beside the describe
results. ``GET /report/<output_dir>`` serves the file inline, sandboxed.
"""

import io
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("flask")
pytest.importorskip("plotly")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import app as web_app  # noqa: E402
from esxtop_visualizer import extractor  # noqa: E402
from esxtop_visualizer import fullrun  # noqa: E402

from tests.describe_fixtures import synthetic_capture  # noqa: E402

FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"
CSP = "sandbox allow-scripts allow-popups allow-downloads"


@pytest.fixture
def output(tmp_path, monkeypatch):
    folder = tmp_path / "out"
    folder.mkdir()
    monkeypatch.setitem(web_app.app.config, "OUTPUT_FOLDER", str(folder))
    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    return folder


@pytest.fixture(autouse=True)
def url_safe_output_dirs(monkeypatch):
    """Keep only mkdtemp names that path_inside_root leaves unchanged.

    secure_filename strips a leading or trailing "_" or "." from a random
    mkdtemp name, so such an upload's /download and /report URLs miss its
    directory (a separate fix changes how the directory is made). Retrying
    here keeps these tests about the report, and does no harm once that is
    fixed.
    """
    real = web_app.tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        while True:
            path = real(*args, **kwargs)
            name = Path(path).name
            if web_app.sanitize_basename(name) == name:
                return path
            Path(path).rmdir()

    monkeypatch.setattr(web_app.tempfile, "mkdtemp", mkdtemp)


@pytest.fixture
def client(output):
    with web_app.app.test_client() as test_client:
        yield test_client


@pytest.fixture(scope="module")
def capture_bytes(tmp_path_factory):
    path = tmp_path_factory.mktemp("capture") / "c.csv"
    return synthetic_capture(path, vms=1, rows=30).read_bytes()


@pytest.fixture
def passes(monkeypatch):
    """Column lists of every data pass over a capture."""
    calls = []
    real = extractor.extract_multiple_columns

    def counting(filename, columns):
        calls.append(list(columns))
        return real(filename, columns)

    monkeypatch.setattr(extractor, "extract_multiple_columns", counting)
    return calls


def post(client, data, html_report="1", analysis_type="both", name="capture.csv"):
    form = {"file": (io.BytesIO(data), name), "analysis_type": analysis_type}
    if html_report is not None:
        form["html_report"] = html_report
    return client.post("/upload", data=form, content_type="multipart/form-data")


def upload(client, data, **kwargs):
    response = post(client, data, **kwargs)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


# -- written and served ----------------------------------------------------------------

@pytest.mark.parametrize("analysis_type", ["describe", "describe-pdisk", "both"])
def test_report_is_written_and_served_inline_sandboxed(client, output, capture_bytes,
                                                       passes, analysis_type):
    result = upload(client, capture_bytes, analysis_type=analysis_type)

    assert result["success"] is True, result["errors"]
    assert result["errors"] == []
    assert result["report_url"] == "/report/%s" % result["output_dir"]
    report = output / result["output_dir"] / "report" / "report.html"
    assert report.is_file()
    # The describe results are those of a plain upload; the report is not a download.
    assert result["files"] and all(f.endswith((".txt", ".png")) for f in result["files"])
    assert "INTERACTIVE REPORT" in result["output"]
    # One parse of the capture serves the describe reports and the HTML report.
    assert len(passes) == 1

    response = client.get(result["report_url"])
    assert response.status_code == 200
    assert response.mimetype == "text/html"
    assert "attachment" not in response.headers.get("Content-Disposition", "")
    assert response.headers["Content-Security-Policy"] == CSP
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.data == report.read_bytes()


def test_report_covers_every_counter_whatever_the_analysis_type(client, output, capture_bytes):
    result = upload(client, capture_bytes, analysis_type="describe")
    page = client.get(result["report_url"]).get_data(as_text=True)

    # VMDK categories and the physical disk devices, as `esxtop-viz html` writes.
    assert "Average MilliSec/Write" in page
    assert "Average Driver MilliSec/Read" in page


def test_report_inlines_plotly_so_it_works_offline(client, capture_bytes):
    result = upload(client, capture_bytes)
    page = client.get(result["report_url"]).get_data(as_text=True)

    assert not re.search(r"<script[^>]*\bsrc=", page)  # nothing fetched from a CDN
    assert len(page) > 1_000_000  # the ~4.8 MB plotly.js bundle is in the page


# -- not asked for ---------------------------------------------------------------------

@pytest.mark.parametrize("html_report", [None, "0"])
def test_no_report_unless_asked(client, output, capture_bytes, passes, html_report):
    result = upload(client, capture_bytes, html_report=html_report)

    assert result["success"] is True, result["errors"]
    assert "report_url" in result and result["report_url"] is None
    assert "INTERACTIVE REPORT" not in result["output"]
    assert not list(output.rglob("report.html"))
    assert len(passes) == 1
    assert client.get("/report/%s" % result["output_dir"]).status_code == 404


@pytest.mark.parametrize("value", ["", "2", "yes", "true", "on", "1 ", "01"])
def test_invalid_html_report_value_is_rejected(client, output, capture_bytes, value):
    response = post(client, capture_bytes, html_report=value)

    assert response.status_code == 400
    error = response.get_json()["error"]
    assert "html_report" in error and "0, 1" in error
    assert list(output.iterdir()) == []  # rejected before any output directory


# -- /report stays inside the output folder --------------------------------------------

@pytest.mark.parametrize("path", [
    "/report/..",
    "/report/..%2F",
    "/report/%2e%2e",
    "/report/.",
    "/report/",
    "/report/does-not-exist",
    "/report/..%2Fout",
])
def test_report_route_rejects_traversal(client, output, tmp_path, path):
    # A report.html one level above the output folder must never be served.
    outside = tmp_path / "report"
    outside.mkdir()
    (outside / "report.html").write_text("secret")

    response = client.get(path)

    assert response.status_code in (404, 308)
    assert b"secret" not in response.data


def test_report_route_rejects_a_symlink_out_of_the_output_folder(client, output, tmp_path):
    secret = tmp_path / "elsewhere" / "report"
    secret.mkdir(parents=True)
    (secret / "report.html").write_text("secret")
    (output / "linked").symlink_to(tmp_path / "elsewhere")

    response = client.get("/report/linked")

    assert response.status_code == 404
    assert b"secret" not in response.data


def test_report_route_serves_only_report_html(client, output, capture_bytes):
    result = upload(client, capture_bytes, html_report="0")
    # The run directory has other files, but none of them is the report.
    assert (output / result["output_dir"] / "report" / "index.txt").is_file()
    assert client.get("/report/%s" % result["output_dir"]).status_code == 404


# -- failures --------------------------------------------------------------------------

def test_report_failure_keeps_the_describe_results(client, output, capture_bytes,
                                                   monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(fullrun, "render_full_run", broken)
    result = upload(client, capture_bytes)

    assert result["success"] is False
    assert result["errors"] == ["Interactive report: disk full"]
    assert result["report_url"] is None
    assert "VMDK ANALYSIS (Virtual Disk)" in result["output"]
    assert "PHYSICAL DISK ANALYSIS" in result["output"]
    assert "report/Average_MilliSec_Write.txt" in result["files"]


def test_report_write_failure_is_an_error(client, output, capture_bytes, monkeypatch):
    from esxtop_visualizer import html_report

    def cannot_write(self, run_dir):
        raise OSError("No space left on device")

    monkeypatch.setattr(html_report.HtmlReport, "write", cannot_write)
    result = upload(client, capture_bytes)

    assert result["success"] is False
    assert len(result["errors"]) == 1
    assert result["errors"][0].startswith("Interactive report: report.html")
    assert "No space left on device" in result["errors"][0]
    assert result["report_url"] is None
    assert "report/Average_MilliSec_Write.txt" in result["files"]


def test_plotly_missing_is_an_error_not_a_500(client, output, capture_bytes, monkeypatch):
    monkeypatch.setitem(sys.modules, "plotly", None)  # `import plotly` now fails
    result = upload(client, capture_bytes)

    assert result["success"] is False
    assert len(result["errors"]) == 1
    assert "plotly" in result["errors"][0]
    assert result["errors"][0].startswith("Interactive report: ")
    assert result["report_url"] is None
    assert "VMDK ANALYSIS (Virtual Disk)" in result["output"]
    assert "report/Average_MilliSec_Write.txt" in result["files"]
    assert not list(output.rglob("report.html"))


def test_describe_failure_still_writes_the_report(client):
    # quickstart.csv lacks the Driver write counter the pdisk report needs.
    result = upload(client, FIXTURE.read_bytes())

    assert result["success"] is False
    assert len(result["errors"]) == 1
    assert "Average Driver MilliSec/Write" in result["errors"][0]
    assert result["report_url"] == "/report/%s" % result["output_dir"]
    assert client.get(result["report_url"]).status_code == 200


def test_large_capture_is_not_held_in_memory(tmp_path, monkeypatch):
    """Past the one-pass budget the report reads the capture again instead."""
    monkeypatch.setenv("ESXTOP_LOAD_MAX_CELLS", "50")
    csv_path = synthetic_capture(tmp_path / "c.csv", vms=1, rows=30)

    load = web_app.SharedLoad(str(csv_path))
    web_app.plan_html_report(load)
    assert load.held == frozenset()

    result = web_app.run_analysis(str(csv_path), "both", str(tmp_path), html_report=True)
    assert result["success"] is True, result["errors"]
    assert result["report_url"] == "/report/%s" % tmp_path.name
