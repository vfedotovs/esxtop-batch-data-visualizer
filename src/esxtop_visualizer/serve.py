"""A small HTTP server for one ``report.html`` (#92).

``serve_report`` publishes the interactive report (:mod:`html_report`) to a
browser, which is how it is read when it was written inside a container. It
answers exactly these paths, with ``GET`` and ``HEAD``:

* ``/`` and ``/report.html`` - the report, read again for every request, so a
  regenerated report shows on reload;
* ``/health`` - ``{"status": "healthy"}``, for the image ``HEALTHCHECK``.

Everything else is a 404. Request paths are compared, never turned into file
names, so no other file can be served: the capture may lie next to the report
and identifies real hosts. There is no authentication, hence the loopback
default address.
"""

import json
import os
import signal
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, TextIO, Union

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080

_REPORT_PATHS = ("/", "/report.html")
_TEXT = "text/plain; charset=utf-8"


class _Stopped(Exception):
    """Ends ``serve_forever`` after :meth:`_ReportServer.request_stop`."""


class _ReportServer(ThreadingHTTPServer):
    """Serves the file ``report_path``; open connections never delay the exit."""

    def __init__(self, address, report_path: str) -> None:
        self.report_path = report_path
        self._stop_requested = False
        super().__init__(address, _ReportHandler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind also looks up the host's DNS name, which is
        # not needed here and can take seconds in a container without DNS.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def request_stop(self) -> None:
        """Make ``serve_forever`` raise :class:`_Stopped` at its next poll.

        Safe in a signal handler. ``shutdown()`` is not: it waits for
        ``serve_forever``, which the handler is interrupting. Only a flag is
        set, because the interrupted code may hold any lock.
        """
        self._stop_requested = True

    def service_actions(self) -> None:
        if self._stop_requested:
            raise _Stopped

    def handle_error(self, request, client_address) -> None:
        # The request handler deals with errors of the report file itself, so
        # an OSError here is the connection: the browser went away. No fault.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class _ReportHandler(BaseHTTPRequestHandler):

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in _REPORT_PATHS:
            self._send_report()
        elif path == "/health":
            self._send(200, "application/json", json.dumps({"status": "healthy"}).encode())
        else:
            self._send(404, _TEXT, b"Not found\n")

    do_HEAD = do_GET  # _send leaves the body out

    def _send_report(self) -> None:
        try:
            with open(self.server.report_path, "rb") as handle:
                body = handle.read()
        except OSError:
            # Without the reason: it would contain the path.
            self._send(404, _TEXT, b"The report does not exist or cannot be read\n")
            return
        self._send(200, "text/html; charset=utf-8", body)

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format, *args) -> None:
        """No access log: the health check alone would fill it."""


def make_server(report_path: Union[str, "os.PathLike[str]"], host: str = DEFAULT_HOST,
                port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server for ``report_path``, bound but not yet serving.

    Port 0 takes any free port; ``server.server_port`` is the real one. Raises
    ``OSError`` when the address cannot be bound. The report need not exist
    yet: requests for it are answered with 404 until it does.
    """
    return _ReportServer((host, port), os.path.abspath(report_path))


def serve_report(report_path: Union[str, "os.PathLike[str]"], host: str = DEFAULT_HOST,
                 port: int = DEFAULT_PORT, out: Optional[TextIO] = None) -> int:
    """Serve ``report_path`` until SIGINT or SIGTERM, then return 0.

    The URL is printed to ``out`` (default: stderr) once the socket is bound.
    Raises ``OSError`` when it cannot be. Outside the main thread Python allows
    no signal handlers, so there the signals are left to the caller.
    """
    server = make_server(report_path, host, port)
    previous = {}
    try:
        # SIGTERM would not even terminate PID 1 of a container without a
        # handler: the kernel does not apply default actions to it.
        for number in (signal.SIGINT, signal.SIGTERM):
            try:
                previous[number] = signal.signal(number, lambda *_: server.request_stop())
            except ValueError:  # not in the main thread
                break
        print(_announcement(server, host), file=sys.stderr if out is None else out, flush=True)
        server.serve_forever()
    except _Stopped:
        pass
    finally:
        server.server_close()
        for number, handler in previous.items():
            # None: the handler was not installed from Python.
            signal.signal(number, signal.SIG_DFL if handler is None else handler)
    return 0


def _announcement(server: ThreadingHTTPServer, host: str) -> str:
    """The startup message, with a URL that can be opened."""
    everywhere = server.server_address[0] == "0.0.0.0"
    text = "Serving the report on http://%s:%d/ (Ctrl-C to stop)" % (
        "localhost" if everywhere else host, server.server_port)
    if everywhere:
        text += "\nIn a container, open the port it is published on instead."
    return text
