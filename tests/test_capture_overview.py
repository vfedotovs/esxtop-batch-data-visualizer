"""
Tests for esxtop_visualizer.summary.capture_overview and its CLI/script users.

The describe scripts used to build the capture overview with four full-file
``cat | tr | grep/awk`` passes. These tests pin the Python replacement: same
hostname and sample count on valid captures, the extractor's timestamp
formats, no dependence on GNU ``date`` or the locale, and a single read.
"""

import builtins
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from esxtop_visualizer.extractor import NoSamplesError  # noqa: E402
from esxtop_visualizer import summary  # noqa: E402
from esxtop_visualizer.summary import capture_overview  # noqa: E402

CLI = ROOT / "scripts" / "capture_overview.py"


def header(host="esx01"):
    return ('"(PDH-CSV 4.0) (UTC)(0)",'
            '"\\\\%s\\Virtual Disk(vm1:scsi0:0)\\Average MilliSec/Write",'
            '"\\\\%s\\Virtual Disk(vm1:scsi0:0)\\Commands/sec"' % (host, host))


def write_capture(path, timestamps, host="esx01"):
    lines = [header(host)]
    for n, ts in enumerate(timestamps):
        lines.append('"%s","%s","%s"' % (ts, n + 1, (n + 1) * 10))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


US = ["10/03/2025 12:00:00", "10/03/2025 12:00:02", "10/03/2025 12:00:04"]
MILLIS = ["10/03/2025 12:00:00.000", "10/03/2025 12:00:02.500",
          "10/03/2025 12:00:05.250"]
ISO = ["2025-10-03T12:00:00Z", "2025-10-03T12:00:02Z", "2025-10-03T12:00:04Z"]


# --------------------------------------------------------------------------
# Timestamp formats (same as the extractor) -- US, millisecond and ISO
# --------------------------------------------------------------------------

def test_overview_on_us_fixture(tmp_path):
    overview = capture_overview(write_capture(tmp_path / "c.csv", US))

    assert overview.hostnames == ["esx01"]
    assert overview.sample_count == 3
    assert overview.first_timestamp == datetime(2025, 10, 3, 12, 0, 0)
    assert overview.last_timestamp == datetime(2025, 10, 3, 12, 0, 4)
    assert overview.first_text == "10/03/2025 12:00:00"
    assert overview.last_text == "10/03/2025 12:00:04"
    assert overview.duration_seconds == 4
    assert overview.sample_interval_seconds == 2


def test_overview_on_millisecond_fixture(tmp_path):
    overview = capture_overview(write_capture(tmp_path / "c.csv", MILLIS))

    assert overview.sample_count == 3
    assert overview.first_timestamp == datetime(2025, 10, 3, 12, 0, 0)
    assert overview.last_timestamp == datetime(2025, 10, 3, 12, 0, 5, 250000)
    assert overview.duration_seconds == pytest.approx(5.25)
    assert overview.sample_interval_seconds == pytest.approx(2.625)
    assert overview.last_text == "10/03/2025 12:00:05.250"


def test_overview_on_iso_fixture(tmp_path):
    overview = capture_overview(write_capture(tmp_path / "c.csv", ISO))

    assert overview.sample_count == 3
    assert overview.first_timestamp == datetime(2025, 10, 3, 12, 0, 0)
    assert overview.duration_seconds == 4
    assert overview.first_text == "2025-10-03T12:00:00Z"


def test_overview_accepts_the_formats_the_extractor_accepts(tmp_path):
    """Mixed spellings in one file all count, in file order."""
    stamps = ["10/03/2025 12:00:00", "2025-10-03 12:00:05",
              "10/03/2025 12:00:10.500"]
    overview = capture_overview(write_capture(tmp_path / "c.csv", stamps))

    assert overview.sample_count == 3
    assert overview.duration_seconds == pytest.approx(10.5)


def test_us_timestamps_are_month_first_regardless_of_locale(tmp_path):
    """08/12/2024 is 12 August, never 8 December (the old `date -d` problem)."""
    csv_path = write_capture(tmp_path / "c.csv",
                             ["08/12/2024 00:00:00", "08/12/2024 01:00:00"])

    overview = capture_overview(csv_path)

    assert overview.first_timestamp == datetime(2024, 8, 12, 0, 0, 0)
    assert overview.duration_seconds == 3600


# --------------------------------------------------------------------------
# Hostnames, sample count, edge cases
# --------------------------------------------------------------------------

