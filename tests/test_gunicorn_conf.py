"""gunicorn.conf.py, the settings of the upload UI in the Docker image.

Threaded workers keep /health and the page answering while an upload is
analysed, and each worker runs one analysis at a time, so at most ``workers``
analyses share the container's memory. gunicorn itself is not needed: the
hooks are called with stand-in worker and request objects.
"""

import importlib.util
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CONF_PATH = REPO_ROOT / "gunicorn.conf.py"


@pytest.fixture
def conf():
    spec = importlib.util.spec_from_file_location("gunicorn_conf", str(CONF_PATH))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def worker(conf):
    worker = SimpleNamespace(pid=1, log=SimpleNamespace(critical=lambda *a: None))
    conf.post_worker_init(worker)
    return worker


def request(method, path):
    return SimpleNamespace(method=method, path=path)


def in_thread(target, *args):
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def test_workers_are_threaded_and_bounded(conf):
    assert conf.worker_class == "gthread"
    assert conf.threads > 1
    # Two analyses at once is what the compose file's 2 GB limit is sized for.
    assert conf.workers == 2
    assert conf.ANALYSIS_TIMEOUT == 600


def test_dockerfile_runs_gunicorn_with_this_file():
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    command = json.loads(re.search(r"^CMD (\[.*\])$", dockerfile, re.MULTILINE).group(1))
    assert command[command.index("--config") + 1] == "/app/gunicorn.conf.py"
    assert re.search(r"^COPY gunicorn\.conf\.py .*\./$", dockerfile, re.MULTILINE)


def test_other_requests_never_wait_for_an_analysis(conf, worker):
    upload = request("POST", "/upload")
    conf.pre_request(worker, upload)  # this thread now holds the worker's slot
    try:
        def health():
            conf.pre_request(worker, request("GET", "/health"))
            conf.post_request(worker, request("GET", "/health"), {}, None)
        thread = in_thread(health)
        thread.join(5)
        assert not thread.is_alive()
    finally:
        conf.post_request(worker, upload, {}, None)


def test_second_upload_waits_until_the_first_is_done(conf, worker):
    first = request("POST", "/upload")
    conf.pre_request(worker, first)
    started = threading.Event()

    def second():
        conf.pre_request(worker, request("POST", "/upload"))
        started.set()
        conf.post_request(worker, request("POST", "/upload"), {}, None)

    thread = in_thread(second)
    assert not started.wait(0.3)
    conf.post_request(worker, first, {}, None)
    assert started.wait(5)
    thread.join(5)
    # Both released: a third upload gets the slot at once.
    assert worker.analysis_slot.acquire(blocking=False)


def test_post_request_without_pre_request_releases_nothing(conf, worker):
    conf.post_request(worker, request("POST", "/upload"), {}, None)
    assert worker.analysis_slot.acquire(blocking=False)
    assert not worker.analysis_slot.acquire(blocking=False)


def test_an_analysis_past_the_timeout_ends_the_worker(conf, worker, monkeypatch):
    exits = []
    monkeypatch.setattr(conf, "ANALYSIS_TIMEOUT", 0.05)
    monkeypatch.setattr(conf.os, "_exit", exits.append)
    upload = request("POST", "/upload")
    conf.pre_request(worker, upload)
    try:
        for _ in range(100):
            if exits:
                break
            threading.Event().wait(0.02)
        assert exits == [1]
    finally:
        conf.post_request(worker, upload, {}, None)


def test_a_finished_analysis_cancels_its_timeout(conf, worker, monkeypatch):
    exits = []
    monkeypatch.setattr(conf, "ANALYSIS_TIMEOUT", 0.2)
    monkeypatch.setattr(conf.os, "_exit", exits.append)
    upload = request("POST", "/upload")
    conf.pre_request(worker, upload)
    conf.post_request(worker, upload, {}, None)
    threading.Event().wait(0.4)
    assert exits == []
