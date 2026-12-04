"""--only / --exclude filters for the full-run command (issue #56)."""

from pathlib import Path

import pytest

from esxtop_visualizer.cli import build_parser, main
from esxtop_visualizer.filters import (
    FilterError,
    capture_inventory,
    closest_names,
    name_matches,
    parse_filters,
    resolve_selection,
)
from tests.describe_fixtures import synthetic_capture


def _capture(tmp_path, vms=2, rows=3):
    return synthetic_capture(tmp_path / "cap.csv", vms=vms, rows=rows)


def _paths(run_dir: Path):
    return sorted(p.relative_to(run_dir).as_posix()
                  for p in run_dir.rglob("*") if p.is_file())


def _run(tmp_path, csv_path, *flags, charts=False):
    # The text-side tests run `all --no-charts`; chart filtering has its own tests.
    run_dir = tmp_path / "run"
    extra = () if charts else ("--no-charts",)
    rc = main(["all", str(csv_path), str(run_dir), "--no-color", *extra, *flags])
    return rc, run_dir


# --------------------------------------------------------------------------
# Parsing and matching
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text,kind,pattern", [
    ("vm=web01", "vm", "web01"),
    ("vmdk:scsi0:0", "vmdk", "scsi0:0"),
    ("device=naa.*", "device", "naa.*"),
    ("category=Average MilliSec/Write", "category", "Average MilliSec/Write"),
    ("CATEGORY=*Write", "category", "*Write"),
])
def test_parse_kind_pattern_and_colon_form(text, kind, pattern):
    filters = parse_filters(only=[text])
    assert len(filters.clauses) == 1
    assert filters.clauses[0].kind == kind
    assert filters.clauses[0].pattern == pattern
    assert filters.clauses[0].action == "only"


def test_comma_separated_and_repeated_flags_are_or():
    filters = parse_filters(only=["vm=VM0,VM1", "vm=VM2"], exclude=["vmdk=scsi0:2"])
    assert [c.pattern for c in filters.of("vm", "only")] == ["VM0", "VM1", "VM2"]
    assert filters.patterns("vmdk", "exclude") == ["scsi0:2"]


@pytest.mark.parametrize("text,needle", [
    ("VM0", "missing KIND="),
    ("foo=bar", "unknown filter kind"),
    ("vm=", "empty pattern"),
    ("", "empty"),
])
def test_malformed_filter_raises(text, needle):
    with pytest.raises(FilterError, match=needle) as caught:
        parse_filters(only=[text])
    assert caught.value.exit_code == 2


@pytest.mark.parametrize("name,pattern,ok", [
    ("VM0", "VM0", True),
    ("VM0", "vm0", True),
    ("VM0", "VM1", False),
    ("naa.60050000", "naa.*", True),
    ("Average MilliSec/Write", "*Write", True),
    ("Average MilliSec/Read", "*Write", False),
    ("scsi0:0", "scsi0:*", True),
    ("scsi1:0", "scsi0:*", False),
])
def test_name_matches_is_case_insensitive_glob(name, pattern, ok):
    assert name_matches(name, pattern) is ok


def test_closest_names_prefers_substring_then_fuzzy():
    names = ["Average MilliSec/Write", "Average MilliSec/Read", "Commands/sec"]
    assert closest_names("Write", names)[0] == "Average MilliSec/Write"
    assert closest_names("*Writ", names)[0] == "Average MilliSec/Write"


def test_all_help_documents_only_and_exclude():
    parser = build_parser()
    sub = None
    for action in parser._subparsers._group_actions:
        sub = action.choices.get("all")
        if sub:
            break
    text = sub.format_help()
    assert "--only" in text and "--exclude" in text
    assert "KIND=PATTERN" in text
    assert "vm, vmdk, device or category" in text


# --------------------------------------------------------------------------
# Resolving against a capture
# --------------------------------------------------------------------------

