"""Every directory and file an upload reports can be downloaded.

``/download/<output_dir>/<path>`` used to pass each component through
``secure_filename`` and serve whatever the *cleaned* name pointed at. The
upload directory came from ``tempfile.mkdtemp``, whose random names end in
``_`` about once in 37; ``secure_filename`` strips that, so the download looked
in a directory that did not exist and every result of that upload was a 404.

Now output directory names are hex, and a component that sanitising would
change is rejected instead of rewritten.
"""

import io
import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

pytest.importorskip("flask")

from werkzeug.utils import secure_filename  # noqa: E402

from tests.conftest import write_csv  # noqa: E402

REPO_ROOT = Path(__file__).parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app as web_app  # noqa: E402

COUNTERS = ("Average MilliSec/Read", "Average MilliSec/Write")

# Raw instance names that sanitise to result names with dots and underscores
# inside, and whose leading/trailing "_" and "." report.safe_component strips.
HOSTILE_INSTANCES = [
    "_web_", "_web_:scsi0:0",
    ".hidden", ".hidden:scsi0:1",
    "a..b", "a..b:scsi0:0",
    "vm 1_", "vm 1_:scsi1:2",
    "__", "__:scsi0:0",
    "db_01.", "db_01.:scsi0:0",
]
# Devices must start with naa./eui./t10. to be reported at all.
HOSTILE_DEVICES = ["naa.6005_", "naa..6006..", "t10.ATA_x_"]


@pytest.fixture
def output_folder(tmp_path, monkeypatch):
    folder = tmp_path / "out"
    monkeypatch.setitem(web_app.app.config, "OUTPUT_FOLDER", str(folder))
    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    web_app.ensure_dirs()
    return folder


@pytest.fixture
def client(output_folder):
    with web_app.app.test_client() as test_client:
        yield test_client


def _capture(tmp_path, instances, devices):
    tails = ["Virtual Disk(%s)\\%s" % (i, c) for i in instances for c in COUNTERS]
    tails += ["Physical Disk SCSI Device(%s)\\Average Driver MilliSec/%s" % (d, rw)
              for d in devices for rw in ("Read", "Write")]
    return write_csv(tmp_path / "capture.csv", tails).read_bytes()


@pytest.fixture
def plain_csv(tmp_path):
    return _capture(tmp_path, ["vm0", "vm0:scsi0:0"], ["naa.60050001"])


@pytest.fixture
def hostile_csv(tmp_path):
    return _capture(tmp_path, HOSTILE_INSTANCES, HOSTILE_DEVICES)


def upload(client, data, analysis_type="both"):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(data), "capture.csv"),
              "analysis_type": analysis_type},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"], body["errors"]
    assert body["files"]
    return body


def assert_every_listed_file_downloads(client, body):
    for relative in body["files"]:
        response = client.get("/download/%s/%s" % (body["output_dir"], relative))
        assert response.status_code == 200, (body["output_dir"], relative)
        assert response.data.startswith((b"Category: ", b"esxtop-visualizer run"))


# --------------------------------------------------------------------------
# The output directory name
# --------------------------------------------------------------------------

def test_upload_dir_ending_in_underscore_still_downloads(client, plain_csv, monkeypatch):
    """Regression: the old mkdtemp call, forced to name the directory "..._".

    On the old code every download of this upload was a 404; the app no
    longer asks mkdtemp for the name, so the result does not depend on it.
    """
    real_mkdtemp = tempfile.mkdtemp

    def mkdtemp_ending_in_underscore(*args, **kwargs):
        kwargs["suffix"] = "_"
        return real_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp_ending_in_underscore)

    body = upload(client, plain_csv)
    assert secure_filename(body["output_dir"]) == body["output_dir"]
    assert_every_listed_file_downloads(client, body)


def test_new_output_dir_names_survive_sanitising(output_folder):
    for _ in range(500):
        path = web_app.new_output_dir(str(output_folder))
        name = os.path.basename(path)
        assert os.path.dirname(path) == str(output_folder)
        assert web_app.sanitize_basename(name) == name
        assert os.path.isdir(path)
        assert stat.S_IMODE(os.stat(path).st_mode) & 0o077 == 0
    assert len(os.listdir(output_folder)) == 500


def test_new_output_dir_retries_on_a_name_that_exists(output_folder, monkeypatch):
    (output_folder / "taken").mkdir()
    names = iter(["taken", "taken", "fresh"])
    monkeypatch.setattr(web_app.secrets, "token_hex", lambda nbytes: next(names))

    assert web_app.new_output_dir(str(output_folder)) == str(output_folder / "fresh")
    assert sorted(os.listdir(output_folder)) == ["fresh", "taken"]


