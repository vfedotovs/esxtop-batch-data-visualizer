"""Repo-root pytest configuration.

Registers every module in ``tests/support/`` as a pytest plugin, so fixtures
defined there are visible to the whole suite. Add fixtures by creating a new
module in ``tests/support/`` -- nothing here needs editing. See
``tests/support/README.md``.
"""

from pathlib import Path

_SUPPORT = Path(__file__).parent / "tests" / "support"

pytest_plugins = [
    "tests.support." + path.stem
    for path in sorted(_SUPPORT.glob("*.py"))
    if not path.stem.startswith("_")
]
