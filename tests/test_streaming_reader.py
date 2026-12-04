"""Tests for the streaming, column-pruned reader (issue #62, backlog D9).

The reference below is the extractor as it was before #62 -- csv-tokenise
every row, keep an OrderedDict per column -- so "same output as before" is
checked against the old algorithm itself, on inputs built to hit every fast
path and every fallback.
"""

import csv
import io
import math
import random
import tracemalloc
from collections import OrderedDict
from datetime import datetime

import pytest

from esxtop_visualizer.extractor import (
    NoSamplesError,
    TimeSeriesData,
    extract_multiple_columns,
    numeric_samples,
    parse_timestamp,
    series_stats,
)
from esxtop_visualizer.reader import ColumnScanner, Progress, SampleTable, _fast_split

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "benchmarks"))
import gen_capture  # noqa: E402


def reference_extract(path, columns):
    """The pre-#62 extract_multiple_columns, minus its error wrapping.

    One deliberate difference: a column listed twice is read once. The old loop
    added each repeat's point again and counted it as a duplicate timestamp.
    """
    columns = list(OrderedDict.fromkeys(columns))
    series = {c: OrderedDict() for c in columns}
    dups = {c: 0 for c in columns}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.reader(handle):
            moment = next((m for m in map(parse_timestamp, row) if m is not None), None)
            if moment is None:
                continue
            for c in columns:
                try:
                    value = float(row[c])
                except (IndexError, ValueError):
                    value = None
                if moment in series[c]:
                    dups[c] += 1
                series[c][moment] = value
    return series, dups


def same(a, b):
    return a is b or a == b or (isinstance(a, float) and isinstance(b, float)
                                and math.isnan(a) and math.isnan(b))


def assert_matches_reference(path, columns):
    expected, dups = reference_extract(path, columns)
    got = extract_multiple_columns(path, columns, progress=False)
    assert list(got) == list(OrderedDict.fromkeys(columns))
    for c in got:
        assert got[c].duplicates == dups[c]
        want = list(expected[c].items())
        have = list(got[c].data.items())
        assert [m for m, _ in have] == [m for m, _ in want]
        assert all(same(x, y) for (_, x), (_, y) in zip(have, want)), c
        # the text form written to .data files
        assert [t for t, _ in got[c]] == [m.strftime("%m/%d/%Y %H:%M:%S") +
                                           (".%06d" % m.microsecond if m.microsecond else "")
                                           for m, _ in want]


def write(tmp_path, text, name="c.csv"):
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return str(path)


HEADER = '"(PDH-CSV 4.0) (UTC)(0)","\\\\h\\Virtual Disk(vm1:scsi0:0)\\A","\\\\h\\Virtual Disk(vm1:scsi0:0)\\B","\\\\h\\X\\C"\n'


@pytest.mark.parametrize("body", [
    # plain esxtop rows
    '"10/03/2025 12:00:00","1.5","2","3"\n"10/03/2025 12:00:02","4","5","6"\n',
    # CRLF, blanks, non-numeric, nan/inf cells
    '"10/03/2025 12:00:00","","x","nan"\r\n"10/03/2025 12:00:02","inf","-1e3"," 7 "\r\n',
    # cut-off row and an over-long row
    '"10/03/2025 12:00:00","1"\n"10/03/2025 12:00:02","1","2","3","4","5"\n',
    # unquoted rows, and a mix
    '10/03/2025 12:00:00,1,2,3\n"10/03/2025 12:00:02",4,"5",6\n',
    # embedded comma, escaped quote, quoted newline: csv fallback
    '"10/03/2025 12:00:00","1,5","2""","3"\n"10/03/2025 12:00:02","a\nb","8","9"\n'
    '"10/03/2025 12:00:04","a"",""b","1","2"\n',
    # blank lines, a row with no timestamp, timestamp not in column 0
    '\n"junk","1","2","3"\n\n"x","10/03/2025 12:00:00","2","3"\n',
    # duplicate timestamps in several spellings; fractional and ISO stamps
    '"10/03/2025 12:00:00","1","2","3"\n"2025-10-03T12:00:00","4","","6"\n'
    '"10/03/2025 12:00:00.000","7","8",""\n"10/03/2025 12:00:00.250","9","9","9"\n',
])
def test_matches_old_extractor(tmp_path, body):
    path = write(tmp_path, "\ufeff" + HEADER + body)
    for columns in ([1], [3, 1], [0, 1, 2, 3], [2, 2, 1]):
        assert_matches_reference(path, columns)


def test_matches_old_extractor_on_random_lines(tmp_path):
    rng = random.Random(62)
    cells = ['"1.5"', '""', '"x"', "7", '"a,b"', '"q""q"', '" 2 "', "", '"nan"', '"3e2"']
    lines = [HEADER.rstrip("\n")]
    for i in range(300):
        stamp = f'"10/03/2025 12:{i // 60 % 60:02d}:{i % 60:02d}"'
        n = rng.choice([1, 2, 3, 4, 6])
        lines.append(",".join([stamp] + [rng.choice(cells) for _ in range(n)]))
    path = write(tmp_path, "\n".join(lines) + "\n")
    assert_matches_reference(path, [1, 2, 3])
    assert_matches_reference(path, [3])


def test_matches_old_extractor_on_generated_capture(tmp_path):
    path = str(tmp_path / "gen.csv")
    gen_capture.write_capture(path, vms=4, rows=40)
    assert_matches_reference(path, list(range(1, 4 * 23 + 17)))


