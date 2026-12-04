"""The shell left in scripts/ is a thin wrapper around the Python CLI.

docker_smoke.sh is exempt: it tests the Docker image and wraps no command.
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SHELL = [path for path in sorted((REPO / "scripts").glob("*.sh"))
         if path.name != "docker_smoke.sh"] + [REPO / "scripts" / "esxtop-viz"]


def code_lines(path):
    return [line for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def test_shell_in_scripts_is_well_under_fifty_lines():
    total = sum(len(code_lines(path)) for path in SHELL)
    assert total < 25, {p.name: len(code_lines(p)) for p in SHELL}


def test_wrappers_hold_no_report_logic():
    for path in SHELL:
        text = "\n".join(code_lines(path))
        assert not re.search(r"\b(awk|sed|grep|sort|declare|printf|read)\b", text), path.name


def test_describe_wrappers_delegate_to_the_cli():
    expected = {
        "describe_extop.sh": "esxtop-viz\" describe",
        "describe_extop_web.sh": "esxtop-viz\" stats --scope vm",
        "describe_physical_disk.sh": "esxtop-viz\" stats --scope pdisk",
    }
    for name, call in expected.items():
        assert call in (REPO / "scripts" / name).read_text(), name
