# tests/support

Shared fixtures and helpers for the test suite.

Every `*.py` module in this directory is registered as a pytest plugin by the
repo-root `conftest.py` (via a glob), so **adding a fixture or helper means
adding a new module here** -- no shared file to edit.

| Module | Contents |
| --- | --- |
| `common.py` | repo paths, `HOST`, script locations |
| `fixture_csvs.py` | `FIXTURES_DIR`, the committed regression CSVs in `tests/fixtures` |
| `csv_builders.py` | `write_csv`, `make_header`, `vmdk_column_tails`, `multi_vm_csv` |
| `discovery.py` | VMDK category discovery helpers |
| `describe_report.py` | `run_describe` fixture for the container report |
| `stats.py` | min/max/avg helpers, `write_stats_csv`, `stats_csv` |
| `list_categories.py` | `--list-categories` CLI helpers and fixtures |

Rules (they exist so parallel branches and agent rebases never conflict):

- Do not append to `tests/conftest.py`; it is a frozen compatibility shim that
  forwards `from tests.conftest import name` to these modules.
- Do not edit the repo-root `conftest.py`; it needs no changes.
- Put new fixtures in a new module named after the feature (for example
  `tests/support/category_chart.py`). New modules import from `common.py` and
  `csv_builders.py`; they must not import each other cyclically.
- Fixture names must be unique across modules.
- In new tests, import helpers from `tests.support.<module>`.
