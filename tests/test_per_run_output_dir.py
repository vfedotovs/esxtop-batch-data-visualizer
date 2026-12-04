"""Report-only runs write a per-run directory, not two files per column.

Covers issue #40 (backlog D1b): the describe scripts used to leave a
``col_<n>.data`` and ``col_<n>.meta`` per column in the working directory (about
69,000 files on a 34,000-column capture). They now write
``<run_dir>/<vm>/<vmdk>/<category>.txt`` and
``<run_dir>/devices/<device>/<category>.txt`` plus one all-instances table per
category, and nothing else.

The scripts are thin wrappers over ``esxtop-viz`` (``esxtop_visualizer.describe``),
so the script-level tests below exercise the Python pipeline end to end; the
bash originals are covered byte-for-byte by ``tests/test_describe_parity.py``.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from esxtop_visualizer import report
from esxtop_visualizer.report import ReportRow
from tests.conftest import (
    STATS_SERIES,
    expected_stats,
    stats_instance,
    write_csv,
    write_stats_csv,
)

REPO_ROOT = Path(__file__).parent.parent
SCRIPTS = REPO_ROOT / "scripts"
WEB = SCRIPTS / "describe_extop_web.sh"
CLI = SCRIPTS / "describe_extop.sh"
PDISK = SCRIPTS / "describe_physical_disk.sh"
BATCH = SCRIPTS / "extract_columns_batch.py"
WRITE_REPORT = SCRIPTS / "write_category_report.py"

needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None, reason="bash is required to run scripts/*.sh"
)

ANSI = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def run(command, cwd, stdin="y\n", env=None):
    return subprocess.run(
        [str(c) for c in command],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        input=stdin,
        timeout=300,
        env={**os.environ, **(env or {})},
    )


def files_under(root):
    return sorted(
        str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file()
    )


def parse_instance_file(path):
    fields = {}
    for line in Path(path).read_text().splitlines():
        key, _sep, value = line.partition(": ")
        fields[key] = value
    return fields


# --------------------------------------------------------------------------
# esxtop_visualizer.report: the layout
# --------------------------------------------------------------------------

def test_vmdk_instance_path_is_vm_vmdk_category():
    path = report.instance_path("vm1:scsi0:1", "Average MilliSec/Write")
    assert Path(path).parts == ("vm1", "scsi0_1", "Average_MilliSec_Write.txt")


def test_vm_rollup_path_sits_beside_its_vmdks():
    path = report.instance_path("vm1", "Commands/sec")
    assert Path(path).parts == ("vm1", "rollup", "Commands_sec.txt")


def test_device_path_is_under_devices():
    path = report.instance_path(
        "naa.60050000", "Average Driver MilliSec/Read", kind=report.KIND_DEVICE
    )
    assert Path(path).parts == (
        "devices", "naa.60050000", "Average_Driver_MilliSec_Read.txt",
    )


def test_chart_and_text_share_a_directory():
    png = report.instance_path("vm1:scsi0:0", "Reads/sec", ext="png")
    txt = report.instance_path("vm1:scsi0:0", "Reads/sec", ext="txt")
    assert os.path.dirname(png) == os.path.dirname(txt)
    assert png.endswith("Reads_sec.png")


def test_vm_name_with_colons_keeps_the_vmdk_split():
    # Only a trailing scsiC:T is the VMDK; the rest belongs to the VM name.
    assert report.split_instance("a:b:scsi1:2") == ("a:b", "scsi1:2")
    assert report.split_instance("plain") == ("plain", None)


@pytest.mark.parametrize(
    "hostile",
    ["../../etc/passwd", "/abs/path", "a/b", "..", ".", "", "..\\win", "x\x00y"],
)
def test_hostile_names_cannot_leave_the_run_directory(tmp_path, hostile):
    row = ReportRow(1.0, "1", "2", "3", "7", hostile, "4")
    run_dir = tmp_path / "run"
    paths = report.write_category_report(str(run_dir), hostile, [row], top=5)

    for relative in paths:
        resolved = (run_dir / relative).resolve()
        assert str(resolved).startswith(str(run_dir.resolve()) + os.sep), relative
    assert sorted(p.name for p in tmp_path.iterdir()) == ["run"]


def test_safe_component_matches_what_the_web_download_route_accepts():
    secure_filename = pytest.importorskip("werkzeug.utils").secure_filename
    for name in ["Average MilliSec/Write", "scsi0:1", "naa.6005", "%% Ready",
                 "..hidden", "_x_", "a b", "VM-01_x"]:
        safe = report.safe_component(name)
        assert secure_filename(safe) == safe, (name, safe)


def test_colliding_names_do_not_overwrite_each_other(tmp_path):
    # "a/b" and "a:b" both sanitise to "a_b".
    rows = [
        ReportRow(2.0, "1", "5", "9", "1", "a/b", "3"),
        ReportRow(1.0, "1", "4", "9", "2", "a:b", "3"),
    ]
    report.write_category_report(str(tmp_path), "Cat", rows, top=5)
    contents = {
        parse_instance_file(tmp_path / p)["Instance"]
        for p in files_under(tmp_path) if p != "Cat.txt"
    }
    assert contents == {"a/b", "a:b"}


# --------------------------------------------------------------------------
# esxtop_visualizer.report: what is written
# --------------------------------------------------------------------------

def _rows(n, no_data=0):
    rows = [
        ReportRow(float(i), "0.0000", "%.4f" % i, "%.4f" % (i + 1), str(i),
                  "vm%d:scsi0:0" % i, "10")
        for i in range(1, n + 1)
    ]
    rows += [ReportRow(-1.0, "n/a", "n/a", "n/a", str(1000 + i),
                       "dead%d:scsi0:0" % i, "0") for i in range(no_data)]
    return rows


def test_category_table_lists_every_instance_worst_first(tmp_path):
    report.write_category_report(str(tmp_path), "Average MilliSec/Write",
                                 _rows(30, no_data=2), top=3)
    lines = (tmp_path / "Average_MilliSec_Write.txt").read_text().splitlines()

    assert lines[0] == "Category: Average MilliSec/Write"
    body = lines[2:]
    assert len(body) == 32
    assert body[0].split()[0] == "vm30:scsi0:0"
    assert [line.split()[0] for line in body[-2:]] == ["dead0:scsi0:0", "dead1:scsi0:0"] \
        or {line.split()[0] for line in body[-2:]} == {"dead0:scsi0:0", "dead1:scsi0:0"}


def test_only_the_worst_top_instances_get_their_own_file(tmp_path):
    paths = report.write_category_report(str(tmp_path), "Cat", _rows(30, no_data=2),
                                         top=3)
    assert len(paths) == 1 + 3
    assert files_under(tmp_path) == sorted(
        ["Cat.txt"] + ["vm%d/scsi0_0/Cat.txt" % i for i in (30, 29, 28)]
    )


def test_top_zero_writes_every_instance_with_data(tmp_path):
    report.write_category_report(str(tmp_path), "Cat", _rows(12, no_data=2), top=0)
    assert len(files_under(tmp_path)) == 1 + 12   # no-data instances: table only


def test_instance_file_carries_the_statistics(tmp_path):
    row = ReportRow(2.5, "0.5000", "2.5000", "9.0000", "42", "vm1:scsi0:1", "7")
    report.write_category_report(str(tmp_path), "Average MilliSec/Read", [row])
    fields = parse_instance_file(tmp_path / "vm1/scsi0_1/Average_MilliSec_Read.txt")
    assert fields == {
        "Category": "Average MilliSec/Read", "Instance": "vm1:scsi0:1",
        "Column": "42", "Min": "0.5000", "Avg": "2.5000", "Max": "9.0000",
        "Samples": "7",
    }


def test_index_lists_the_run_files_itself_included(tmp_path):
    report.write_category_report(str(tmp_path), "Cat", _rows(2), top=1)
    files = report.write_index(str(tmp_path), "/some/dir/cap.csv")
    text = (tmp_path / "index.txt").read_text()
    assert "index.txt" in files and files == report.list_run_files(str(tmp_path))
    assert "Files: %d" % len(files) in text and "Capture: cap.csv" in text
    assert "Cat.txt" in text.splitlines()


def test_parse_rows_rejects_malformed_lines():
    with pytest.raises(ValueError, match="7 tab separated"):
        report.parse_rows(["1\t2\t3\n"])
    with pytest.raises(ValueError, match="not a number"):
        report.parse_rows(["x\t1\t2\t3\t4\tvm\t5\n"])
    assert report.parse_rows(["\n", "  \n"]) == []


def test_write_category_report_cli(tmp_path):
    rows = tmp_path / "rows.tsv"
    rows.write_text("5.0\t1\t5.0\t9\t3\tvm1:scsi0:0\t4\n")
    proc = run([sys.executable, WRITE_REPORT, "--run-dir", tmp_path / "r",
                "--category", "Cat", rows], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert files_under(tmp_path / "r") == ["Cat.txt", "vm1/scsi0_0/Cat.txt"]

    bad = tmp_path / "bad.tsv"
    bad.write_text("oops\n")
    proc = run([sys.executable, WRITE_REPORT, "--run-dir", tmp_path / "r2",
                "--category", "Cat", bad], tmp_path)
    assert proc.returncode == 1 and "Error:" in proc.stderr
    assert not (tmp_path / "r2").exists()


# --------------------------------------------------------------------------
# extract_columns_batch.py: report-only means no per-column files
# --------------------------------------------------------------------------

def test_batch_extract_no_save_writes_only_the_stats(tmp_path):
    csv_path = write_csv(tmp_path / "c.csv", ["Virtual Disk(vm1)\\Commands/sec"] * 3)
    stats = tmp_path / "stats.tsv"
    proc = run([sys.executable, BATCH, "--quiet", "--no-save", "--stats", stats,
                csv_path, 1, 2, 3], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert files_under(tmp_path) == ["c.csv", "stats.tsv"]
    assert len(stats.read_text().splitlines()) == 3


def test_batch_extract_no_save_needs_stats(tmp_path):
    csv_path = write_csv(tmp_path / "c.csv", ["Virtual Disk(vm1)\\Commands/sec"])
    proc = run([sys.executable, BATCH, "--no-save", csv_path, 1], tmp_path)
    assert proc.returncode != 0 and "--stats" in proc.stdout
    assert files_under(tmp_path) == ["c.csv"]


def test_batch_extract_still_saves_columns_when_asked(tmp_path):
    csv_path = write_csv(tmp_path / "c.csv", ["Virtual Disk(vm1)\\Commands/sec"] * 2)
    proc = run([sys.executable, BATCH, "--quiet", csv_path, 1, 2], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert {"col_1.data", "col_1.meta", "col_2.data"} <= set(files_under(tmp_path))

    proc = run([sys.executable, BATCH, "--quiet", "--output-dir", "out", csv_path, 1],
               tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert files_under(tmp_path / "out") == ["col_1.data", "col_1.meta"]


# --------------------------------------------------------------------------
# The describe scripts
# --------------------------------------------------------------------------

def wide_capture(path, vms=120):
    """``vms`` VMs x 3 VMDKs x 3 counters, rollups, and 4 physical disks."""
    counters = ["Average MilliSec/Read", "Average MilliSec/Write", "Commands/sec"]
    tails = []
    for v in range(vms):
        for instance in ["vm%d" % v] + ["vm%d:scsi0:%d" % (v, d) for d in range(3)]:
            tails += ["Virtual Disk(%s)\\%s" % (instance, c) for c in counters]
    for n in range(4):
        tails += ["Physical Disk SCSI Device(naa.6005%04d)\\%s" % (n, c)
                  for c in ("Average Driver MilliSec/Read",
                            "Average Driver MilliSec/Write")]
    write_csv(path, tails, rows=3)
    return len(tails)


@pytest.fixture(scope="module")
def wide_run(tmp_path_factory):
    """Every script run once on a wide capture, from an otherwise empty cwd."""
    base = tmp_path_factory.mktemp("wide")
    csv_path = base / "wide.csv"
    columns = wide_capture(csv_path)
    results = {}
    for name, script in (("web", WEB), ("cli", CLI), ("pdisk", PDISK)):
        cwd = base / name
        cwd.mkdir()
        results[name] = (cwd, run(["bash", script, csv_path, cwd.parent / (name + "_run")],
                                  cwd))
    return base, columns, results


@needs_bash
@pytest.mark.parametrize("name", ["web", "cli", "pdisk"])
def test_report_run_leaves_the_cwd_empty(wide_run, name):
    _base, _columns, results = wide_run
    cwd, proc = results[name]
    assert proc.returncode == 0, proc.stderr
    assert files_under(cwd) == [], "report-only run wrote into the cwd"
    assert not list(Path(cwd).glob("col_*")) and not list(Path(cwd).glob("*_col_ids"))


@needs_bash
def test_default_run_dir_is_one_fresh_directory_in_the_cwd(tmp_path):
    csv_path = write_stats_csv(tmp_path / "stats.csv")
    workdir = tmp_path / "w"
    workdir.mkdir()
    proc = run(["bash", WEB, csv_path], workdir)
    assert proc.returncode == 0, proc.stderr

    entries = [p.name for p in workdir.iterdir()]
    assert len(entries) == 1 and re.fullmatch(r"stats_report_\d{8}-\d{6}", entries[0])
    assert "Results written to %s" % entries[0] in proc.stdout


@needs_bash
def test_run_dir_may_come_from_the_environment(tmp_path):
    csv_path = write_stats_csv(tmp_path / "stats.csv")
    workdir = tmp_path / "w"
    workdir.mkdir()
    proc = run(["bash", WEB, csv_path], workdir,
               env={"ESXTOP_RUN_DIR": str(tmp_path / "from_env")})
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "from_env" / "Average_MilliSec_Write.txt").is_file()
    assert files_under(workdir) == []


@needs_bash
def test_wide_capture_writes_per_category_outputs_not_per_column(wide_run):
    base, columns, _results = wide_run
    assert columns > 1400
    for name in ("web", "cli", "pdisk"):
        count = len(files_under(base / (name + "_run")))
        # The old layout wrote 2 files per extracted column (>2,800 here).
        assert 0 < count < 200, (name, count)
    # Sanity: the web run covers all three VMDK counters and both vm levels.
    assert (base / "web_run" / "Commands_sec.txt").is_file()


@needs_bash
def test_outputs_use_the_vm_vmdk_category_layout(wide_run):
    base, _columns, _results = wide_run
    web = base / "web_run"
    found = files_under(web)

    assert "index.txt" in found
    for category in ("Average_MilliSec_Read", "Average_MilliSec_Write", "Commands_sec"):
        assert category + ".txt" in found
    instance_files = [f for f in found if f.count("/") == 2]
    assert instance_files
    for relative in instance_files:
        vm, vmdk, name = relative.split("/")
        assert re.fullmatch(r"vm\d+", vm)
        assert re.fullmatch(r"scsi0_\d|rollup", vmdk)
        assert name.endswith(".txt")

    devices = files_under(base / "pdisk_run")
    assert "Average_Driver_MilliSec_Read.txt" in devices
    assert any(re.fullmatch(r"devices/naa\.6005\d{4}/Average_Driver_MilliSec_(Read|Write)\.txt", f)
               for f in devices)


@needs_bash
def test_cli_and_web_write_the_same_layout_for_the_same_counters(wide_run):
    base, _columns, _results = wide_run
    web = {f for f in files_under(base / "web_run") if f != "index.txt"}
    cli = {f for f in files_under(base / "cli_run") if f != "index.txt"}
    # describe_extop.sh reports the two latency counters; web reports all three.
    assert cli and cli <= web
    assert {f for f in web if "Commands_sec" not in f} == cli


@needs_bash
def test_table_content_is_preserved(tmp_path):
    csv_path = write_stats_csv(tmp_path / "stats.csv")
    run_dir = tmp_path / "run"
    proc = run(["bash", WEB, csv_path, run_dir], tmp_path)
    assert proc.returncode == 0, proc.stderr

    table = (run_dir / "Average_MilliSec_Write.txt").read_text().splitlines()
    rows = {line.split()[0]: line.split() for line in table[2:]}
    for vm, vmdk, counter, samples in STATS_SERIES:
        if counter != "Average MilliSec/Write":
            continue
        instance = stats_instance(vm, vmdk)
        low, high, avg = expected_stats(samples)
        _name, minimum, average, maximum = rows[instance][:4]
        assert float(minimum) == pytest.approx(low, abs=1e-3)
        assert float(maximum) == pytest.approx(high, abs=1e-3)
        assert float(average) == pytest.approx(avg, abs=1e-3)

        path = run_dir / report.instance_path(instance, counter)
        assert path.is_file()
        fields = parse_instance_file(path)
        assert float(fields["Avg"]) == pytest.approx(avg, abs=1e-3)
        assert fields["Instance"] == instance

    # The console report still prints the same table, SCSI names included.
    out = ANSI.sub("", proc.stdout)
    assert "vm1:scsi0:1" in out and "SCOPE" in out


@needs_bash
def test_console_report_is_unchanged_apart_from_the_footer(tmp_path):
    csv_path = write_stats_csv(tmp_path / "stats.csv")
    proc = run(["bash", WEB, csv_path, tmp_path / "run"], tmp_path)
    out = ANSI.sub("", proc.stdout)
    assert "VIRTUAL MACHINES ON HOST DURING CAPTURE" in out
    assert re.search(r"Found \d+ VM VMDK stat categories", out)
    assert out.rstrip().endswith("(%d files)" % len(files_under(tmp_path / "run")))


@needs_bash
def test_cli_script_reports_columns_instead_of_data_files(tmp_path):
    csv_path = tmp_path / "wide.csv"
    wide_capture(csv_path, vms=2)
    proc = run(["bash", CLI, csv_path, tmp_path / "run"], tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert ".data" not in proc.stdout
    # write_csv makes the value of column i in data row r equal to i + r.
    assert re.search(r"VMDK: vm0:scsi0:0\s+Column: \d+\s+Average: \d+\.\d{4}\s+Max: \d+\.\d{4}",
                     proc.stdout)
    assert "SCSI Write Latency Summary" in proc.stdout


@needs_bash
def test_report_top_is_configurable(tmp_path):
    csv_path = tmp_path / "wide.csv"
    wide_capture(csv_path, vms=10)
    small, everything = tmp_path / "small", tmp_path / "all"
    assert run(["bash", WEB, csv_path, small], tmp_path,
               env={"ESXTOP_REPORT_TOP": "1"}).returncode == 0
    assert run(["bash", WEB, csv_path, everything], tmp_path,
               env={"ESXTOP_REPORT_TOP": "0"}).returncode == 0
    # 3 counters: index.txt + index.md + one table + one instance each,
    # vs. every instance (40 per counter).
    assert len(files_under(small)) == 2 + 3 + 3
    assert len(files_under(everything)) == 2 + 3 + 3 * 40


@needs_bash
def test_failed_run_creates_no_output_directory(tmp_path):
    csv_path = write_csv(tmp_path / "novm.csv", ["Memory\\Machine MBytes"])
    workdir = tmp_path / "w"
    workdir.mkdir()
    proc = run(["bash", WEB, csv_path, workdir / "run"], workdir)
    assert proc.returncode != 0
    assert files_under(workdir) == [] and not (workdir / "run").exists()
