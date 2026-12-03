# PRD (Architecture Assessment): esxtop-batch-data-visualizer

| | |
|---|---|
| **Repo** | https://github.com/vfedotovs/esxtop-batch-data-visualizer (public, MIT per `pyproject.toml`; **no LICENSE file in the tree**) |
| **Assessed commit** | `main` @ 2026-09-05 (`Merge pull request #27 …`), package version `2026.8.17` (`src/esxtop_visualizer/__init__.py`) |
| **Assessment date** | 2026-12-02 (Europe/Dublin) |
| **Method** | Full clone and read of code, docs, Makefile, Dockerfile, CI; unauthenticated GitHub REST API for issues/PRs/releases/branches/Actions; ran the test suite; ran the describe pipeline and Flask app on synthetic PDH-CSV captures (see §4.6, §5) |
| **Not verified** | Docker image build/run (no docker on the box); `make` targets (no `make` on the box — Makefile read, not executed); behaviour on a real, customer-size esxtop capture; macOS |

> Evidence convention: `path:line` cites are to the cloned tree at the commit above. Statements marked **[measured]** come from runs I did on synthetic data generated for this review (`/workspace/esxtop-prd/sample/gen.py`), not from real esxtop captures.

---

## 1. Overview & problem statement

`esxtop` batch mode (`esxtop -b`) exports a very wide PDH-CSV file: one header row of tens of thousands of `\\host\category(instance)\counter` columns and one row per sample. It is unreadable by eye and awkward in Excel. This project turns such a capture into (a) a text report of per-VMDK and per-physical-disk latency statistics, and (b) time-series PNG charts for a chosen column (`README.md:1-2`).

Delivery surfaces today:

1. A **Python package** `esxtop_visualizer` (parser, extractor, visualizer) in `src/esxtop_visualizer/`.
2. **CLI scripts** (`scripts/*.py`, `scripts/*.sh`) driven by a **Makefile**.
3. A **Flask web UI in a Docker image** (`app.py`, `templates/index.html`, `Dockerfile`) published to Docker Hub as `vfedotovsdocker/esxtop-analyzer` (`README.md`).

Problem statement the code addresses: *"Given a multi-hundred-MB esxtop batch CSV, tell me which VMs/disks have bad latency, and let me chart one metric over time."*

## 2. Target users & use cases

Inferred from README, `pyproject.toml` classifiers (`Intended Audience :: System Administrators`) and the issue history; there is no explicit persona doc.

