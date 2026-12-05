"""gunicorn settings of the upload UI (the Docker image's default command).

An upload is analysed in the request, which takes a CPU core and up to about
600 MB for a 500 MB capture, for tens of seconds or minutes. With sync workers
every running analysis held a whole worker, so two of them blocked /health,
the page and every download until one finished.

* Threaded workers (gthread): the other threads of a worker keep answering
  while one of its threads analyses.
* One analysis per worker at a time (``pre_request``/``post_request``): further
  uploads wait for their worker's slot, so at most ``workers`` analyses run at
  once, as before, and two fit in the compose file's 2 GB limit. Each runs in
  its own process, so they do not share a GIL.
* An analysis that runs longer than ``ANALYSIS_TIMEOUT`` ends its worker, as
  the sync worker timeout did; gunicorn starts a new one. A gthread worker's
  own ``timeout`` only catches a worker whose main loop is stuck.

``--bind`` is on the command line (Dockerfile CMD). Any setting here can be
overridden there or with ``GUNICORN_CMD_ARGS``.
"""

import os
import threading

workers = 2
worker_class = "gthread"
# Uploads waiting for the slot hold a thread each; the rest serve /health.
threads = 8
timeout = 60
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
# The heartbeat file goes to memory, not to the container's overlay /tmp, where
# a large upload being written can stall it (gunicorn docs, "Blocking OS calls").
if os.path.isdir("/dev/shm"):
    worker_tmp_dir = "/dev/shm"

#: Seconds an analysis may run before its worker is ended.
ANALYSIS_TIMEOUT = 600

_request = threading.local()


def is_analysis(req):
    return req.method == "POST" and req.path == "/upload"


def post_worker_init(worker):
    worker.analysis_slot = threading.Semaphore(1)


def _expire(worker, path):
    worker.log.critical("%s ran longer than %d s; ending worker %s",
                        path, ANALYSIS_TIMEOUT, worker.pid)
    os._exit(1)


def pre_request(worker, req):
    _request.held, _request.timer = False, None
    if not is_analysis(req):
        return
    worker.analysis_slot.acquire()
    _request.held = True
    timer = threading.Timer(ANALYSIS_TIMEOUT, _expire, (worker, req.path))
    timer.daemon = True
    timer.start()
    _request.timer = timer


def post_request(worker, req, environ, resp):
    # Also runs when pre_request raised, so it releases only what was taken.
    if getattr(_request, "timer", None) is not None:
        _request.timer.cancel()
        _request.timer = None
    if getattr(_request, "held", False):
        _request.held = False
        worker.analysis_slot.release()
