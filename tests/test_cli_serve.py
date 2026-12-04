"""``esxtop-viz serve`` (#93): the ``html`` command plus the server of ``serve.py``."""

import http.client
import os
import re
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("plotly")

import esxtop_visualizer.cli as cli  # noqa: E402
import esxtop_visualizer.html_report as html_report  # noqa: E402
from esxtop_visualizer import serve  # noqa: E402
from esxtop_visualizer.cli import main  # noqa: E402
from tests.describe_fixtures import synthetic_capture  # noqa: E402

TIMEOUT = 20
SRC = Path(__file__).resolve().parent.parent / "src"
STALE = "the report of an earlier run"


@pytest.fixture
def capture(tmp_path):
    return synthetic_capture(tmp_path / "capture.csv", vms=2, rows=30)


@pytest.fixture
def served(monkeypatch):
    """Replaces ``serve_report``, so nothing blocks; lists what it was given."""
    calls = []

    def fake(report_path, host, port):
        calls.append((Path(report_path), host, port, Path(report_path).read_text("utf-8")))
        return 0

    monkeypatch.setattr(serve, "serve_report", fake)
    return calls


@pytest.fixture
def stale_run(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "report.html").write_text(STALE)
    return run


# ---- the report that is served --------------------------------------------

def test_writes_the_report_and_serves_it_on_the_default_address(capture, stale_run, served,
                                                                capsys):
    assert main(["serve", str(capture), str(stale_run)]) == 0

    [(path, host, port, text)] = served
    assert (path, host, port) == (stale_run / "report.html", "127.0.0.1", 8080)
    assert text.startswith("<!DOCTYPE html>")     # not the stale one
    assert "HTML report written: report.html" in capsys.readouterr().out


def test_html_options_give_the_same_report_as_html(capture, tmp_path, served):
    options = ["--top", "3", "--lines", "2", "--html-points", "10", "--html-cdn",
               "--only", "vm=VM0", "--exclude", "category=Reads/sec", "--no-color"]

    assert main(["html", str(capture), str(tmp_path / "html")] + options) == 0
    assert main(["serve", str(capture), str(tmp_path / "serve"), "--host", "0.0.0.0",
                 "--port", "0"] + options) == 0

    [(_, host, port, text)] = served
    assert (host, port) == ("0.0.0.0", 0)
    expected = (tmp_path / "html" / "report.html").read_text("utf-8")
    generated = re.compile(r'"generated": ?"[^"]*"')    # the minute may have changed
    assert generated.search(text)
    assert generated.sub("", text) == generated.sub("", expected)


def test_serve_accepts_every_option_of_html():
    commands = next(a for a in cli.build_parser()._actions if a.dest == "command").choices
    html, served = ({option for action in commands[name]._actions
                     for option in action.option_strings} for name in ("html", "serve"))
    assert html <= served and served - html == {"--host", "--port"}