def test_hostnames_are_distinct_in_header_order(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text(
        '"(PDH-CSV 4.0) (UTC)(0)",'
        '"\\\\esx-b\\Virtual Disk(vm1)\\Commands/sec",'
        '"\\\\esx-a\\Virtual Disk(vm2)\\Commands/sec",'
        '"\\\\esx-b\\Virtual Disk(vm3)\\Commands/sec"\n'
        '"10/03/2025 12:00:00","1","2","3"\n',
        encoding="utf-8")

    assert capture_overview(str(path)).hostnames == ["esx-b", "esx-a"]


def test_unquoted_cells_and_blank_lines(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text(
        header() + "\n"
        "10/03/2025 12:00:00,1,2\n"
        "\n"
        "10/03/2025 12:00:30,1,2\n"
        "\n",
        encoding="utf-8")

    overview = capture_overview(str(path))

    assert overview.sample_count == 2
    assert overview.duration_seconds == 30


def test_timestamp_need_not_be_the_first_column(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text(
        '"(PDH-CSV 4.0) (UTC)(0)","\\\\esx01\\Virtual Disk(vm1)\\Commands/sec"\n'
        '"1","10/03/2025 12:00:00"\n'
        '"2","10/03/2025 12:01:00"\n',
        encoding="utf-8")

    overview = capture_overview(str(path))

    assert overview.sample_count == 2
    assert overview.duration_seconds == 60


def test_rows_without_a_timestamp_are_not_counted(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text(
        header() + "\n"
        '"junk","1","2"\n'
        '"10/03/2025 12:00:00","1","2"\n'
        '"not a time","1","2"\n'
        '"10/03/2025 12:00:09","1","2"\n',
        encoding="utf-8")

    overview = capture_overview(str(path))

    assert overview.sample_count == 2
    assert overview.duration_seconds == 9


def test_single_sample_has_zero_duration_and_no_spacing(tmp_path):
    overview = capture_overview(write_capture(tmp_path / "c.csv", US[:1]))

    assert overview.sample_count == 1
    assert overview.duration_seconds == 0
    assert overview.sample_interval_seconds is None


def test_no_recognised_timestamps_raises(tmp_path):
    csv_path = write_capture(tmp_path / "c.csv", ["Oct 3 2025 noon", "later"])

    with pytest.raises(NoSamplesError) as excinfo:
        capture_overview(csv_path)

    assert "No data points" in str(excinfo.value)
    assert "Oct 3 2025 noon" in str(excinfo.value)


def test_header_only_file_raises(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text(header() + "\n", encoding="utf-8")

    with pytest.raises(NoSamplesError):
        capture_overview(str(path))


def test_empty_file_raises_value_error(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text("", encoding="utf-8")

    with pytest.raises(ValueError):
        capture_overview(str(path))


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        capture_overview(str(tmp_path / "nope.csv"))


def test_as_dict_is_json_serialisable(tmp_path):
    overview = capture_overview(write_capture(tmp_path / "c.csv", US))

    data = json.loads(json.dumps(overview.as_dict()))

    assert data["hostnames"] == ["esx01"]
    assert data["sample_count"] == 3
    assert data["first_timestamp"] == "10/03/2025 12:00:00"
    assert data["duration_seconds"] == 4


# --------------------------------------------------------------------------
# One pass, header and timestamp column only
# --------------------------------------------------------------------------

def test_file_is_opened_once(tmp_path, monkeypatch):
    csv_path = write_capture(tmp_path / "c.csv", US)
    opened = []
    real_open = builtins.open

    def counting_open(file, *args, **kwargs):
        if str(file) == csv_path:
            opened.append(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", counting_open)

    capture_overview(csv_path)

    assert len(opened) == 1


def test_data_cells_past_the_timestamp_column_are_not_parsed(tmp_path, monkeypatch):
    """Only the timestamp column is read per row: no csv.reader for fast rows."""
    csv_path = write_capture(tmp_path / "c.csv", US * 50)
    calls = []
    real_reader = summary.csv.reader

    def counting_reader(*args, **kwargs):
        calls.append(1)
        return real_reader(*args, **kwargs)

    monkeypatch.setattr(summary.csv, "reader", counting_reader)

    overview = capture_overview(csv_path)

    assert overview.sample_count == 150
    # header + the one row used to find the timestamp column
    assert len(calls) == 2


# --------------------------------------------------------------------------
# Matches the previous shell overview on valid fixtures
# --------------------------------------------------------------------------

OLD_HOSTNAME = ("tr ',' '\\n' < \"$1\" | tr -d ' ' | awk -F '\\\\' '{print $3}' "
                "| uniq | tr '\\n' ' '")
OLD_COUNT = ("tr ',' '\\n' < \"$1\" | grep -cE "
             "'^\"?[0-9]{1,2}/[0-9]{1,2}/[0-9]{4} [0-9:.]+\"?[[:space:]]*$' || true")


def old_shell(script, csv_path):
    out = subprocess.run(["bash", "-c", script, "bash", csv_path],
                         capture_output=True, text=True)
    return out.stdout.strip()


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
@pytest.mark.parametrize("stamps", [US, MILLIS], ids=["us", "millis"])
def test_hostname_and_count_match_previous_shell_overview(tmp_path, stamps):
    csv_path = write_capture(tmp_path / "c.csv", stamps, host="esx01.example.com")

    overview = capture_overview(csv_path)

    assert " ".join(overview.hostnames) == old_shell(OLD_HOSTNAME, csv_path)
    assert str(overview.sample_count) == old_shell(OLD_COUNT, csv_path)


def test_quickstart_fixture_matches_describe_output():
    overview = capture_overview(str(ROOT / "tests" / "fixtures" / "quickstart.csv"))

    assert overview.hostnames == ["esx01.example.com"]
    assert overview.sample_count == 4
    assert overview.duration_seconds == 15


# --------------------------------------------------------------------------
# CLI and describe scripts: no GNU date, no locale
# --------------------------------------------------------------------------

def run_cli(*args, env=None):
    return subprocess.run([sys.executable, str(CLI), *args],
                          capture_output=True, text=True, env=env)


def test_cli_prints_tab_separated_fields(tmp_path):
    result = run_cli(write_capture(tmp_path / "c.csv", MILLIS))

    assert result.returncode == 0, result.stderr
    fields = dict(line.split("\t", 1) for line in result.stdout.splitlines())
    assert fields["hostnames"] == "esx01"
    assert fields["sample_count"] == "3"
    assert fields["first_text"] == "10/03/2025 12:00:00.000"
    assert fields["last_text"] == "10/03/2025 12:00:05.250"
    assert fields["duration_seconds"] == "5"


def test_cli_json(tmp_path):
    result = run_cli(write_capture(tmp_path / "c.csv", ISO), "--json")

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["sample_count"] == 3
    assert data["duration_seconds"] == 4


def test_cli_exits_non_zero_without_samples(tmp_path):
    result = run_cli(write_capture(tmp_path / "c.csv", ["nope"]))

    assert result.returncode != 0
    assert "No data points" in result.stderr
    assert result.stdout == ""


def test_cli_exits_non_zero_for_missing_file(tmp_path):
    result = run_cli(str(tmp_path / "missing.csv"))

    assert result.returncode != 0
    assert "not found" in result.stderr


def test_cli_needs_no_gnu_date_and_ignores_locale(tmp_path):
    """Runs with an empty PATH and a foreign locale: no `date`, same answer."""
    env = {"PATH": str(tmp_path / "empty"), "LC_ALL": "de_DE.UTF-8",
           "LANG": "de_DE.UTF-8"}
    csv_path = write_capture(tmp_path / "c.csv",
                             ["08/12/2024 00:00:00", "08/12/2024 00:10:00"])

    result = run_cli(csv_path, "--json", env=env)

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["first_timestamp"] == "08/12/2024 00:00:00"
    assert data["duration_seconds"] == 600


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
@pytest.mark.parametrize("script", ["describe_extop_web.sh", "describe_extop.sh"])
def test_describe_scripts_show_the_python_overview(tmp_path, script):
    csv_path = write_capture(tmp_path / "c.csv", MILLIS, host="esx01.example.com")
    env = dict(os.environ, LC_ALL="de_DE.UTF-8")

    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / script), csv_path],
        capture_output=True, text=True, cwd=tmp_path, env=env, input="n\n")

    out = result.stdout
    assert "esx01.example.com" in out
    assert "10/03/2025 12:00:00.000" in out
    assert "10/03/2025 12:00:05.250" in out
    assert "5 seconds" in out
    count_line = [l for l in out.splitlines()
                  if "Data points" in l or "Data Point Count" in l][0]
    assert count_line.split(":")[-1].strip() == "3"


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash required")
@pytest.mark.parametrize("script", ["describe_extop_web.sh", "describe_extop.sh"])
def test_describe_scripts_do_not_scan_the_file_with_shell_tools(script):
    text = (ROOT / "scripts" / script).read_text()

    # The scripts are thin wrappers over esxtop-viz (#42); the overview they
    # print comes from capture_overview() inside esxtop_visualizer.describe.
    assert "esxtop-viz" in text
    describe_py = (ROOT / "src" / "esxtop_visualizer" / "describe.py").read_text()
    assert "from .summary import CaptureOverview, capture_overview" in describe_py
    assert "TS_GREP_RE" not in text
    assert "timestamp_epoch" not in text
    assert "date -d" not in text
