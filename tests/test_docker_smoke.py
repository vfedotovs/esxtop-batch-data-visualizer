"""scripts/docker_smoke.sh fails when something is wrong, and cleans up (#96).

A stub ``docker`` on ``PATH`` stands in for the daemon, and a stub ``curl`` for
the servers in the containers. The checks against the real image run in the
``docker`` job of .github/workflows/ci.yml.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="bash script")

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "docker_smoke.sh"
CAPTURE = REPO_ROOT / "tests" / "fixtures" / "standard_us.csv"
REPORT = '<html><script id="report-data" type="application/json">{"a":1}</script></html>'

# Every container exits at once with code $STUB_EXIT (3 unless set). `exec`
# runs the container's python3 command here, with the Python of the tests.
STUB = """#!/bin/bash
echo "$*" >> "$STUB_CALLS"
case "$1" in
  run) echo cid1 ;;
  ps) echo cid1 ;;
  logs) echo "container output" ;;
  port) echo 127.0.0.1:1 ;;
  cp) printf '%s' "$STUB_REPORT" > "$3" ;;
  exec)
    shift
    [[ $1 == -i ]] && shift
    shift 2  # the container and python3
    exec "$STUB_PYTHON" "$@" ;;
  inspect)
    case "$3" in
      *Running*) echo false ;;
      *ExitCode*) echo "${STUB_EXIT:-3}" ;;
    esac ;;
esac
"""

# The servers of the image, as the upload contract describes them. $STUB_FAKE
# names the way in which they break it, or is "contract".
CURL = r'''
import json, os, sys

args = sys.argv[1:]
url, form, out = args[-1], [], {}
for flag, value in zip(args, args[1:]):
    if flag in ("-D", "-o"):
        out[flag] = value
    elif flag == "--form-string":
        form.append(value)
    elif flag == "-F":
        local = value.split('"')[1]  # file=@"PATH";filename=...
        form.append("file=" + ("readable" if os.access(local, os.R_OK) else "missing"))
path = "/" + url.split("/", 3)[3]
fake, report, run = os.environ["STUB_FAKE"], os.environ["STUB_REPORT"], "tmpabc"
with open(os.environ["STUB_CALLS"], "a") as calls:
    calls.write(" ".join(["curl", path] + sorted(form)) + "\n")

code, head, body = 404, {"Content-Type": "application/json"}, '{"error": "Not found"}'
if path == "/health":
    code, body = 200, '{"status": "healthy"}'
elif path == "/":
    code, body = 200, 'id="fileInput" ' + report
elif path == "/upload":
    answer = {"success": True, "errors": [], "output_dir": run,
              "files": [] if fake == "no-files" else ["report/VM 1/a b.txt"]}
    if fake != "old":
        wanted = "html_report=1" in form or fake == "always-report"
        answer["report_url"] = "/report/" + run if wanted else None
    code, body = 200, json.dumps(answer)
elif path == "/download/" + run + "/report/VM%201/a%20b.txt":
    code, body = 200, "stats"
    head = {"Content-Disposition": "attachment; filename=a_b.txt"}
elif path == "/report/" + run or (fake == "unknown-report" and path.startswith("/report/")):
    code, body = 200, report
    head = {"Content-Type": "text/html; charset=utf-8"}
    if fake != "no-csp":
        head["Content-Security-Policy"] = "sandbox allow-scripts"
    if fake == "attachment":
        head["Content-Disposition"] = "attachment; filename=report.html"

if "-D" in out:
    with open(out["-D"], "w") as headers:
        headers.write("HTTP/1.1 %d\r\n" % code)
        headers.write("".join("%s: %s\r\n" % item for item in head.items()) + "\r\n")
with open(out["-o"], "w") as stream:
    stream.write(body)
sys.stdout.write(str(code))
'''


def _run(tmp_path, *args, **env):
    """Run the script with the stubs; return the result and the calls to them."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(STUB, encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "curl.py").write_text(CURL, encoding="utf-8")
    curl = bin_dir / "curl"
    curl.write_text('#!/bin/bash\nexec "$STUB_PYTHON" "$STUB_CURL" "$@"\n', encoding="utf-8")
    curl.chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = dict(os.environ, STUB_CALLS=str(calls), TMPDIR=str(scratch),
               STUB_PYTHON=sys.executable, STUB_CURL=str(tmp_path / "curl.py"),
               STUB_REPORT=REPORT, STUB_FAKE=env.pop("STUB_FAKE", "contract"),
               PATH=os.pathsep.join([str(bin_dir), os.environ["PATH"]]), **env)
    result = subprocess.run([str(SCRIPT), *map(str, args)], env=env, timeout=60,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True)
    assert list(scratch.iterdir()) == []
    return result, calls.read_text(encoding="utf-8").splitlines()


