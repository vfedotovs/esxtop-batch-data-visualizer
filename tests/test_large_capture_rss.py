"""Nightly peak-RSS budget on a ~1 GB capture (issue #62, backlog D9).

Skipped unless ``ESXTOP_NIGHTLY=1``: generating and reading 1 GB takes about
half a minute and needs ~2 GB of free disk, too slow to block every PR. The
nightly workflow (.github/workflows/nightly-perf.yml) runs it; locally:

    ESXTOP_NIGHTLY=1 pytest -m nightly -s

Budgets are documented in benchmarks/README.md. ``ESXTOP_NIGHTLY_SIZE_MB``
shrinks the capture for a quick local check.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "benchmarks"))
import gen_capture  # noqa: E402
import measure  # noqa: E402

# Peak RSS budgets, MiB, for a 1 GB / 34,517-column capture. Measured at the
# time of #62: ~35 MiB and ~300 MiB. The PRD ceiling for a filtered 1 GB run is
# 1.5 GB; these sit well under it so a regression shows long before that.
FILTERED_EXTRACT_BUDGET_MB = 256
CATEGORY_BUDGET_MB = 1024

pytestmark = [
    pytest.mark.nightly,
    pytest.mark.skipif(os.environ.get("ESXTOP_NIGHTLY") != "1",
                       reason="nightly only: set ESXTOP_NIGHTLY=1"),
]


@pytest.fixture(scope="module")
def capture_1gb(tmp_path_factory):
    size_mb = float(os.environ.get("ESXTOP_NIGHTLY_SIZE_MB", "1024"))
    path = tmp_path_factory.mktemp("nightly") / "capture_1gb.csv"
    gen_capture.write_capture(str(path), vms=1500, size_mb=size_mb)
    yield path
    path.unlink()


def run(name, argv, budget_mb):
    env = dict(os.environ, ESXTOP_PROGRESS="0")
    code, wall, rss = measure.measure(argv, stdout=subprocess.DEVNULL, env=env)
    print(f"\n{name}: wall {wall:.1f}s, "
          f"peak RSS {rss:.0f} MiB (budget {budget_mb})")
    assert code == 0
    assert rss < budget_mb, f"peak RSS {rss:.0f} MiB is over the {budget_mb} MiB budget"


def test_filtered_extract_of_1gb_capture_stays_under_budget(capture_1gb):
    probe = ("import sys; from esxtop_visualizer.extractor import extract_multiple_columns as x;"
             "r = x(sys.argv[1], [1, 2, 3]); assert all(len(s) > 1000 for s in r.values())")
    run("filtered extract (3 columns)", [sys.executable, "-c", probe, str(capture_1gb)],
        FILTERED_EXTRACT_BUDGET_MB)


def test_category_run_on_1gb_capture_stays_under_budget(capture_1gb, tmp_path):
    run("category 'Average MilliSec/Write'",
        [sys.executable, "-m", "esxtop_visualizer", "category", str(capture_1gb),
         "Average MilliSec/Write", "-o", str(tmp_path), "--no-color"],
        CATEGORY_BUDGET_MB)
