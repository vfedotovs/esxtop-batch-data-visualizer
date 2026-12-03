"""Output parity: the Python describe pipeline against the old bash scripts.

``legacy/bash/`` keeps the three bash/awk reports exactly as they were after
the capture-overview change (#41) and the per-run output directory (#40).
Each case runs the old script and the new thin wrapper in scratch directories,
with the same run directory argument, and requires the same exit status,
byte-identical stdout, the same files (the whole run directory tree) with the
same contents and, on success, the same stderr (bar grep's "stray \\"
warnings).

Known, intended differences are not asserted here: where bash exited 1 with
nothing on stderr (no answer at the prompt) Python now says why.

The physical-disk report has since grown (#47): ``eui.*``/``t10.*`` devices and
a MIN column. Its cases run with ``ESXTOP_PDISK_PREFIXES=naa.`` -- the bash
scope -- and the new MIN column is dropped from the console table before the
stdout comparison; the files in the run directory are compared as they are.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.describe_fixtures import edge_case_capture, synthetic_capture

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "quickstart.csv"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("awk") is None,
    reason="bash and awk are needed to run the legacy scripts",
)

SCRIPTS = ("describe_extop.sh", "describe_extop_web.sh", "describe_physical_disk.sh")
STRAY = re.compile(r"^grep: warning: stray \\ before .*\n", re.M)


def _legacy_pdisk_table(text):
    """Drop the MIN column (and its extra rule width) from a pdisk console table."""
    out, in_table = [], False
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\n")
        if body.startswith("DEVICE"):
            in_table = True
        if body and set(body) == {"-"} and len(body) == 77:
            body = "-" * 67
        elif in_table and body.startswith(("DEVICE", "naa.", "eui.", "t10.", "mpx.")):
            if body.startswith("DEVICE"):
                cells = ["DEVICE", "AVG ms", "MAX ms", "COLUMN"]
            else:
                cells = body.split()
                del cells[1]
            body = "  ".join(c.ljust(38) if k == 0 else c.rjust(9 if k < 3 else 8)
                             for k, c in enumerate(cells))
        elif in_table and body.startswith("  ") and body.endswith(("devices", "samples")):
            in_table = False
        out.append(body + line[len(line.rstrip("\n")):])
    return "".join(out)


def _run(script, csv_path, cwd, stdin, new=False):
    cwd.mkdir()
    env = dict(os.environ)
    env["ESXTOP_PDISK_PREFIXES"] = "naa."
    # The legacy scripts call `python3`; make it the interpreter running the
    # tests, and give the wrapper the same one.
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env["VIRTUAL_ENV"] = str(Path(sys.executable).parent.parent)
    proc = subprocess.run(["bash", str(script), str(csv_path), "run"], cwd=str(cwd), env=env,
                          input=stdin, capture_output=True, text=True, timeout=300)
    files = {str(p.relative_to(cwd)): p.read_bytes()
             for p in sorted(cwd.rglob("*")) if p.is_file()}
    stdout = proc.stdout
    if new and script.name == "describe_physical_disk.sh":
        stdout = _legacy_pdisk_table(stdout)
    return proc.returncode, stdout, STRAY.sub("", proc.stderr), files


def _captures(tmp):
    return {
        "quickstart": FIXTURE,
        "synthetic_us": synthetic_capture(tmp / "us.csv"),
        "synthetic_ms": synthetic_capture(tmp / "ms.csv", timestamps="ms", vms=2),
        "synthetic_iso": synthetic_capture(tmp / "iso.csv", timestamps="iso", vms=2),
        "edge_cases": edge_case_capture(tmp / "edge.csv"),
    }


CASES = [(name, script, answer)
         for name in ("quickstart", "synthetic_us", "synthetic_ms", "synthetic_iso", "edge_cases")
         for script in SCRIPTS
         for answer in (("y\n", "n\n", "maybe\n") if script == "describe_extop.sh" else ("y\n",))]


@pytest.mark.parametrize("name,script,answer", CASES)
def test_wrapper_matches_legacy_script(tmp_path, name, script, answer):
    csv_path = _captures(tmp_path)[name]

    old = _run(REPO / "legacy" / "bash" / script, csv_path, tmp_path / "old", answer)
    new = _run(REPO / "scripts" / script, csv_path, tmp_path / "new", answer, new=True)

    assert new[0] == old[0], (old[2], new[2])
    assert new[1] == old[1]
    assert sorted(new[3]) == sorted(old[3])
    for filename, content in old[3].items():
        assert new[3][filename] == content, filename
    if old[0] == 0:
        assert new[2] == old[2]


@pytest.mark.parametrize("script", SCRIPTS)
def test_error_cases_match_legacy(tmp_path, script):
    no_vmdk = tmp_path / "no_vmdk.csv"
    no_vmdk.write_text(
        '"(PDH-CSV 4.0) (UTC)(0)","\\\\h\\Physical Disk(naa.1)\\Average MilliSec/Write"\n'
        '"11/01/2026 10:00:00","1"\n', encoding="utf-8")
    header_only = tmp_path / "header_only.csv"
    header_only.write_text(
        '"(PDH-CSV 4.0) (UTC)(0)","\\\\h\\Virtual Disk(VM0:scsi0:0)\\Average MilliSec/Write"\n',
        encoding="utf-8")
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")

    for index, csv_path in enumerate((no_vmdk, header_only, empty, tmp_path / "missing.csv")):
        old = _run(REPO / "legacy" / "bash" / script, csv_path, tmp_path / f"o{index}", "y\n")
        new = _run(REPO / "scripts" / script, csv_path, tmp_path / f"n{index}", "y\n", new=True)
        assert (new[0], new[1], new[2]) == (old[0], old[1], old[2]), csv_path.name
        assert new[3] == old[3], csv_path.name