def test_inventory_lists_vms_vmdks_devices_and_categories(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    inventory = capture_inventory(str(csv_path))
    assert inventory.vms == ["VM0", "VM1"]
    assert "scsi0:0" in inventory.vmdks and "scsi0:2" in inventory.vmdks
    assert "VM0:scsi0:0" in inventory.instances and "VM0" in inventory.instances
    assert inventory.devices[0].startswith("naa.6005")
    assert "Average MilliSec/Write" in inventory.vm_categories
    assert "Average Driver MilliSec/Read" in inventory.device_categories


def test_only_vm_selects_that_vm_and_drops_devices(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    selection = resolve_selection(str(csv_path), parse_filters(only=["vm=VM0"]))
    assert selection.include_vms and not selection.include_devices
    assert selection.vms == ("VM0",)
    assert all(inst == "VM0" or inst.startswith("VM0:") for inst in selection.instances)
    assert "VM1:scsi0:0" not in selection.instances
    assert selection.devices == ()


def test_only_device_selects_devices_and_drops_vms(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    selection = resolve_selection(
        str(csv_path), parse_filters(only=["device=naa.60050000"]))
    assert selection.include_devices and not selection.include_vms
    assert selection.devices == ("naa.60050000",)
    assert selection.instances == ()


def test_unmatched_only_lists_closest_and_is_exit_2(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    with pytest.raises(FilterError) as caught:
        resolve_selection(str(csv_path), parse_filters(only=["vm=VM9"]))
    assert caught.value.exit_code == 2
    message = str(caught.value)
    assert "no vm matched '--only vm=VM9'" in message
    assert "closest vms: 'VM0', 'VM1'" in message or "closest vms: 'VM1', 'VM0'" in message


def test_unmatched_category_lists_closest(tmp_path):
    csv_path = _capture(tmp_path, vms=1)
    with pytest.raises(FilterError, match="no category matched"):
        resolve_selection(str(csv_path), parse_filters(only=["category=MilliSec/Writ"]))
    with pytest.raises(FilterError, match="closest categories") as caught:
        resolve_selection(str(csv_path), parse_filters(only=["category=MilliSec/Writ"]))
    assert "Average MilliSec/Write" in str(caught.value)


def test_combination_that_leaves_nothing_errors(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    with pytest.raises(FilterError, match="filters matched nothing"):
        resolve_selection(
            str(csv_path),
            parse_filters(only=["vm=VM0", "category=Average Driver MilliSec/Write"]),
        )


def test_exclude_that_matches_nothing_errors(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    with pytest.raises(FilterError, match="no vmdk matched '--exclude vmdk=scsi9:9'"):
        resolve_selection(str(csv_path), parse_filters(exclude=["vmdk=scsi9:9"]))


# --------------------------------------------------------------------------
# CLI: fixture run produces only the selected outputs
# --------------------------------------------------------------------------

def test_all_only_vm_writes_just_that_vm(tmp_path, capsys):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "vm=VM0", "--top", "0")
    assert rc == 0
    paths = _paths(run_dir)
    assert any(p.startswith("VM0/") for p in paths)
    assert not any(p.startswith("VM1/") for p in paths)
    assert not any(p.startswith("devices/") for p in paths)
    table = (run_dir / "Average_MilliSec_Write.txt").read_text()
    assert "VM0:scsi0:0" in table and "VM1:scsi0:0" not in table
    # The unfiltered run also prints VM1 in the summary list.
    out = capsys.readouterr().out
    assert "VirtualDisk(VM0)" in out
    assert "VirtualDisk(VM1)" not in out


def test_all_only_vmdk_writes_just_that_disk(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "vmdk=scsi0:1", "--top", "0")
    assert rc == 0
    paths = _paths(run_dir)
    instance_dirs = {p.split("/")[1] for p in paths if p.startswith("VM")}
    assert instance_dirs == {"scsi0_1"}
    assert not any("/rollup/" in p for p in paths)
    assert not any(p.startswith("devices/") for p in paths)


def test_all_only_device_writes_just_that_device(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "device=naa.60050001", "--top", "0")
    assert rc == 0
    paths = _paths(run_dir)
    assert "devices/naa.60050001/Average_Driver_MilliSec_Write.txt" in paths
    assert "devices/naa.60050001/Average_Driver_MilliSec_Read.txt" in paths
    assert not any(p.startswith("VM") for p in paths)
    assert not any("naa.60050000/" in p for p in paths)
    table = (run_dir / "Average_Driver_MilliSec_Write.txt").read_text()
    assert "naa.60050001" in table and "naa.60050000" not in table


def test_all_only_category_keeps_that_category_on_both_sides(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "category=*MilliSec/Write",
                       "--top", "0")
    assert rc == 0
    paths = _paths(run_dir)
    category_tables = [p for p in paths if "/" not in p
                       and p not in ("index.txt", "index.md")]
    assert set(category_tables) == {
        "Average_MilliSec_Write.txt",
        "Average_Driver_MilliSec_Write.txt",
    }
    assert any(p.startswith("VM0/") for p in paths)
    assert any(p.startswith("devices/") for p in paths)
    assert not any("MilliSec_Read" in p for p in paths)


def test_all_only_vm_and_category_combine_with_and(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(
        tmp_path, csv_path,
        "--only", "vm=VM1",
        "--only", "category=Average MilliSec/Read",
        "--top", "0",
    )
    assert rc == 0
    paths = _paths(run_dir)
    assert "VM1/scsi0_0/Average_MilliSec_Read.txt" in paths
    assert "Average_MilliSec_Read.txt" in paths
    assert not any("VM0/" in p for p in paths)
    assert not any("MilliSec_Write" in p for p in paths)
    assert not any(p.startswith("devices/") for p in paths)


def test_all_exclude_vm_drops_that_vm(tmp_path):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--exclude", "vm=VM0", "--top", "0")
    assert rc == 0
    paths = _paths(run_dir)
    assert any(p.startswith("VM1/") for p in paths)
    assert not any(p.startswith("VM0/") for p in paths)
    # No --only on vm/vmdk, so devices are still included.
    assert any(p.startswith("devices/") for p in paths)


def test_all_unmatched_filter_exits_2_and_writes_nothing(tmp_path, capsys):
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "vm=TypoBox")
    assert rc == 2
    err = capsys.readouterr().err
    assert "no vm matched '--only vm=TypoBox'" in err
    # TypoBox is far from VM0/VM1, so the message lists what exists
    # (the same fallback esxtop-viz category uses when nothing is close).
    assert "available vms:" in err or "closest vms:" in err
    assert "VM0" in err and "VM1" in err
    assert not run_dir.exists()


def test_all_malformed_filter_exits_2_and_writes_nothing(tmp_path, capsys):
    csv_path = _capture(tmp_path, vms=1)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "VM0")
    assert rc == 2
    assert "missing KIND=" in capsys.readouterr().err
    assert not run_dir.exists()


def test_stats_without_flags_is_unchanged(tmp_path, capsys):
    """Filters are attached to ``all`` only; ``stats`` still writes everything."""
    csv_path = _capture(tmp_path, vms=1)
    run_dir = tmp_path / "run"
    assert main(["stats", str(csv_path), str(run_dir), "--scope", "both",
                 "--no-color"]) == 0
    paths = _paths(run_dir)
    assert any(p.startswith("VM0/") for p in paths)
    assert any(p.startswith("devices/") for p in paths)
    help_stats = None
    for action in build_parser()._subparsers._group_actions:
        help_stats = action.choices["stats"].format_help()
    assert "--only" not in help_stats


# --------------------------------------------------------------------------
# The full run's charts honour the same filters (#49 select/sources)
# --------------------------------------------------------------------------

def test_all_charts_only_the_selected_vm_and_category(tmp_path, monkeypatch):
    monkeypatch.setenv("ESXTOP_CHART_WORKERS", "1")
    csv_path = _capture(tmp_path, vms=2)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "vm=VM0",
                       "--only", "category=*MilliSec/Write", "--top", "0", charts=True)
    assert rc == 0
    charts = sorted(p for p in _paths(run_dir) if p.endswith(".png"))
    assert charts and "Average_MilliSec_Write.png" in charts
    assert all(p.startswith(("VM0/", "Average_MilliSec_Write")) for p in charts)
    assert not any(p.startswith("devices/") for p in charts)


def test_all_charts_only_the_selected_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("ESXTOP_CHART_WORKERS", "1")
    csv_path = _capture(tmp_path, vms=1)
    rc, run_dir = _run(tmp_path, csv_path, "--only", "device=naa.60050001", "--top", "0",
                       charts=True)
    assert rc == 0
    charts = sorted(p for p in _paths(run_dir) if p.endswith(".png"))
    assert charts and all(p.startswith("devices/") for p in charts)
    per_device = {p.split("/")[1] for p in charts if p.count("/") == 2}
    assert per_device == {"naa.60050001"}
