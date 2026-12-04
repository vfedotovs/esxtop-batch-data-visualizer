"""The HTTP server for one report.html (#92)."""

import http.client
import io
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from esxtop_visualizer import serve

TIMEOUT = 20
SRC = Path(__file__).resolve().parent.parent / "src"
REPORT = "<!DOCTYPE html><title>réport</title>".encode("utf-8")


@pytest.fixture
def report(tmp_path):
    path = tmp_path / "run" / "report.html"
    path.parent.mkdir()
    path.write_bytes(REPORT)
    (path.parent / "capture.csv").write_text("secret")
    (tmp_path / "outside.txt").write_text("secret")
    return path


@pytest.fixture
def server(report):
    server = serve.make_server(report, port=0)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(TIMEOUT)


def _request(port, path, method="GET"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


# ---- routes ---------------------------------------------------------------

@pytest.mark.parametrize("path", ["/", "/report.html", "/?x=1", "/report.html?x=/health"])
def test_report_routes(server, path):
    status, headers, body = _request(server.server_port, path)
    assert (status, body) == (200, REPORT)
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Content-Length"] == str(len(REPORT))
    assert headers["Cache-Control"] == "no-store"


def test_health(server):
    status, headers, body = _request(server.server_port, "/health")
    assert (status, json.loads(body)) == (200, {"status": "healthy"})
    assert headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("path", ["/", "/report.html", "/health", "/nope"])
def test_head_has_the_headers_of_get_and_no_body(server, path):
    # Read from the socket: http.client never returns the body of a HEAD.
    with socket.create_connection(server.server_address, timeout=TIMEOUT) as client:
        client.sendall(("HEAD %s HTTP/1.0\r\n\r\n" % path).encode())
        with client.makefile("rb") as stream:
            head, _, body = stream.read().partition(b"\r\n\r\n")
    status, headers, get_body = _request(server.server_port, path)
    assert body == b""
    assert int(head.split()[1]) == status
    assert b"Content-Length: %d" % len(get_body) in head
    assert headers["Content-Type"].encode() in head


@pytest.mark.parametrize("path", [
    "/nope", "/capture.csv", "/run/", "/report.html/", "/health/", "/.", "/./capture.csv",
    "/../outside.txt", "/report.html/../capture.csv", "/..%2foutside.txt",
    "/%2e%2e/outside.txt", "/..\\outside.txt", "//capture.csv", "//etc/passwd",
    "/etc/passwd", "capture.csv", "../outside.txt", "/report.html%00.csv",
])
def test_everything_else_is_404(server, path):
    for method in ("GET", "HEAD"):
        status, _, body = _request(server.server_port, path, method)
        assert status == 404
        assert b"secret" not in body and b"capture" not in body


def test_other_methods_are_refused(server):
    assert _request(server.server_port, "/", "POST")[0] == 501


def test_report_is_read_for_every_request(server, report):
    assert _request(server.server_port, "/")[2] == REPORT
    report.write_bytes(b"regenerated")
    assert _request(server.server_port, "/")[2] == b"regenerated"


def test_missing_report_is_404_without_its_path(server, report):
    report.unlink()
    status, _, body = _request(server.server_port, "/")
    assert status == 404
    assert str(report.parent).encode() not in body
    assert _request(server.server_port, "/health")[0] == 200

    report.write_bytes(REPORT)
    assert _request(server.server_port, "/")[0] == 200


def test_relative_report_path_survives_a_chdir(report, tmp_path, monkeypatch):
    monkeypatch.chdir(report.parent)
    with serve.make_server("report.html", port=0) as server:
        monkeypatch.chdir(tmp_path)
        threading.Thread(target=server.handle_request, daemon=True).start()
        assert _request(server.server_port, "/")[2] == REPORT


# ---- connections ----------------------------------------------------------

def test_disconnect_during_the_response_is_silent(server, report, capfd, monkeypatch):
    report.write_bytes(b"x" * (32 << 20))    # more than the socket buffers hold
    finished, errors = threading.Event(), []
    handle_error, shutdown_request = server.handle_error, server.shutdown_request

    def recording_handle_error(*args):
        errors.append(sys.exc_info()[0])
        handle_error(*args)

    def recording_shutdown_request(request):  # the last step of a request thread
        shutdown_request(request)
        finished.set()

    monkeypatch.setattr(server, "handle_error", recording_handle_error)
    monkeypatch.setattr(server, "shutdown_request", recording_shutdown_request)

    client = socket.create_connection(server.server_address, timeout=TIMEOUT)
    client.sendall(b"GET / HTTP/1.0\r\n\r\n")
    assert client.recv(16).startswith(b"HTTP/1.0 200")
    # Linger 0: close with a reset, as a browser that drops the page may do.
    client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    client.close()

    assert finished.wait(TIMEOUT)
    assert len(errors) == 1 and issubclass(errors[0], OSError)
    assert capfd.readouterr() == ("", "")
    assert _request(server.server_port, "/health")[0] == 200


def test_other_errors_are_still_reported(server, capfd):
    try:
        raise RuntimeError("a bug")
    except RuntimeError:
        server.handle_error(None, ("127.0.0.1", 1))
    assert "RuntimeError: a bug" in capfd.readouterr().err


def test_idle_connection_does_not_block_others(server):
    with socket.create_connection(server.server_address, timeout=TIMEOUT):
        assert _request(server.server_port, "/")[0] == 200


def test_port_in_use_is_an_oserror(server, report):
    out = io.StringIO()
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(OSError):
        serve.make_server(report, port=server.server_port)
    with pytest.raises(OSError):
        serve.serve_report(report, port=server.server_port, out=out)
    assert out.getvalue() == ""
    assert signal.getsignal(signal.SIGTERM) is before


# ---- serve_report ---------------------------------------------------------

#: Exits with serve_report's own result, after checking that it put back the
#: handlers it found.
SCRIPT = """
import signal, sys
from esxtop_visualizer.serve import serve_report
def mine(*_): pass
signal.signal(signal.SIGTERM, mine)
before = signal.getsignal(signal.SIGINT)
code = serve_report(sys.argv[1], host=sys.argv[2], port=0)
assert signal.getsignal(signal.SIGTERM) is mine
assert signal.getsignal(signal.SIGINT) is before
print("returned", code)
sys.exit(code)
"""


@pytest.fixture
def start(report):
    """Start ``serve_report`` in a subprocess; gives it and its first line."""
    started = []

    def run(host="127.0.0.1"):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        process = subprocess.Popen([sys.executable, "-c", SCRIPT, str(report), host], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        # Ends the readline below, too, should the server never print.
        watchdog = threading.Timer(3 * TIMEOUT, process.kill)
        watchdog.daemon = True
        watchdog.start()
        started.append((process, watchdog))
        return process, process.stderr.readline()

    yield run
    for process, watchdog in started:
        watchdog.cancel()
        process.kill()
        process.wait(TIMEOUT)
        process.stdout.close()
        process.stderr.close()


def _port(line):
    match = re.search(r"http://[^/:]+:(\d+)/", line)
    assert match, line
    return int(match.group(1))


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_signal_stops_a_real_process_cleanly(start, number):
    process, line = start()
    port = _port(line)
    assert "http://127.0.0.1:" in line and port != 0
    assert _request(port, "/")[2] == REPORT

    # An open connection must not delay the exit.
    with socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT):
        process.send_signal(number)
        stdout, stderr = process.communicate(timeout=TIMEOUT)

    assert (process.returncode, stdout, stderr) == (0, "returned 0\n", "")


def test_signal_right_after_the_url_is_not_lost(start):
    process, _ = start()
    process.send_signal(signal.SIGTERM)
    stdout, _ = process.communicate(timeout=TIMEOUT)
    assert (process.returncode, stdout) == (0, "returned 0\n")


def test_wildcard_address_is_announced_as_localhost(start):
    process, line = start(host="0.0.0.0")
    note = process.stderr.readline()
    assert "http://localhost:" in line
    assert "container" in note and not re.search(r"\d", note)
    assert _request(_port(line), "/health")[0] == 200


def test_serve_report_works_outside_the_main_thread(report, monkeypatch):
    servers, results, out, bound = [], [], io.StringIO(), threading.Event()
    make_server = serve.make_server

    def recording_make_server(*args):
        servers.append(make_server(*args))
        bound.set()
        return servers[0]

    monkeypatch.setattr(serve, "make_server", recording_make_server)
    before = [signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM)]
    thread = threading.Thread(
        target=lambda: results.append(serve.serve_report(report, port=0, out=out)), daemon=True)
    thread.start()
    assert bound.wait(TIMEOUT)

    assert _request(servers[0].server_port, "/")[2] == REPORT
    assert _port(out.getvalue()) == servers[0].server_port
    assert [signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM)] == before

    servers[0].shutdown()
    thread.join(TIMEOUT)
    assert results == [0]