| User | Use case | Supported today? |
|---|---|---|
| VMware/storage admin troubleshooting a latency complaint | Upload/point at a capture; see read/write latency table per VMDK, worst first | Yes — `scripts/describe_extop_web.sh`, web UI, `make docker-stats` |
| Same admin, physical-storage focus | Same for `naa.*` devices (driver latency) | Yes, `naa.*` only — `scripts/describe_physical_disk.sh:68-96` |
| Admin needing a chart for a ticket/report | Chart one column over time as PNG | Yes, CLI only (`make extract` → `make plot-save`); **not** in the web UI |
| Script/automation author | Library import; machine-readable category list | Partially — `--list-categories` (`scripts/summarize_columns.py`), Python API; no JSON/CSV export, no REST API |
| Maintainer using an agent pipeline | `plan.md` → issues → agent PRs (`agentic-dev`) | Yes (observable in issues #16–#29, labels `agent-*`) |

## 3. Goals / non-goals

### Goals (as stated by the repo)
- Parse large esxtop batch CSVs; extract column metadata (host/category/counter); filter by metric; produce time series; plot; export PNG (`README.md` "Feature Roadmap → Completed").
- Container usable by non-Python users (web UI, `make docker-stats`).
- Roadmap (`plan.md`): all VMDK categories in the container → charts → every VMDK/device category → CPU `%RDY`; CSV up to 1 GB (`plan.md:20-27`).

### Non-goals (explicit or de facto)
- Not a live monitoring tool; offline analysis of a finished capture only.
- Not multi-user/hosted: README warns the web UI has **no authentication** and must not be exposed to the internet (`README.md` Docker note).
- `improvement-action-plan.md:187-192` lists "do not do yet": JS-framework UI rewrite, auth + public REST API together, editing `legacy/`.
- No Windows `perfmon`/non-esxtop PDH source is claimed.

## 4. Current architecture

### 4.1 Components

| Component | Path | Role | Size |
|---|---|---|---|
| Parser | `src/esxtop_visualizer/parser.py` | Header-only parse into `ColumnMetadata`; `discover_vmdk_categories` → `VmdkCategory`; regex search; `summarize_columns`; text summary printing | 388 LOC |
| Extractor | `src/esxtop_visualizer/extractor.py` | Full-file scan to `TimeSeriesData` (ordered dict ts→float\|None); `series_stats` (min/max/avg, NaN/None-safe); writes `col_<idx>.data` + `.meta` | 367 LOC |
| Visualizer | `src/esxtop_visualizer/visualizer.py` | Loads `.data`, title from `.meta`/filename, matplotlib line chart → PNG/show | 234 LOC |
| CLI wrappers | `scripts/find_column_idx.py`, `extract_column.py`, `extract_columns_batch.py`, `summarize_columns.py`, `visualize_data.py` | Thin argparse/`sys.argv` wrappers; each does `sys.path.insert(0, src)` | ~480 LOC |
| Report scripts (bash) | `scripts/describe_extop.sh` (300, interactive), `describe_extop_web.sh` (234, non-interactive), `describe_physical_disk.sh` (238) | Orchestrate: shell/awk summary of header + timestamps, call Python for discovery/extraction, render fixed-width tables | ~770 LOC |
| Web app | `app.py` (269), `templates/index.html` (576) | Flask: `/`, `/upload`, `/download/<dir>/<file>`, `/health`; shells out to the bash scripts | |
| Build/ops | `Makefile` (138), `Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml` | venv via `uv`, targets per step; gunicorn image; pytest CI | |
| Tests | `tests/` (59 tests, 7 test files plus `conftest.py` and `makefile_helpers.py`) | See §4.6 | ~2,000 LOC incl. helpers |
| Legacy | `legacy/*.py` | Archived pre-package scripts, marked do-not-use (`legacy/README.md`) | 311 LOC |

### 4.2 Data flow

```mermaid
flowchart LR
  subgraph Input
    CSV[(esxtop -b PDH-CSV<br/>header + N sample rows)]
  end

  subgraph Web["Web path (Docker)"]
    UI[templates/index.html<br/>drag-drop upload] -->|POST /upload ≤500MB| APP[app.py Flask/gunicorn<br/>2 sync workers]
    APP -->|mkdtemp + save CSV<br/>os.chdir per request| ODIR[(/tmp/esxtop_output/tmpXXXX)]
    APP -->|subprocess bash, timeout 300s| DW[describe_extop_web.sh]
    APP -->|subprocess bash| DP[describe_physical_disk.sh]
  end

  subgraph CLI["CLI path (Makefile / docker-stats)"]
    MK[Makefile targets] --> DE[describe_extop.sh]
    MK --> DP
    MK --> FC[find_column_idx.py]
    MK --> EC[extract_column.py]
    MK --> VZ[visualize_data.py]
    DS[make docker-stats<br/>ro bind-mount CSV] --> DW
  end

  CSV --> APP
  CSV --> DS

  DW -->|cat/tr/grep/awk ×4 full scans<br/>hostname, count, first/last ts| SUM[capture summary text]
  DW -->|find_column_idx.py --vmdk-categories| PAR[parser.py<br/>parse_csv_header + discover_vmdk_categories<br/>header only]
  DW -->|extract_columns_batch.py --stats| EXT[extractor.py<br/>extract_multiple_columns<br/>ONE csv.reader pass, all rows in memory]
  EXT --> DATA[(col_N.data + col_N.meta<br/>one pair per column)]
  EXT --> ST[series_stats min/avg/max]
  ST --> TBL[fixed-width tables per counter, worst first]
  DP -->|find_column_idx.py + grep| PAR
  DP -->|extract_columns_batch.py| EXT
  DP -->|awk over each .data file| TBL2[pdisk tables avg/max]

  DATA --> VIZ[visualizer.py<br/>matplotlib Agg/interactive]
  VZ --> VIZ
  VIZ --> PNG[(PNG chart)]

  SUM --> OUT[stdout text → JSON 'output']
  TBL --> OUT
  TBL2 --> OUT
  OUT --> UI
  ODIR -. download links .-> UI
```

Key reading of the diagram (all verified in code):
- The **web path never imports the package**. `app.py` only shells out to bash (`app.py:153-198`); it deliberately parses `__version__` with `ast` to avoid importing matplotlib (`app.py:29-51`).
- The **web path produces no charts.** `describe_extop_web.sh` and `describe_physical_disk.sh` never call `visualize_data.py`; the chart code is reachable only through `make plot*` / the library. (Charts in the container are Phase 2 in `plan.md`.)
- Extraction is **one pass over the CSV per counter** (`describe_extop_web.sh:199-232` loops per distinct counter and calls the batch extractor), plus a second whole pass for physical disks (two more passes: read and write, `describe_physical_disk.sh:128, 206`).

### 4.3 Tech stack

| Layer | Choice | Evidence |
|---|---|---|
| Language | Python ≥3.8 declared (`pyproject.toml:12`); CI and image use 3.11 (`ci.yml`, `Dockerfile`); suite passes on 3.13.5 [measured] | |
| Plotting | matplotlib (`>=3.7.0` in `pyproject.toml`; `==3.11.1` pinned in `requirements.txt`) | |
| Web | Flask 3.1.3, Werkzeug 3.1.8, gunicorn 26.0.0 (`requirements.txt`) | |
| Shell | bash 4+ features (`declare -A`: `describe_extop*.sh`, `describe_physical_disk.sh`), awk, `tr`, `grep`, `nl`, GNU/BSD `date` | |
| Packaging | setuptools, `src/` layout, dynamic version from `__init__.py` (`pyproject.toml:43-46`) | |
| Tooling | `uv` for venv (`Makefile` `venv` target), `make` | |
| Tests | pytest ≥7.4, pytest-cov | |
| CI | GitHub Actions, one job: `pip install -e '.[dev]'` + `pytest -q` on 3.11 | `.github/workflows/ci.yml` |

### 4.4 Dependencies

- `pyproject.toml` runtime dependencies: **only matplotlib**. Flask/Werkzeug/gunicorn exist only in `requirements.txt` → `pip install -e .` does not yield a working web app (two sources of truth; flagged in `docs/improvement-action-plan.md` red flag #2, still true).
- `requirements.txt` fully pins transitive deps (numpy 2.4.6, pillow 12.3.0, …) for reproducible images; no lockfile/hash pinning, no Dependabot/Renovate config in repo, no vulnerability scan in CI.
- System packages in image: `bash`, `coreutils`, `gawk` (`Dockerfile:21-25`).

### 4.5 Deployment

- **Image**: two-stage `python:3.11-slim`; venv copied to final stage; non-root user `esxtop` uid 10001; `MPLBACKEND=Agg`; `HEALTHCHECK` on `/health`; gunicorn `--workers 2 --timeout 600` (sync workers) (`Dockerfile:18-75`).
- **Compose**: publishes `5000:5000` on all interfaces, named volume `esxtop_output`, `ESXTOP_OUTPUT_RETENTION_HOURS=24`, `restart: unless-stopped`, no CPU/memory limits (`docker-compose.yml`).
- **Registry**: Docker Hub `vfedotovsdocker/esxtop-analyzer`, amd64+arm64 (README). The repo contains **no publish workflow**, so the release/push process is manual or lives elsewhere. README still pins `:2026.8.16` while the latest release/tag is `v2026.8.17`.
- **Releases**: `v1.0.0` (2026-02-16), `v2.0.0` (2026-02-17), `v2026.8.16`, `v2026.8.17` (both 2026-08-16); versioning switched from SemVer to CalVer. No milestones, no changelog file.
- **Host-CSV mode**: `make docker-stats CSV=…` builds the image, bind-mounts CSV read-only at `/data/capture.csv`, runs `describe_extop_web.sh` with `-w /tmp/esxtop_output` (`Makefile:76-95`).

### 4.6 Quality evidence gathered

| Check | Result |
|---|---|
| `pytest -q` (Python 3.13.5, fresh venv) | **59 passed**, 2 `SyntaxWarning`s (invalid escape `\A`, `\c` in non-raw docstrings, `parser.py:55,79`) [measured] |
| GitHub Actions | 14 runs total; **all runs on `main` succeeded**; the only failures are the 3 `agent/tests/*` PR runs from 2026-08-30 that intentionally contained failing tests (TDD stage) |
| Describe pipeline on a 100-row × 132-col synthetic capture (5 VMs × 3 VMDK × 7 counters + rollups + 8 `naa` devices) | Correct tables, worst-first, summary header correct [measured] |
| Same, with timestamps `MM/DD/YYYY HH:MM:SS.123` | **Exit 0, "Data points: 0", every row `n/a`** — silent empty result [measured] |
| Describe pipeline on 41 MB synthetic CSV (150 rows × 34,517 cols) | 13.5 s wall; **69,003 files / 275 MB** written (one `.data` + `.meta` per column); **40,591 output lines** [measured] |
| `extract_multiple_columns` over all 34,516 columns of that file | 2.3 s, **peak RSS ≈ 520 MB** (≈12.6× the file size) [measured] |
| Flask test client: `/upload` with `analysis_type=bogus` | HTTP 200, `success: true`, no output — unknown type silently "succeeds" [measured] |
| Test types | Unit tests on dataclasses/title helpers/stats; header-discovery tests on generated PDH-CSV; subprocess tests of the bash report and `--list-categories`; Makefile `docker-stats` tests with faked `docker` (`tests/makefile_helpers.py`, 703 LOC). No test touches `app.py` routes, the plotting path with real data, or non-default timestamp formats |

Not verified: real esxtop captures. The author's real captures evidently work with the current `MM/DD/YYYY HH:MM:SS` pattern (commit history shows iterative tuning against them), so whether real esxtop emits fractional seconds is **unknown**; the issue is robustness to a format variation, not a confirmed failure on real exports.

## 5. Functional requirements as currently implemented

Only behaviour present in code at the assessed commit.

| ID | Requirement | Implementation |
|---|---|---|
| FR-1 | Parse PDH-CSV header into columns with index, host, category, counter, original; skip `(PDH-CSV …)` column; keep true column index | `parser.py:75-129` |
| FR-2 | Regex search over column headers (case-insensitive) | `find_columns_by_pattern`, `ColumnMetadata.matches_pattern` (`parser.py:35,212`) |
| FR-3 | Discover every VM VMDK category (vm, vmdk, counter) from `Virtual Disk(...)` columns with no counter allowlist; VM rollups scoped `vm`, disks `vmdk` | `discover_vmdk_categories` (`parser.py:166-209`) — closed issue #16 |
| FR-4 | Machine-readable category listing `vm<TAB>vmdk<TAB>counter`, sorted, undecorated | `format_vmdk_categories`, `summarize_columns.py --list-categories` (issue #17) |
| FR-5 | Header-level summary: top-N categories/counters/combinations; optional `--category/--counter` regex, `--save` | `summarize_columns`, `print_summary` |
| FR-6 | Extract one or many columns to `col_<idx>.data` (`timestamp: value`, `NaN` for missing) with `.meta` friendly title; single pass for many columns | `extractor.py:106-367`, `scripts/extract_columns_batch.py` |
| FR-7 | Series statistics: min, max, average over numeric samples; None/NaN/bool excluded from count; `None` when no samples | `series_stats`/`numeric_samples` (`extractor.py:49-99`) — issue #18 |
| FR-8 | Capture summary: hostname(s), data point count, first/last timestamp, duration | `describe_extop_web.sh:86-141` (shell `tr/grep/awk` + `date`) |
| FR-9 | VM and VMDK listing from header | `describe_extop_web.sh:144-165` |
| FR-10 | One table **per discovered counter**, columns SCOPE/VMDK/MIN/AVG/MAX/COLUMN, sorted by average desc; idle and no-data counts in footer | `describe_extop_web.sh:20-60, 199-232` |
| FR-11 | Physical disk (`naa.*` only) read and write **driver** latency tables: AVG/MAX only (no MIN) | `describe_physical_disk.sh` |
| FR-12 | Plot one `.data` file: scale factor, title (custom > `.meta` > filename), PNG save and/or show; line chart, single series | `visualizer.py`, `scripts/visualize_data.py` |
| FR-13 | Web upload (`.csv` ext only, ≤500 MB), choose `describe` / `describe-pdisk` / `both`, return text output + file list; download generated `.png/.data/_col_ids` | `app.py:207-253`, `templates/index.html` |
| FR-14 | Output retention: delete analysis dirs older than `ESXTOP_OUTPUT_RETENTION_HOURS` (default 24; 0 = keep) on each upload | `app.py:66-92` |
| FR-15 | `/health` endpoint, container healthcheck | `app.py:256`, `Dockerfile:62` |
| FR-16 | Run report on host CSV in container without upload, read-only mount | `Makefile` `docker-stats` (issue #19) |
| FR-17 | Dark mode, collapsed "working files" list, derived footer version | `templates/index.html`, `app.py:29-54` (PRs #12/#13) |

README features **not** implemented (all unchecked in README "Planned"): threshold alerting, percentiles, CSV/JSON export, multi-file comparison, interactive HTML report, IOPS/throughput analysis in report, REST API, multi-column overlay. (Note: `Commands/sec`, `Reads/sec` etc. counters *are* auto-discovered and tabulated by FR-3/FR-10 because discovery has no counter allowlist, but there is no unit handling or dedicated analysis.)

## 6. Non-functional assessment

| Area | Rating | Assessment (with evidence) |
|---|---|---|
| **Performance (large CSVs)** | Adequate for ≤~100 MB; unproven at the 400 MB–1 GB `plan.md` targets | Extraction is single pass per counter and fast in Python (2.3 s for all 34k columns of a 41 MB file [measured]). The 13.5 s end-to-end figure is dominated by shell loops and writing 69k files [measured], not by CSV parsing. Four whole-file `cat \| tr ',' '\n' \| grep/awk` passes in `describe_extop_web.sh:86-96` are cheap at this size (~0.3 s each [measured]) but scale linearly and the hostname one pipes *every field* through awk. A physical-disk run adds two more full passes. Extrapolating linearly to 1 GB gives minutes, close to the 300 s subprocess timeout (`app.py:174`) once multiplied by the number of distinct counters (one pass each). **No benchmark on ≥400 MB exists.** |
| **Memory** | Weak at scale | `extract_multiple_columns` keeps every requested column × every row in `OrderedDict`s (`extractor.py:269-291`): ≈520 MB RSS for a 41 MB file when all columns are requested [measured]. Per-counter batches limit this in the report path, but a 1 GB capture with a wide counter (all VMDK rollups) will scale roughly ×12 of the *selected* data. `plan.md` "Performance" items (chunked parse, column pruning, RSS regression test) are all unstarted. `csv.reader` still tokenises every cell of every row even for 3 columns. |
| **Scalability / concurrency** | Single-tenant only | Web path serialises on 2 sync gunicorn workers and uses process-global `os.chdir()` (`app.py:115-116,148`); safe only because workers are separate processes with one request each (as the Dockerfile comment states). Any switch to threaded workers reintroduces the race flagged as C4 in `docs/improvement-action-plan.md`. 500 MB upload held in request handling; analysis is synchronous (browser waits up to 5 min). No queue, no job IDs, no cancel. |
| **Reliability / correctness** | Weakest area | (1) **Silent empty results**: timestamp regex is a rigid `\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}` with `fullmatch` (`extractor.py:103`); fractional-second or ISO timestamps → 0 points, exit 0, tables of `n/a` [measured]. (2) Duplicate timestamps overwrite (dict keyed by string, `TimeSeriesData.add_point`). (3) Bash scripts have **no `set -e/-u/pipefail`** (grep: none) so a failing child still ends "success". (4) Capture duration is computed with `date -d` (GNU) / `date -j -f` (macOS) on the `MM/DD/YYYY` strings (`describe_extop_web.sh:103-111`); the 2026-08-12 review flags locale risk, which I could not reproduce on GNU date and did not test on macOS, so treat it as unverified. It also yields a wrong 0-second duration or a `date` error if the timestamp is missing. (5) `row[column_index]` `IndexError` is swallowed into `None` (`extractor.py:144,290`) so an out-of-range index looks like "no data". (6) `print_column_info` prints a stray `'` (`parser.py:250`) which downstream `sed/awk` happens to tolerate. (7) Physical-disk awk regex rejects scientific notation (`describe_physical_disk.sh:140`) and omits MIN. |
| **Security** | Acceptable for localhost/lab; not for exposure | Positive: non-root container, `secure_filename` on upload and download path components (`app.py:229,247-248`), random `mkdtemp` dirs, 500 MB cap, retention pruning, read-only CSV mount for `docker-stats`, clear README warning, pinned deps. Negative: no auth/CSRF; compose publishes on all interfaces by default (`docker-compose.yml:8`); no CPU/mem/pids limits so one upload can exhaust the host; `analysis_type` not allow-listed (unknown value returns HTTP 200 success [measured]); `index.html` interpolates filenames into `innerHTML` unescaped (`index.html:484-485`, low risk because names are script-generated); upload extension-only check; no rate limit; download route has no per-session scoping so anyone who learns a `tmp*` name can fetch another user's files; no dependency scanning in CI. |
| **Usability** | Good for CLI-literate admins, mixed overall | Worst-first tables, SCOPE labels and idle/no-data footers are thoughtful (`describe_extop_web.sh:7-60`). But: Makefile Quick Start is internally inconsistent — `extract` writes `col_<id>.data` (`extractor.py:230`) while `plot` reads `$(basename $(CSV_FILE))_col_$(COL_ID).data` (`Makefile:13`), and `find-column` pipes `--limit 10` into grep (`Makefile` `find-column`), so a documented step cannot find columns beyond the first 10. The web UI cannot chart. 69k working files appear in the output list for wide captures (collapsed in UI but still produced). Report for wide captures is 40k lines in a `<pre>`. |
| **Testability** | Moderate | Package logic is testable and tested (59 tests; stats, discovery, CLI contracts, Makefile via fake docker). Gaps: no committed fixture CSV (fixtures are generated in `tests/conftest.py`), no tests for `app.py`, `plot_time_series`, timestamp variants, bounds, duplicates, or large input; test TODOs remain (`tests/test_parser.py:58`, `test_extractor.py:63`, `test_visualizer.py:52`). Business logic in bash (table rendering, hostname/duration) can only be tested via subprocess. No coverage gate, lint or type check in CI. |
| **Maintainability** | Mixed | Package split (`src/`, thin wrappers) is clean and documented. Duplication: `describe_extop.sh` (300) vs `describe_extop_web.sh` (234) are near-copies; `describe_physical_disk.sh` repeats read and write blocks verbatim (~80 lines ×2). Logic is split three ways (Python lib, bash, awk) and the web layer cannot call the library. Dead/stale material: `legacy/` (311 LOC), `docs/todo.md` (tracks legacy bugs), `docs/claude_todo.md` (completed review), `plan.md` has 41 items all unchecked although #16–#19 shipped. Version/dep metadata split between `pyproject.toml` and `requirements.txt`. |

## 7. Strengths

1. **Library-first structure** with a single source of truth for version, public API in `__init__.py`, and clear docstrings with examples.
2. **Correct statistical semantics**: `series_stats` excludes missing samples rather than treating them as zero and distinguishes "no data" from "0.0" (`extractor.py:57-99`, surfaced as `n/a` and an "idle" footer).
3. **Header-driven discovery with no counter allowlist** (`parser.py:166`): new counters appear in reports automatically.
4. **Single-pass multi-column extraction** (`extract_multiple_columns`) replaced earlier per-column scans (commit "perf: … Multiple full-file scans").
5. **Container hygiene**: multi-stage, non-root, pinned deps, healthcheck, retention, read-only host mount mode.
6. **Healthy engineering loop**: CI on push/PR, 59 passing tests, TDD-style agent pipeline (failing-test PR then implementation PR), 13 of 17 PRs merged (the other 4 are intentional failing-test PRs), all `main` runs green.
7. **Honest documentation** of risk (README no-auth warning; `docs/improvement-action-plan.md` is an unusually candid self-review, and several of its items have since been fixed).

## 8. Gaps, risks and tech debt

Status of the author's own 2026-08-12 action plan versus today's code (this is the most useful cross-check of what is still open):

| Plan item | Status @ HEAD | Evidence |
|---|---|---|
| 1 Accept real timestamps (ms/ISO) | **Open** | `extractor.py:103` unchanged; reproduced [measured] |
| 2 Fail loud on zero samples | **Open** (partly mitigated: report now says "N with no numeric samples") | exit 0 on all-`n/a` [measured] |
| 3 Makefile extract/plot filename contract | **Open** | `Makefile:13` vs `extractor.py:230` |
| 4 `make find-column` `--limit 10` | **Open** | `Makefile` `find-column` |
| 5 Committed fixture + tests | **Partial** (generated fixtures; no ms/ISO/dup tests) | `tests/conftest.py` |
| 6 Remove `os.chdir` in `app.py` | **Open, mitigated** by sync gunicorn workers | `app.py:115`, `Dockerfile:65-67` |
| 7 Harden Docker | **Mostly done** (non-root, gunicorn, retention, README warning). Remaining: loopback bind default, mem/pids limits, `analysis_type` allow-list | PR #8 |
| 8 One Python capture overview (kills 4 scans + `date`) | **Open** | `describe_extop_web.sh:86-111` |
| 9 `set -euo pipefail` | **Open** | no matches in `scripts/*.sh` |
| 10 Object/instance split on `ColumnMetadata` | **Open** (VMDK discovery got its own regex instead) | `parser.py:160-163` |
| 11 De-duplicate describe scripts | **Open** | 300 + 234 LOC |
| 12 Better stats | **Partial**: min/avg/max in Python for VMDK (#18); no percentiles; pdisk still awk avg/max | |
| 13 CI + lint + single-source deps | **Partial**: CI done; no ruff/mypy, no LICENSE, `[web]` extra absent, SyntaxWarnings remain | `ci.yml`, §4.6 |
| 14 Bounds checks | **Open** | `extractor.py:144,290` |
| 15 Device coverage (`eui.*`/`t10.*`/NVMe) + stray `'` + `plt.close()` | **Open** | `describe_physical_disk.sh:68`, `parser.py:250`, no `plt.close` in `src` |
| 16–22 Product items | **Open** | README "Planned" |

Additional risks found in this review (not in the author's plan):
- **R1** `plan.md` is the automation's source of truth but is never updated: all 41 items remain `- [ ]` although #16–#19 merged. The slicer fingerprints items, so it will not re-slice them, but humans reading `plan.md` get a false picture.
- **R2** Issue #29 asks for the *opposite* of the `plan.md` bug it was sliced from. `plan.md:45` says selecting a missing category should exit non-zero and print closest matches "instead of writing an empty chart"; #29's body says that behaviour is current and the desired behaviour is to write an empty chart with exit 0. The agent pipeline will implement the wrong requirement unless the issue is corrected.
- **R3** Agent pipeline fragility: issues #17–#19 hit "Stage 3 aborted — does not rebase cleanly" (conflict in `tests/conftest.py`) three times before being resolved by hand; #28/#29 aborted at Stage 2 because the agent wrote `.agent/issue.md`/`report.json` (non-test files) and have been stuck since 2026-09-09. Net: development has been idle ~12 weeks (last commit 2026-09-05; today 2026-12-02).
- **R4** Bash 4 dependency (`declare -A`) breaks the host-side `make describe` on stock macOS bash 3.2 (the script even has a macOS `date` branch, so macOS is intended). Not verified on a Mac.
- **R5** Unbounded working-file explosion (≈2 files per column) and 40k-line reports on wide captures [measured]; a 1 GB capture with 50k+ columns will produce hundreds of thousands of files in the output volume.
- **R6** Python support claim `>=3.8` with CI on 3.11 only; the image pins numpy 2.x/matplotlib 3.11 (3.10+ only), so `requirements.txt` and `pyproject.toml` already disagree on supported Pythons.
- **R7** No LICENSE file; `pyproject.toml` says MIT.
- **R8** README tag `2026.8.16` is one release behind.
- **R9** 17 merged branches remain on origin (9 feature/chore/CI/`issue-1` branches plus 8 `agent/*` branches); `agent/*` branches are clutter and confuse the pipeline's own branch naming.
- **R10** `.gitignore` ignores `*.png` while `visualisation_example.png` is tracked (updates need `git add -f`).

## 9. Recommended target architecture and phased roadmap

### 9.1 Target architecture (principle: one core, thin shells)

```mermaid
flowchart LR
  CSV[(esxtop CSV)] --> CORE
  subgraph CORE["esxtop_visualizer core (pure Python)"]
    HDR[header index<br/>object/instance/counter] --> SEL[column selector<br/>category / VM / device filters]
    SEL --> STRM[streaming reader<br/>one pass, only selected columns<br/>timestamp parser: US, ms, ISO]
    STRM --> AGG[aggregates: min/avg/max/p50/p95/p99<br/>thresholds]
    STRM --> SER[(series store<br/>numpy/array, not dict-of-str)]
    OVR[capture overview<br/>host, samples, interval]
  end
  AGG --> REP[report renderer<br/>text / CSV / JSON]
  SER --> CHT[chart renderer<br/>PNG/SVG, optional Plotly HTML]
  CORE --> CLI2[single CLI: esxtop-viz describe | list | stats | chart | all]
  CORE --> WEB2[Flask app calls library directly<br/>job id + background worker + progress]
  CLI2 --> MK2[Makefile = thin aliases]
  WEB2 --> IMG[Docker image: gunicorn, limits, loopback default]
```

Design rules: (1) the web app and CLI call the same library functions, so there is one place to fix a bug and one place to test; (2) bash scripts shrink to a ≤10-line wrapper or disappear; (3) the reader parses only the timestamp column plus requested columns (stream/column-pruned); (4) results are explicit: zero samples = non-zero exit / `success=false` with a reason; (5) outputs go to one per-run directory with an index, not `col_*.data` explosions (aligns with `plan.md` Phase 3 layout `<vm>/<vmdk>/<category>.{png,txt}`).

### 9.2 Phased roadmap

Effort scale: S ≤ 0.5 day, M ≈ 1–3 days, L ≥ 1 week. Phases reuse the author's `plan.md` phases where they exist.

| Phase | Theme | Deliverables | Effort | Exit gate |
|---|---|---|---|---|
| **0 — Housekeeping (this week)** | Make the repo's own signals true | Update `plan.md` checkboxes for #16–#19; fix/close #29 (R2); close stale #3/#4/#5/#7 (see BACKLOG); delete 17 merged branches; add LICENSE; fix README tag and `SyntaxWarning`s; delete or archive `docs/todo.md`, `docs/claude_todo.md` | S | Backlog matches reality; zero warnings in `pytest` |
| **1 — Trustworthy results** | Stop silent wrong/empty answers | Timestamp parser (US/ms/ISO) shared by extractor, visualizer and a Python capture-overview; fail-loud on zero samples; bounds check; duplicate-timestamp handling; `set -euo pipefail`; Makefile contract fix (`extract`→`plot`, `find-column`); committed fixtures + tests for each | M | Synthetic ms/ISO captures produce non-zero tables; `make extract plot-save` works from README as written |
| **2 — One engine** | Remove bash duplication and the shell-out | `esxtop-viz` CLI (`describe/list/stats/chart/all`); Flask calls library in-process (no `os.chdir`, no subprocess); one describe implementation for web+CLI+pdisk; `analysis_type` allow-list; `[web]` extra in `pyproject.toml` | M–L | `describe_extop*.sh` ≤ wrappers; `app.py` has tests; dependencies single-sourced |
| **3 — Chart + coverage** (`plan.md` Ph.2–3) | Charts in the container, every category | `--category` chart (issue #28, with test-first), per-run output layout and index, CSV/JSON export, physical/NVMe devices (`naa/eui/t10`), percentiles/thresholds | L | One command yields text+chart per category for a sample; JSON export validated by tests |
| **4 — Scale** (`plan.md` Performance) | 1 GB captures | Column-pruned streaming reader; numeric arrays instead of dict-of-strings; progress reporting; RSS regression test; mem/CPU limits documented; bounded worker pool for charts; async job + polling in web | L | 1 GB synthetic capture completes under a documented RSS budget and time budget in CI (nightly) |
| **5 — Ship & operate** | Release hygiene | GitHub Actions publish workflow for Docker Hub (multi-arch) on tag; Dependabot; ruff + mypy; loopback bind default + compose `mem_limit`/`pids_limit`; CHANGELOG; optional auth if shared service is wanted | M | Tagging `vX` publishes image and updates README tag automatically |
| **6 — Roadmap features** | README "Planned" | CPU `%RDY` (`plan.md` Ph.4), before/after comparison, interactive HTML report, REST API (only with auth) | L | Driven by actual user demand |

## 10. Success metrics

| Metric | Today | Target |
|---|---|---|
| Fixture CSV variants producing non-zero data (US, ms, ISO) | 1 of 3 | 3 of 3 |
| Silent-empty-result paths (exit 0 with all `n/a`) | ≥1 (ms timestamps) | 0; zero samples ⇒ non-zero exit/`success:false` |
| Documented Quick Start steps that work as written | extract→plot broken; find-column limited | 100 % (CI smoke test runs README commands on fixture) |
| Test count / suite time | 59 / ~2 s | ≥100 incl. `app.py` routes and 3 timestamp formats; coverage ≥80 % on `src/` |
| Peak RSS for 1 GB capture, filtered run | unmeasured (≈12.6× file for all columns on 41 MB) | ≤ ~1.5 GB documented budget, enforced by regression test |
| End-to-end time, 400 MB capture, web | unmeasured | < 120 s (under the 300 s timeout) |
| Files written per run (34.5k-column capture) | 69,003 | ≤ a few hundred (per-category outputs) |
| Lines of bash for report logic | ~770 | < 50 |
| Open `plan.md` checkboxes reflecting reality | 41/41 unchecked | accurate |
| Open issues with agent `Stage aborted` and no human action > 30 days | 2 | 0 |
| Time since last commit | 88 days | cadence of ≥ 1 PR / month while active |
| CI | tests only | tests + lint + type + dep audit + image build |

## 11. Open questions

1. **Real data**: do real esxtop exports (ESXi 7/8) ever include fractional seconds or other timestamp formats, or only `MM/DD/YYYY HH:MM:SS`? Which ESXi versions and typical capture sizes (columns × rows) matter? A single anonymised header would settle several design choices.
2. **Audience**: is this a personal local tool (keep it simple, bind to loopback), or a shared team service (then auth, job queue, REST API become in-scope)? `docs/improvement-action-plan.md` says pick one first.
3. **Charts in the container**: should the web UI render charts (Phase 2), or is the web UI intentionally text-only with charts via CLI?
4. **Agent pipeline**: is `agentic-dev` meant to keep running? #28/#29 have been stuck since 2026-09-09; should `.agent/*` files be allowed in Stage 2, or should the agent write them to an ignored path?
5. **#29 intent**: is "write an empty chart for a missing category" really wanted, or is `plan.md:45` (non-zero exit + closest matches) correct? (Recommend the latter; see BACKLOG.)
6. **Docker Hub publishing**: where does the multi-arch publish happen today (no workflow in repo)?
7. **Supported platforms**: is macOS host usage (bash 3.2) in scope, and what is the minimum Python (3.8 declared vs 3.10+ effectively required by pinned deps)?
8. **Legacy**: can `legacy/` and the two stale TODO docs be deleted?
9. **Threshold defaults**: README plans >20 ms warn / >50 ms critical; are these right for the author's environments (flash vs spinning)?
