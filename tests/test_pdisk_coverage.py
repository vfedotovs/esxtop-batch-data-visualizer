"""Physical-disk coverage: naa/eui/t10 (and NVMe-category) devices, MIN, cleanups (#47)."""

import io
from pathlib import Path

import pytest

from esxtop_visualizer import describe as lib
from esxtop_visualizer.parser import ColumnMetadata, print_column_info

HOST = "esx01.example.com"
READ = "Average Driver MilliSec/Read"
WRITE = "Average Driver MilliSec/Write"

# (category, values over three samples)
DEVICES = {
    "naa.6005A": ["1", "2", "3"],
    "eui.0025385A": ["10", "20", "30"],
    "t10.NVMe____Samsung": ["4", "5", "6"],
    "mpx.vmhba32": ["7", "8", "9"],
}


def _capture(path, devices=DEVICES, category="Physical Disk SCSI Device", sci=False):
    cols = ['"(PDH-CSV 4.0) (UTC)(0)"']
    for name in devices:
        for counter in (READ, WRITE):
            cols.append(f'"\\\\{HOST}\\{category}({name})\\{counter}"')
    rows = []
    for k in range(3):
        cells = [f"11/01/2026 10:00:0{k}"]
        for values in devices.values():
            v = values[k]
            if sci:
                v = f"{float(v) / 100:.1e}"   # e.g. 1.0e-02
            cells += [v, v]
        rows.append(",".join(f'"{c}"' for c in cells))
    Path(path).write_text("\n".join([",".join(cols)] + rows) + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(lib.PDISK_PREFIXES_ENV, raising=False)


def _run(path, tmp_path, **kwargs):
    out = io.StringIO()
    tables = lib.pdisk_report(path, out, run_dir=str(tmp_path / "run"), color=False, **kwargs)
    return tables, out.getvalue()


def test_discovery_includes_naa_eui_t10_but_not_mpx(tmp_path):
    path = _capture(tmp_path / "c.csv")
    assert lib.physical_devices(path) == [
        "eui.0025385A", "naa.6005A", "t10.NVMe____Samsung"]


def test_prefix_argument_and_env_override_default(tmp_path, monkeypatch):
    path = _capture(tmp_path / "c.csv")
    assert lib.physical_devices(path, ["naa."]) == ["naa.6005A"]
    assert lib.physical_devices(path, ["mpx."]) == ["mpx.vmhba32"]
    monkeypatch.setenv(lib.PDISK_PREFIXES_ENV, "mpx., NAA.")
    assert lib.physical_devices(path) == ["mpx.vmhba32", "naa.6005A"]


def test_nvme_category_name_is_discovered(tmp_path):
    path = _capture(tmp_path / "n.csv", {"eui.0025385A": ["1", "2", "3"]},
                    category="Physical Disk NVMe Device")
    tables, _out = _run(path, tmp_path)
    assert [r.name for r in tables["Read"]] == ["eui.0025385A"]


def test_report_covers_every_prefix_with_min_avg_max(tmp_path):
    tables, out = _run(_capture(tmp_path / "c.csv"), tmp_path)

    by_name = {r.name: r for r in tables["Read"]}
    assert set(by_name) == {"naa.6005A", "eui.0025385A", "t10.NVMe____Samsung"}
    assert (by_name["eui.0025385A"].minimum, by_name["eui.0025385A"].average,
            by_name["eui.0025385A"].maximum) == (10.0, 20.0, 30.0)
    assert "mpx.vmhba32" not in out
    assert "naa.*/eui.*/t10.*" in out
    header = next(line for line in out.splitlines() if line.startswith("DEVICE"))
    assert header.split()[:4] == ["DEVICE", "MIN", "ms", "AVG"]
    row = next(line for line in out.splitlines() if line.startswith("eui.0025385A"))
    assert row.split()[:4] == ["eui.0025385A", "10.0000", "20.0000", "30.0000"]
    for device in ("naa.6005A", "eui.0025385A", "t10.NVMe____Samsung"):
        assert (tmp_path / "run" / "devices" / device / "Average_Driver_MilliSec_Read.txt").exists()
    assert not (tmp_path / "run" / "devices" / "mpx.vmhba32").exists()


def test_scientific_notation_values_are_parsed(tmp_path):
    tables, out = _run(_capture(tmp_path / "s.csv", sci=True), tmp_path)
    row = {r.name: r for r in tables["Read"]}["naa.6005A"]
    assert (row.samples, row.minimum, row.maximum) == (3, pytest.approx(0.01), pytest.approx(0.03))
    assert "0.0100" in out


def test_no_matching_prefix_error_names_the_prefixes(tmp_path):
    path = _capture(tmp_path / "c.csv", {"mpx.vmhba32": ["1", "2", "3"]})
    with pytest.raises(lib.DescribeError, match=r"naa\.\*/eui\.\*/t10\.\*"):
        _run(path, tmp_path)


def test_print_column_info_has_no_stray_quote(capsys):
    column = ColumnMetadata(index=3, original="\\\\h\\Physical Disk(naa.1)\\Reads/sec",
                            host="h", category="Physical Disk(naa.1)", counter="Reads/sec")
    print_column_info(column, verbose=False)
    assert capsys.readouterr().out == "Column 3 RAW \\\\h\\Physical Disk(naa.1)\\Reads/sec\n"


def test_figures_are_closed_after_save(tmp_path):
    plt = pytest.importorskip("matplotlib.pyplot")
    from esxtop_visualizer.visualizer import visualize

    data = tmp_path / "d.csv"
    data.write_text("11/01/2026 10:00:00: 1.0\n11/01/2026 10:00:02: 2.0\n")
    plt.close("all")
    for k in range(3):
        visualize(str(data), output_file=str(tmp_path / f"c{k}.png"), show=False)
    assert plt.get_fignums() == []