def test_default_run_dir_is_resolved_once(capture, tmp_path, served, monkeypatch):
    monkeypatch.delenv("ESXTOP_RUN_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    names = iter(["first_report", "second_report"])    # the clock moved on
    monkeypatch.setattr(cli.lib, "default_run_dir", lambda path: next(names))

    assert main(["serve", str(capture)]) == 0

    assert [call[0] for call in served] == [Path("first_report/report.html")]


def test_run_dir_from_the_environment(capture, tmp_path, served, monkeypatch):
    monkeypatch.setenv("ESXTOP_RUN_DIR", str(tmp_path / "from_env"))
    assert main(["serve", str(capture)]) == 0
    assert served[0][0] == tmp_path / "from_env" / "report.html"


def test_failed_categories_are_reported_and_the_rest_is_served(capture, tmp_path, served,
                                                               monkeypatch, capsys):
    add_category = html_report.HtmlReport.add_category

    def broken_for_one(self, category, *args):
        if category == "Reads/sec":
            raise RuntimeError("boom")
        return add_category(self, category, *args)

    monkeypatch.setattr(html_report.HtmlReport, "add_category", broken_for_one)

    assert main(["serve", str(capture), str(tmp_path / "run")]) == 0

    assert len(served) == 1 and "Writes/sec" in served[0][3]
    err = capsys.readouterr().err
    assert "Failure summary: 1 failure" in err and "Reads/sec" in err and "boom" in err


# ---- no report, no server -------------------------------------------------

def _html_and_serve(capsys, *argv):
    """``(exit code, stderr)`` of both commands."""
    results = []
    for command in ("html", "serve"):
        code = main([command, *map(str, argv)])
        results.append((code, capsys.readouterr().err))
    return results


@pytest.mark.parametrize("content", [None, ""], ids=["missing", "empty"])
def test_bad_input_fails_like_html(tmp_path, stale_run, served, capsys, content):
    path = tmp_path / "bad.csv"
    if content is not None:
        path.write_text(content)

    html, serve_ = _html_and_serve(capsys, path, stale_run)

    assert serve_ == html
    assert serve_[0] == 1 and serve_[1].startswith("Error: ") and serve_[1].count("\n") == 1
    assert served == []


def test_no_capture_argument_fails_like_html(served, capsys):
    html, serve_ = _html_and_serve(capsys)
    assert serve_ == html and serve_[0] == 1 and "required" in serve_[1]
    assert served == []


def test_missing_plotly_fails_like_html(capture, stale_run, served, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "plotly", None)
    html, serve_ = _html_and_serve(capsys, capture, stale_run)
    assert serve_ == html and serve_[0] == 2 and "esxtop-visualizer[html]" in serve_[1]
    assert served == []


def test_unwritable_report_does_not_serve_the_stale_one(capture, stale_run, served,
                                                        monkeypatch, capsys):
    def broken(self, run_dir):
        raise OSError("disk full")

    monkeypatch.setattr(html_report.HtmlReport, "write", broken)

    html, serve_ = _html_and_serve(capsys, capture, stale_run)

    assert serve_ == html and serve_[0] == 1 and "disk full" in serve_[1]
    assert (stale_run / "report.html").read_text() == STALE
    assert served == []


def test_capture_without_disk_counters_is_an_error(tmp_path, stale_run, served, capsys):
    # `html` writes nothing and exits 0 here; there is nothing to serve.
    path = tmp_path / "memory.csv"
    path.write_text('"(PDH-CSV 4.0) (UTC)(0)","\\\\esx01.example.com\\Memory\\Free MBytes"\n'
                    '"11/01/2026 10:00:00","1"\n')

    assert main(["serve", str(path), str(stale_run)]) == 1

    assert capsys.readouterr().err == (
        "Error: nothing to serve: no VMDK or physical disk counters to report in '%s'\n" % path)
    assert served == []


# ---- the address ----------------------------------------------------------

@pytest.mark.parametrize("port", ["-1", "65536", "http", "80.5", ""])
def test_bad_port_is_a_usage_error_before_any_work(capture, tmp_path, served, capsys, port):
    with pytest.raises(SystemExit) as stopped:
        main(["serve", str(capture), str(tmp_path / "run"), "--port=" + port])
    assert stopped.value.code == 2
    assert "argument --port: " in capsys.readouterr().err
    assert not (tmp_path / "run").exists() and served == []


@pytest.mark.parametrize("port", [0, 65535])
def test_port_limits_are_accepted(port):
    args = cli.build_parser().parse_args(["serve", "x.csv", "--port", str(port)])
    assert args.port == port


def test_port_in_use_is_one_line_and_exit_1(capture, tmp_path, capsys):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        code = main(["serve", str(capture), str(tmp_path / "run"), "--port", str(port)])

    assert code == 1
    err = capsys.readouterr().err
    assert re.fullmatch(r"Error: cannot serve on 127\.0\.0\.1:%d: .*in use\n" % port, err)


# ---- the real command -----------------------------------------------------

def test_end_to_end(capture, tmp_path):
    env = dict(os.environ, PYTHONPATH=str(SRC))
    env.pop("ESXTOP_DEBUG", None)    # adds a line to stderr
    process = subprocess.Popen(
        [sys.executable, "-m", "esxtop_visualizer", "serve", str(capture),
         str(tmp_path / "run"), "--port", "0"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    # Ends the readline calls below, too, should the command never print.
    watchdog = threading.Timer(3 * TIMEOUT, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        url = process.stderr.readline()
        match = re.search(r"http://127\.0\.0\.1:(\d+)/", url)
        assert match, url
        # Readable while the server runs, although stdout is a pipe.
        assert process.stdout.readline().startswith("HTML report written: report.html")

        connection = http.client.HTTPConnection("127.0.0.1", int(match.group(1)),
                                                timeout=TIMEOUT)
        connection.request("GET", "/")
        response = connection.getresponse()
        body = response.read()
        connection.close()
        assert response.status == 200
        assert body == (tmp_path / "run" / "report.html").read_bytes()
        assert body.startswith(b"<!DOCTYPE html>")

        process.send_signal(signal.SIGTERM)
        assert process.communicate(timeout=TIMEOUT) == ("", "")
        assert process.returncode == 0
    finally:
        watchdog.cancel()
        process.kill()
        process.wait(TIMEOUT)
        process.stdout.close()
        process.stderr.close()