@pytest.mark.parametrize("line", [
    '"a","b","c"', 'a,b,c', '"a","b,c"', '"a"",""b"', '"a""b"', '"a",b', '""', "",
    '"a","","c"\r\n', 'a,,c\n', '"x"', '"a\n',
])
def test_fast_split_is_exact_or_declines(line):
    got = _fast_split(line, -1)
    if got is not None:
        assert got == next(csv.reader([line.rstrip("\r\n")]), [])


def test_fast_split_stops_after_the_needed_fields():
    assert _fast_split('"a","b","c","d"', 2) == ["a", "b", 'c","d']


def test_filtered_load_parses_only_requested_columns(tmp_path, monkeypatch):
    """A 3-column extract from a 2,317-column capture never floats the rest."""
    path = str(tmp_path / "wide.csv")
    gen_capture.write_capture(path, vms=100, rows=60)
    converted = []
    real_add_row = SampleTable.add_row

    def spy(self, moment, cells):
        converted.append(len(cells))
        return real_add_row(self, moment, cells)

    monkeypatch.setattr(SampleTable, "add_row", spy)
    result = extract_multiple_columns(path, [1, 2, 3], progress=False)
    assert set(converted) == {3} and len(converted) == 60
    assert result[1]._table.width == 3


def test_filtered_load_memory_does_not_grow_with_width(tmp_path):
    narrow, wide = str(tmp_path / "narrow.csv"), str(tmp_path / "wide.csv")
    gen_capture.write_capture(narrow, vms=2, rows=400)
    gen_capture.write_capture(wide, vms=200, rows=400)  # 100x the columns

    def peak(path, columns):
        tracemalloc.start()
        extract_multiple_columns(path, columns, progress=False)
        _, top = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return top

    small, big = peak(narrow, [1, 2, 3]), peak(wide, [1, 2, 3])
    # Only one row's text is ever held, so the wide file costs a row's worth
    # more (about 37 KB per line here), not 100x.
    assert big < small + 2 * 1024 * 1024
    everything = peak(wide, list(range(1, 200 * 23 + 17)))
    # Numeric storage: well under the old ~100+ bytes per sample.
    assert everything < 400 * (200 * 23 + 16) * 30


def test_numeric_storage_and_missing_samples():
    series = TimeSeriesData()
    series.add_point("10/03/2025 12:00:00", 1.0)
    series.add_point("10/03/2025 12:00:01", None)
    series.add_point("10/03/2025 12:00:02", float("nan"))
    series.add_point("10/03/2025 12:00:03", 4)
    assert series.values().typecode == "d"
    values = [v for _, v in series]
    assert values[0] == 1.0 and values[1] is None and math.isnan(values[2]) and values[3] == 4.0
    assert numeric_samples(series) == [1.0, 4.0]
    assert series_stats(series) == (1.0, 4.0, 2.5)


def test_shared_table_detaches_on_add_point(tmp_path):
    path = write(tmp_path, HEADER + '"10/03/2025 12:00:00","1","2","3"\n')
    result = extract_multiple_columns(path, [1, 2], progress=False)
    result[1].add_point("10/03/2025 12:00:05", 9.0)
    assert len(result[1]) == 2 and len(result[2]) == 1
    assert [v for _, v in result[2]] == [2.0]


def test_no_samples_error_still_names_the_first_cell(tmp_path):
    path = write(tmp_path, HEADER + '"not a time","1","2","3"\n')
    with pytest.raises(NoSamplesError, match="'not a time'"):
        extract_multiple_columns(path, [1], progress=False)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 1.0
        return self.now


def test_progress_appears_for_slow_loads_only(tmp_path):
    path = str(tmp_path / "p.csv")
    gen_capture.write_capture(path, vms=2, rows=50)
    stream = io.StringIO()
    progress = Progress(path, stream=stream, after=3.0, interval=10.0, clock=FakeClock())
    list(ColumnScanner(path, [1], parse_timestamp, progress=progress))
    lines = stream.getvalue().splitlines()
    assert lines and lines[0].startswith("Reading p.csv:")
    assert lines[-1].startswith("Reading p.csv: 100%")

    quiet = io.StringIO()
    progress = Progress(path, stream=quiet, after=3600.0)
    list(ColumnScanner(path, [1], parse_timestamp, progress=progress))
    assert quiet.getvalue() == ""


def test_progress_env_switches(tmp_path, monkeypatch, capsys):
    path = str(tmp_path / "p.csv")
    gen_capture.write_capture(path, vms=2, rows=20)
    monkeypatch.setenv("ESXTOP_PROGRESS_AFTER", "0")
    extract_multiple_columns(path, [1])
    assert "Reading p.csv: 100%" in capsys.readouterr().err
    monkeypatch.setenv("ESXTOP_PROGRESS", "0")
    extract_multiple_columns(path, [1])
    assert capsys.readouterr().err == ""


def test_shared_timeline_dedupes_in_place():
    table = SampleTable(2)
    t0, t1 = datetime(2025, 10, 3, 12), datetime(2025, 10, 3, 12, 0, 2)
    table.add_row(t0, ("1", "2"))
    table.add_row(t1, ("3", ""))
    table.add_row(t0, ("", "5"))
    assert table.duplicates == 1 and table.timeline == [t0, t1]
    first, second = TimeSeriesData(table, 0), TimeSeriesData(table, 1)
    assert [v for _, v in first] == [None, 3.0]
    assert [v for _, v in second] == [5.0, None]
