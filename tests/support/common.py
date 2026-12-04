"""Paths and constants shared by the test support modules."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Add src to path for testing
SRC_PATH = REPO_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

DESCRIBE_SCRIPT = REPO_ROOT / "scripts" / "describe_extop_web.sh"

# Primary entry point named by the --list-categories issue; the sibling script
# is the documented alternative placement for the same flag.
SUMMARIZE_SCRIPT = REPO_ROOT / "scripts" / "summarize_columns.py"
SIBLING_SCRIPT = REPO_ROOT / "scripts" / "list_categories.py"

HOST = "esx01.example.com"