def test_upload_response_names_the_directory_on_disk(client, output_folder, plain_csv):
    body = upload(client, plain_csv)
    assert (output_folder / body["output_dir"] / "capture.csv").is_file()
    assert body["filename"] == "capture.csv"


# --------------------------------------------------------------------------
# Every listed file downloads
# --------------------------------------------------------------------------

@pytest.mark.parametrize("analysis_type", ["describe", "describe-pdisk", "both"])
def test_every_listed_file_downloads(client, plain_csv, analysis_type):
    assert_every_listed_file_downloads(client, upload(client, plain_csv, analysis_type))


def test_every_listed_file_downloads_with_hostile_instance_names(client, hostile_csv):
    body = upload(client, hostile_csv)
    files = body["files"]

    # The names really exercise the edge cases: underscores and dots inside
    # components, none at either end.
    components = {c for f in files for c in f.split("/")}
    assert {"web", "hidden", "a..b", "vm_1", "unnamed", "db_01"} <= components
    assert {"naa.6005", "naa..6006", "t10.ATA_x"} <= components
    for component in components:
        assert secure_filename(component) == component, component

    assert_every_listed_file_downloads(client, body)


def test_upload_saved_under_its_sanitised_name(client, output_folder, plain_csv):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(plain_csv), "../my capture_.csv"),
              "analysis_type": "describe"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["filename"] == "my_capture_.csv"
    assert (output_folder / body["output_dir"] / "my_capture_.csv").is_file()


# --------------------------------------------------------------------------
# Strict components: rejected, never rewritten
# --------------------------------------------------------------------------

@pytest.fixture
def job(output_folder):
    job = output_folder / "job1"
    (job / "report").mkdir(parents=True)
    (job / "report" / "a.txt").write_text("Category: a\n")
    return job


@pytest.mark.parametrize("path", [
    "_job1_/report/a.txt",     # used to be rewritten to job1/report/a.txt
    "job1_/report/a.txt",
    ".job1/report/a.txt",
    "job1/_report/a.txt",
    "job1/report/a.txt_",
    "job1/report/_a.txt",
    "job1/report/a.txt.",
    "job1/rep%20ort/a.txt",
])
def test_component_that_sanitising_would_change_is_404(client, job, path):
    assert client.get("/download/job1/report/a.txt").status_code == 200
    response = client.get("/download/" + path)
    assert response.status_code == 404, path


def test_path_inside_root_rejects_instead_of_rewriting(tmp_path):
    (tmp_path / "x").mkdir()
    assert web_app.path_inside_root(tmp_path, "x") == (tmp_path / "x").resolve()
    for part in ["_x_", "x_", "_x", ".x", "x.", "x y", "a/b", "/x", "..", ".", ""]:
        assert web_app.path_inside_root(tmp_path, part) is None, part
    assert web_app.path_inside_root(tmp_path, "a..b") == (tmp_path / "a..b").resolve()


# --------------------------------------------------------------------------
# Traversal still fails
# --------------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "report/../capture.csv",
    "report/%2e%2e/capture.csv",
    "report/..%2Fcapture.csv",
    "report/%2e%2e%2f%2e%2e%2fsecret.txt",
    "%2e%2e/%2e%2e/secret.txt",
    "report//index.txt",
    "report/./index.txt",
    "report/%2Fetc%2Fpasswd",
    "report/..%5C..%5Csecret.txt",
])
def test_traversal_inside_an_upload_is_404(client, tmp_path, plain_csv, path):
    (tmp_path / "secret.txt").write_text("secret")
    body = upload(client, plain_csv)
    response = client.get("/download/%s/%s" % (body["output_dir"], path))
    # 404, or a redirect to a normalised URL that is not the capture; never
    # the file.
    assert response.status_code == 404 or (
        response.status_code in (301, 308)
        and "capture.csv" not in response.headers.get("Location", "")
    ), path
    assert response.data != b"secret"


@pytest.mark.parametrize("output_dir", ["..", "%2e%2e", "..%2F", "%2E", "_", "."])
def test_traversing_output_dir_is_404(client, tmp_path, plain_csv, output_dir):
    (tmp_path / "secret.txt").write_text("secret")
    upload(client, plain_csv)
    response = client.get("/download/%s/secret.txt" % output_dir)
    assert response.status_code in (404, 308)
    assert response.data != b"secret"


def test_symlink_out_of_the_output_folder_is_404(client, job, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    (job / "report" / "link.txt").symlink_to(tmp_path / "secret.txt")
    response = client.get("/download/job1/report/link.txt")
    assert response.status_code == 404
    assert response.data != b"secret"