def test_failed_container_fails_the_script_and_is_removed(tmp_path):
    result, calls = _run(tmp_path, "image:tag", CAPTURE)
    assert result.returncode == 1
    assert "FAIL: esxtop-viz html exited with code 3" in result.stderr
    assert "container output" in result.stderr
    assert "OK" not in result.stdout
    assert calls[-1] == "rm -f -v cid1"


@pytest.mark.parametrize("args", [(), ("image:tag",), ("image:tag", "no-such.csv")])
def test_bad_arguments_fail_before_docker_is_used(tmp_path, args):
    result, calls = _run(tmp_path, *args)
    assert result.returncode == 2
    assert result.stderr.strip()
    assert calls == []


def test_bad_switch_fails_before_docker_is_used(tmp_path):
    result, calls = _run(tmp_path, "image:tag", CAPTURE, SMOKE_UPLOAD_REPORT="yes")
    assert result.returncode == 2
    assert "SMOKE_UPLOAD_REPORT must be 0 or 1" in result.stderr
    assert calls == []


def test_upload_flow_is_checked_in_order(tmp_path):
    result, calls = _run(tmp_path, "image:tag", CAPTURE, STUB_EXIT="0")
    assert result.returncode == 0, result.stderr
    assert "OK: all checks passed for image:tag" in result.stdout
    requests = [call for call in calls if call.startswith("curl ")]
    assert requests[-6:] == [
        "curl /",
        "curl /upload analysis_type=both file=readable html_report=1",
        "curl /download/tmpabc/report/VM%201/a%20b.txt",
        "curl /report/tmpabc",
        "curl /report/esxtop-smoke-no-such-run",
        "curl /upload analysis_type=describe file=readable",
    ]
    assert calls[-1] == "rm -f -v cid1"


@pytest.mark.parametrize("fake, message", [
    ("old", "POST /upload with html_report=1 returned no report_url (got <absent>"),
    ("no-files", "POST /upload listed no files: []"),
    ("no-csp", "GET /report/tmpabc has no 'Content-Security-Policy' header matching 'sandbox'"),
    ("attachment", "GET /report/tmpabc is an attachment, expected it inline"),
    ("unknown-report", "GET /report/esxtop-smoke-no-such-run answered 200, expected 404"),
    ("always-report", "POST /upload without html_report returned report_url /report/tmpabc"),
])
def test_upload_flow_that_breaks_the_contract_fails(tmp_path, fake, message):
    result, calls = _run(tmp_path, "image:tag", CAPTURE, STUB_EXIT="0", STUB_FAKE=fake)
    assert result.returncode == 1
    assert "FAIL: " + message in result.stderr
    assert "container output" in result.stderr
    assert "OK" not in result.stdout
    assert calls[-1] == "rm -f -v cid1"


def test_switch_skips_the_report_checks_for_an_older_image(tmp_path):
    result, calls = _run(tmp_path, "image:tag", CAPTURE, STUB_EXIT="0", STUB_FAKE="old",
                         SMOKE_UPLOAD_REPORT="0")
    assert result.returncode == 0, result.stderr
    assert "SKIPPED: the HTML report of an upload" in result.stdout
    requests = [call for call in calls if call.startswith("curl ")]
    assert requests[-1] == "curl /download/tmpabc/report/VM%201/a%20b.txt"
