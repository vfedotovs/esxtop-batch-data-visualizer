"""Run a command and report its wall time and peak resident set size.

Peak RSS is the child's ``ru_maxrss`` from :func:`os.wait4`, i.e. what
``/usr/bin/time -v`` reports as "Maximum resident set size", so it works on
hosts without GNU time. Linux reports kilobytes, macOS bytes.

    python benchmarks/measure.py [--json] -- esxtop-viz stats big.csv RUN_DIR

Prints ``wall_s=<seconds> peak_rss_mb=<MiB> exit=<code>`` on stderr (or one
JSON object with ``--json`` on stdout). The command's own output is passed
through untouched. Exits with the command's exit code.
"""

import argparse
import json
import os
import subprocess
import sys
import time


def measure(argv, stdout=None, stderr=None, env=None):
    """Run ``argv``; return ``(exit_code, wall_seconds, peak_rss_mib)``."""
    start = time.perf_counter()
    proc = subprocess.Popen(argv, stdout=stdout, stderr=stderr, env=env)
    _pid, status, usage = os.wait4(proc.pid, 0)
    wall = time.perf_counter() - start
    proc.returncode = os.waitstatus_to_exitcode(status)
    scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes vs KiB
    return proc.returncode, wall, usage.ru_maxrss * scale / (1024 * 1024)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command given")
    code, wall, rss = measure(command)
    if args.json:
        print(json.dumps({"exit": code, "wall_s": round(wall, 3),
                          "peak_rss_mb": round(rss, 1)}))
    else:
        print(f"wall_s={wall:.2f} peak_rss_mb={rss:.1f} exit={code}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
