"""Location of the committed regression CSV fixtures (tests/fixtures/*.csv)."""

from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"
