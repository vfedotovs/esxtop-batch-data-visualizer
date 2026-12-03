# Backlog Assessment: esxtop-batch-data-visualizer

Companion to `PRD.md`. Assessed **2026-12-02 (Europe/Dublin)** against `main` @ 2026-09-05. Repo: https://github.com/vfedotovs/esxtop-batch-data-visualizer

**Method.** GitHub REST API (unauthenticated): issues, PRs, comments, milestones, releases, branches, labels, Actions runs. Plus the clone: `grep` for TODO/FIXME/XXX/HACK, `plan.md`, `docs/*`, README roadmap. Statuses were checked against the code, not taken from issue state.

**Scales.** Effort: **S** ≤ 0.5 day · **M** 1–3 days · **L** ≥ 1 week. Priority: **P0** silent wrong/empty results or a documented workflow that is broken · **P1** do next, unblocks others or removes a real risk · **P2** planned product value · **P3** later / nice to have. Recommendations: *do now · later · close as stale · merge · needs info*.

---

## 0. Summary and counts

| Source | Count | Notes |
|---|---|---|
| **Open GitHub issues** | **6** (#3, #4, #5, #7, #28, #29) | 4 are from June 2025 and are largely done or superseded; 2 are agent-generated, stuck since 2026-09-09 |
| **Open pull requests** | **0** | 17 PRs ever, 13 merged, 4 closed unmerged (the intentional "failing tests" PRs #21–#24) |
| **Milestones / Projects** | 0 / not queried | Milestone API returns `[]`; Projects need auth (not checked) |
| **TODO / FIXME / XXX / HACK in code** | **3** (all `# TODO: Add tests with actual sample … data` in `tests/`) | No FIXME/XXX/HACK anywhere |
| **Roadmap/TODO files** | `plan.md` **41 unchecked / 0 checked**; `docs/todo.md` 5 unchecked; `README.md` roadmap 9 planned; `docs/improvement-action-plan.md` 22 numbered items; `docs/claude_todo.md` 2 open | `plan.md` is stale: 6 of its items shipped but none are ticked |
| **CI** | Last run on `main` 2026-09-05: **success**; all 5 `main` runs green | Only failures: 3 `agent/tests/*` PR runs on 2026-08-30 that were failing-by-design |
| **Stale branches** | **17** remote branches fully merged into `main` and not deleted (8 `agent/*`, 9 feature/chore/CI) | `git branch -r --merged origin/main` |
| **Releases** | v1.0.0, v2.0.0, v2026.8.16, v2026.8.17 | No release since 2026-08-16; README tag is one behind |
| **Activity** | 76 commits, 1 contributor; last commit 2026-09-05 (88 days ago) | Bursty: May–Jun 2025 (21), Feb 2026 (21), Aug 2026 (26), Sep 2026 (8) |

**Plain verdict:** the *GitHub* backlog is tiny (6 issues, 0 PRs) and mostly stale. The *real* backlog lives in files (`plan.md`, the 2026-08-12 improvement plan, README roadmap) and in code-review findings; the highest-value work is the still-open **correctness** items from the author's own review (timestamps, fail-loud, broken Makefile Quick Start), not new features.

---

## 1. Inventory: GitHub issues and PRs

### 1.1 Open issues

| # | Link | Title | Opened | Labels | Status (verified) | Category | Effort | Impact | Priority | Depends on | Recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 3 | [#3](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/3) | Feature: Enhance describe.sh to generate latency summary tables | 2025-06-09 | enhancement | **Mostly done.** Read/write VMDK tables exist and include the SCSI name (`scripts/describe_extop_web.sh`; README "VMDK Read/Write latency summary tables" ticked). **Not done:** requirement 1 (move `col_*.data` into a subfolder) — files still land in cwd/output dir, and that is the cause of the 69k-file explosion in PRD §4.6 | Feature (residual: debt) | S (residual) | Low | P3 | #D1 (per-run output layout) | **Close as done**, with a comment pointing the residual item to new issue "Write per-run output into a subdirectory" |
| 4 | [#4](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/4) | Feature: describe.sh read/write latency tables for all naa devices | 2025-06-09 | enhancement | **Done** for `naa.*` (`scripts/describe_physical_disk.sh`; README "Physical Disk SCSI Device analysis" ticked). Gaps (`eui.*`/`t10.*`/NVMe, no MIN column) tracked separately | Feature | — | — | P3 | — | **Close as done**; track device-type coverage in new issue #D6 |
| 5 | [#5](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/5) | Docs: Basic Feature Roadmap — esxtop visualizer | 2025-06-09 | documentation | **Superseded.** Roadmap is now `README.md` "Feature Roadmap" and `plan.md`. Its Phase 1–2 items (parse, tables) and Phase 4 (plot, PNG) are implemented; fzf search/time-window filtering and `analyze.sh` CLI were dropped | Docs | S | Low | P3 | — | **Close as stale**; roadmap lives in README/`plan.md` |
| 7 | [#7](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/7) | BUG: improve performance for describe.sh | 2025-06-10 | enhancement | **Partly resolved.** Batch extraction (one pass per counter) landed (commit "perf: … Multiple full-file scans") and progress output exists for some steps. Still open: describe pipeline writes 1 `.data` + 1 `.meta` per column (69k files on a 34k-col capture [measured]); VM-then-select-VM flow (Proposal-1) not implemented; NVMe-in-VM-list complaint no longer applies (discovery matches only `Virtual Disk(...)`) | Bug/perf | M | Medium | P2 | #D1, #D5 | **Close as stale**, replace with focused issues #D1 (output explosion) and #D5 (single-pass overview). Add a measured benchmark rather than "multiple minutes" |
| 28 | [#28](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/28) | Add `--category <name>` flag to render a time-series chart for one VMDK category | 2026-09-09 | agent-generated, needs-tests, agent-failed, feature | **Open, blocked.** Comment: "Stage 2 aborted — agent touched non-test files: `.agent/issue.md`". No chart path exists in the container; building blocks exist (`discover_vmdk_categories`, `extract_multiple_columns`, `visualize`) | Feature (plan.md Phase 2) | M | High (first chart in the container) | P1 | Fix pipeline abort (#D12); timestamp fix #A1 so chart input is trustworthy | **Do now** after unblocking: either re-run Stage 2 with `.agent/` git-ignored or implement by hand test-first. Acceptance criteria are good; add "x-axis from CSV timestamp, y-label with counter name" from `plan.md` Phase 2 |
| 29 | [#29](https://github.com/vfedotovs/esxtop-batch-data-visualizer/issues/29) | Write empty chart for non-existent manually selected category | 2026-09-09 | bug, agent-generated, needs-tests, agent-failed | **Requirements inverted.** `plan.md:45` says: selecting a missing category should *exit non-zero and print the closest category names instead of writing an empty chart*. The issue claims that is the current behaviour and asks for exit 0 + empty chart + no error text. The `--category` chart does not exist yet, so there is no "current behaviour" to fix. Stage 2 aborted (`.agent/*` files) | Bug (spec error) | S | Medium (would implement the wrong behaviour) | P1 (to correct, not to build) | #28 | **Needs info → rewrite or close.** Recommended: close, then fold the plan.md wording into #28 as an acceptance criterion ("unknown category ⇒ non-zero exit, list closest matches, no chart written"). Ask the author which behaviour he wants |

### 1.2 Open pull requests

None. Closed-unmerged PRs for the record: #21–#24 (failing-test scaffolding branches, intentionally not merged; their runs are the only red CI).

### 1.3 Recently closed (last 90 days) — context only

| # | Title | Closed | Outcome |
|---|---|---|---|
| 16–19 | Discover all VMDK categories; `--list-categories`; min/max/avg; `make docker-stats` | 2026-08-30 to 09-05 | Delivered via PRs #20, #27, #25, #26; #17–#19 needed manual conflict resolution after "Stage 3 aborted" (3 comments each) |
| 15 | CI workflow | 2026-08-30 | Merged |
| 8–14 | Docker hardening, versioning, dark mode, report formatting, releases | 2026-08-16 | Merged |

---

## 2. Inventory: TODO / FIXME / XXX / HACK in code

| # | Location | Text | Category | Effort | Priority | Recommendation |
|---|---|---|---|---|---|---|
| T1 | `tests/test_parser.py:58` | `# TODO: Add tests with actual sample CSV data` | Debt (tests) | S | P2 | Stale: discovery tests with generated CSVs now exist (`tests/conftest.py`), but there is still no ms/ISO/duplicate/bounds coverage. **Do now** as part of #D2 (fixtures); then delete the TODO |
| T2 | `tests/test_extractor.py:63` | `# TODO: Add tests with actual sample CSV data` | Debt (tests) | S | P2 | Same as T1; extractor tests with real rows are the regression net for the timestamp fix |
| T3 | `tests/test_visualizer.py:52` | `# TODO: Add tests with actual sample data files` | Debt (tests) | S | P2 | **Do now** with #D2: round-trip `.data` → `load_data_file` → PNG existence test |

No FIXME/XXX/HACK markers. (Larger "known problems" are written as prose in docs, inventoried below.)

---

## 3. Inventory: roadmap / TODO files

### 3.1 `plan.md` (the agent slicer's source of truth) — 41 items, all unchecked

Status verified against code and issues. IDs are mine (`PM-<phase>.<n>`). Items marked **Done** (PM-1.1–1.4, 1.7, H.3) should be ticked (`- [x]`) so humans see reality.

| ID | Item (abridged) | Status | Cat. | Effort | Impact | Pri. | Depends on | Recommendation |
|---|---|---|---|---|---|---|---|---|
| **Phase 1 — All VMDK categories, text** | | | | | | | | |
| PM-1.1 | Discover every VMDK category | **Done** (#16/#20, `parser.py:166`) | feature | — | — | — | — | Tick the box |
| PM-1.2 | `--list-categories` machine-readable | **Done** (#17/#27) | feature | — | — | — | — | Tick the box |
| PM-1.3 | Text report min/max/avg | **Done** (#18/#25) | feature | — | — | — | — | Tick the box |
| PM-1.4 | `make` target for container stats on host CSV | **Done** (#19/#26, `make docker-stats`) | feature | — | — | — | — | Tick the box |
| PM-1.5 | (bug) category matching insensitive to case/space/punctuation | **Unclear/likely moot for discovery** (discovery has no allowlist; search is `re.IGNORECASE`); relevant only to `--category` selection | bug | S | Low | P2 | #28 | Needs info → fold into #28's matcher |
| PM-1.6 | Report as table **and** CSV/JSON | Open | feature | M | High | P2 | #A12 stats | Later (after correctness); see #D8 |
| PM-1.7 | Categories with no samples reported explicitly | **Done** for VMDK/pdisk (`n/a` rows + "N with no numeric samples", idle count) | feature | — | — | — | — | Tick the box; separate bug stays open for *zero timestamps matched* (#D1) |
| **Phase 2 — Chart for a selected category** | | | | | | | | |
| PM-2.1 | `--category` renders a chart in container | Open = **#28** | feature | M | High | P1 | #A1, #D12 | Do now (via #28) |
| PM-2.2 | Chart output path/format (PNG/SVG)/size configurable | Partial: `-o` path only (`visualize_data.py`); no format/size flags | feature | S | Medium | P2 | PM-2.1 | Later |
| PM-2.3 | Axes labelled with counter + unit; x from CSV timestamp | Partial: x-axis is timestamps; y-label is generic "Value" (`visualizer.py:182`); no unit | feature | S | Medium | P2 | PM-2.1 | Later |
| PM-2.4 | Single invocation gives chart + stats block | Open | feature | S | Medium | P2 | PM-2.1 | Later |
| PM-2.5 | (bug) unknown category ⇒ non-zero exit + closest names | Open; contradicted by #29 | bug | S | Medium | P1 | PM-2.1 | Do with #28; resolve #29 contradiction first |
| PM-2.6 | Min/max/avg reference lines on chart | Open | feature | S | Low | P3 | PM-2.1 | Later |
| **Phase 3 — Full coverage** | | | | | | | | |
| PM-3.1 | One command: stats + chart for every VMDK category | Open | feature | L | High | P2 | PM-2.x, #D1 | Later |
| PM-3.2 | Read/write latency per VMDK per VM | Open as chart; latency *tables* exist | feature | M | Medium | P2 | PM-3.1 | Later |
| PM-3.3 | Read/write commands/s per VMDK | Open as chart; counters auto-tabulated | feature | M | Medium | P2 | PM-3.1 | Later |
| PM-3.4 | Read/write throughput per VMDK | Open | feature | M | Medium | P2 | PM-3.1 | Later |
| PM-3.5 | Same for `naa.*` devices | Open (tables exist, avg/max only, no charts) | feature | M | Medium | P2 | PM-3.1 | Later |
| PM-3.6 | Same for NVMe devices | Open; NVMe silently omitted today | feature | M | Medium | P2 | #D6 | Later; needs sample NVMe header (needs info) |
| PM-3.7 | Per-run dir `<vm>/<vmdk>/<category>.{png,txt}` | Open | feature | M | High | P1 | — | Do early: also fixes 69k-file explosion (#D1) |
| PM-3.8 | Run-level summary index (MD/HTML) | Open | feature | M | Medium | P2 | PM-3.7 | Later |
| PM-3.9 | Bounded worker pool for chart rendering | Open | feature | M | Medium | P3 | PM-3.1 | Later |
| PM-3.10 | `--only/--exclude` filters | Open | feature | M | Medium | P2 | PM-3.1 | Later |
| PM-3.11 | One failing category is logged and skipped; non-zero exit + summary | Open | feature | S | High | P1 | PM-3.1 | Design in from the start of PM-3.1 |
| **Phase 4 — CPU %RDY** | | | | | | | | |
| PM-4.1 | Per-VM `%RDY` min/max/avg | Open | feature | M | Medium | P3 | #D5 | Later (lowest priority per `plan.md`) |
| PM-4.2 | `%RDY` chart per VM | Open | feature | S | Medium | P3 | PM-4.1 | Later |
| PM-4.3 | Normalise per vCPU; threshold flag | Open | feature | M | Medium | P3 | PM-4.1 | Later; needs vCPU count source (needs info) |
| PM-4.4 | `%RDY` in full run + index | Open | feature | S | Low | P3 | PM-3.8 | Later |
| **Performance — up to 1 GB** | | | | | | | | |
| PM-P.1 | Load 1 GB without exhausting memory (chunked parse) | Open; today ≈12.6× file size when many columns selected [measured] | feature/debt | L | High | P1 | — | Do after correctness; see #D9 |
| PM-P.2 | Parse only needed columns | Open (reader tokenises all cells) | feature | M | High | P1 | PM-P.1 | Same epic as PM-P.1 |
| PM-P.3 | Text + chart share one CSV load | Open | refactor | M | Medium | P2 | PM-2.4 | Later |
| PM-P.4 | Progress indicator for long loads | Open | feature | S | Medium | P2 | — | Later |
| PM-P.5 | Regression test: ~1 GB CSV, assert peak RSS | Open | CI/test | M | High | P2 | PM-P.1 | Later; nightly job, not per-PR |
| PM-P.6 | Document and enforce container mem/CPU limits | Open (compose has none) | feature/ops | S | Medium | P1 | — | Do soon, cheap |
| **Container & packaging** | | | | | | | | |
| PM-C.1 | Entrypoint subcommands `list/stats/chart/all` | Open | refactor | M | High | P2 | #D3 (library-first CLI) | Later |
| PM-C.2 | Explicit input/output bind mounts; host uid/gid ownership | Partial: input mount `ro` via `docker-stats`; output still `/tmp/esxtop_output`, uid 10001 | feature | S | Medium | P2 | — | Later |
| PM-C.3 | `make` targets per phase (`stats/chart/all/rdy`, `CSV=`, `OUT=`) | Partial (`docker-stats` only) | feature | S | Medium | P2 | PM-C.1 | Later |
| PM-C.4 | (bug) run without mounted CSV ⇒ actionable message | **Done for `make docker-stats`** (checks file first, `Makefile:84-88`); not for bare `docker run` entrypoint (it is gunicorn, no CSV expected) | bug | S | Low | P3 | PM-C.1 | Revisit with subcommand entrypoint |
| **Housekeeping (docs/chore)** | | | | | | | | |
| PM-H.1 | Document category naming, run layout, every CLI flag in README | Partial (`--list-categories` documented) | docs | S | Medium | P2 | PM-3.7 | Later |
| PM-H.2 | Worked full-run example + sample summary index | Open | docs | S | Low | P3 | PM-3.8 | Later |
| PM-H.3 | Pin CSV/charting deps in image, record versions | **Done** (`requirements.txt` fully pinned, `Dockerfile:14`) | chore | — | — | — | — | Tick the box |

### 3.2 `docs/improvement-action-plan.md` (2026-08-12) — status of its 22 items

| ID | Item | Status @ HEAD | Cat. | Effort | Impact | Pri. | Depends on | Recommendation |
|---|---|---|---|---|---|---|---|---|
| A1 | Accept real timestamps (ms/ISO), key by datetime | **Open**, reproduced [measured]: `TIMESTAMP_PATTERN` `fullmatch`, 0 points for `…:45.123` (`extractor.py:103`) | bug | M | **High** (silent empty results) | **P0** | — | **Do now** → #D1 |
| A2 | Fail loud when zero samples extracted | **Open**: exit 0 and `n/a` table [measured] | bug | S | **High** | **P0** | A1 | **Do now** |
| A3 | Fix Makefile extract→plot filename contract | **Open** (`Makefile:13` vs `extractor.py:230`) | bug | S | High | **P0** | — | **Do now** → #D4 |
| A4 | Remove `--limit 10` from `make find-column` | **Open** | bug | S | High | **P0** | — | **Do now** → #D4 |
| A5 | Committed fixtures + tests for A1–A4 | **Partial** (generated fixtures only) | debt (tests) | M | High | P1 | — | **Do now** → #D2 |
| A6 | Remove `os.chdir` in `app.py` | **Open**, mitigated by sync workers (`Dockerfile:65-67`) | debt | M | Medium | P2 | #D3 | Later; becomes moot if web calls the library |
| A7 | Harden Docker for local use | **Mostly done** (non-root, gunicorn, retention, README warning). Remaining: loopback bind default, `mem_limit`/`pids_limit`, `analysis_type` allow-list [measured: bogus type → 200 success] | debt/security | S | Medium | P1 | — | **Do now** (remainder) → #D7 |
| A8 | Python capture overview replacing 4 shell scans and `date` | **Open** | debt/perf | M | Medium | P2 | A1 | Later → #D5 |
| A9 | `set -euo pipefail` + empty-match guards in all shell scripts | **Open** (no matches in `scripts/*.sh`) | bug/debt | S | High | P1 | — | **Do now** → #D10 |
| A10 | Parse object/instance/counter in `ColumnMetadata` | **Open** (VMDK has its own regex) | debt | S | Low | P3 | — | Later |
| A11 | De-duplicate `describe_extop.sh` / `_web.sh` | **Open** (300 + 234 LOC) | debt | M | Medium | P2 | A8 | Later; best done as "port to Python" (#D3) |
| A12 | Fix summary stats; percentiles | **Partial**: VMDK stats in Python (#18); pdisk still awk avg/max, regex rejects scientific notation; no p50/p95/p99 | feature/bug | M | Medium | P2 | — | Later → #D8 |
| A13 | CI + lint + single-source deps + LICENSE | **Partial**: CI done; no ruff/mypy; no LICENSE; no `[web]` extra; `SyntaxWarning`s | CI/debt | S | Medium | P1 | — | **Do now** → #D11 |
| A14 | Bounds-check column indices / short rows | **Open** | bug | S | Medium | P1 | A2 | Do with A2 |
| A15 | Device coverage (`eui.*`, `t10.*`), stray `'`, `plt.close()` | **Open** | bug/debt | S | Low | P2 | — | Later → #D6 |
| A16 | CSV/JSON export of summary tables | Open | feature | S | Medium | P2 | A12 | Later (same as PM-1.6) |
| A17 | Unified Typer/Click CLI | Open | feature | M | Medium | P2 | — | Later (same as PM-C.1) |
| A18 | Interactive HTML report (Plotly) | Open | feature | M | Medium | P3 | PM-3.x | Later |
| A19 | IOPS/throughput next to latency | Open | feature | M | Medium | P3 | — | Later (counters already discovered) |
| A20 | Before/after comparison | Open | feature | L | Medium | P3 | — | Later; needs a user |
| A21 | REST API + job queue | Open | feature | L | Medium | P3 | auth decision | Later; only if shared service |
| A22 | Streaming / column-pruned parser | Open | perf | L | High | P1 | — | = PM-P.1/P.2; epic |

### 3.3 Other doc backlogs

| Item | Status | Recommendation |
|---|---|---|
| `docs/todo.md` (5 unchecked items about `legacy/*` scripts and `describe_extop.sh` globbing) | **Stale**: all but the globbing refer to archived/fixed code (`docs/improvement-action-plan.md:187-192` already says not to treat it as the backlog) | **Close as stale**: delete or replace with a pointer to `plan.md` |
| `docs/claude_todo.md` (completed 2026-02 review; open items #6 "Stale todo.md", #7 "No tests or CI/CD" (CI+tests now exist), #8 shell fragility, #9 input validation) | Mostly done/stale; #8/#9 duplicated by A9/A1/A14 | Archive or delete |
| README "Planned" (9 unchecked: threshold alerting, percentiles, CSV/JSON export, comparison, Plotly report, IOPS/throughput, REST API, multi-column overlay, "expand test coverage with fixtures") | Open, feature wishlist; overlaps A12/A16/A18–A21 | Keep README as public roadmap; link to issues once created |
| `legacy/` (5 scripts, 311 LOC) | Dead, marked do-not-use | **Close as stale**: delete in a single commit (history preserves it) |

### 3.4 Stale branches (17)

All merged into `main` and safe to delete from the remote (**not done by this review**): `agent/impl/16…19`, `agent/tests/16…19`, `ci/add-pytest-workflow`, `dark-mode`, `docker-hardening`, `dynamic-version`, `issue-1`, `readme-docker-pull`, `release-2026.8.17`, `report-formatting`, `version-bump-2026.8.16`. Category: chore · Effort S · Priority P2 · Recommendation: **do now** (enable "automatically delete head branches" in repo settings to stop recurrence).

---

## 4. Prioritised top-10 next steps

| Rank | Step | Covers | Pri. | Effort | Why now |
|---|---|---|---|---|---|
| 1 | **Make the timestamp parser accept US, fractional-second and ISO formats, key by parsed datetime, and exit non-zero (`success:false` in the web path) when zero samples are extracted; add bounds check for column index.** | A1, A2, A14, #D1 | **P0** | M | Only finding that silently produces plausible-looking empty output (reproduced: exit 0, "Data points: 0", all `n/a`). A performance tool must not do this. |
| 2 | **Fix the Makefile Quick Start**: one filename for `extract`→`plot`; drop `--limit 10` from `find-column`; add a smoke test that runs the README commands on a fixture. | A3, A4, #D4 | **P0** | The documented first-use path is broken; fix is S. |
| 3 | **Backlog hygiene (≤ 1 hour)**: close #3/#4/#5/#7 with pointers; rewrite or close #29 (spec contradicts `plan.md:45`); tick the 6 done `plan.md` boxes; delete 17 merged branches; add LICENSE; delete `docs/todo.md`, `docs/claude_todo.md`, `legacy/`. | #3 #4 #5 #7 #29, PM ticks, §3.3–3.4, A13 part | P1 | S | Makes the backlog trustworthy and stops the agent pipeline from implementing a wrong requirement. |
| 4 | **Commit fixtures and tests for steps 1–2** (US/ms/ISO files, duplicate timestamps, short rows, round-trip `.data`→PNG, `app.py` `/upload` and `/download` routes); remove the 3 TODOs. | A5, T1–T3, #D2 | P1 | Regression net; the TODO comments admit the gap. |
| 5 | **Shell and web safety pass**: `set -euo pipefail` + empty-match guards; allow-list `analysis_type`; compose default `127.0.0.1:5000`, `mem_limit`/`pids_limit`; escape file names in `index.html`. | A9, A7 remainder, PM-P.6, #D7, #D10 | P1 | Small, cheap, removes "failure looks like success" and resource-exhaustion risk. |
| 6 | **Unblock the agent pipeline and ship `--category` chart (#28)** test-first, with the unknown-category rule from `plan.md:45`; git-ignore `.agent/` so Stage 2 stops aborting. | #28, PM-2.1, PM-2.5, #D12 | P1 | First user-visible new capability; both open agent issues have been dead since 2026-09-09. |
| 7 | **Stop emitting `col_*.data`/`.meta` for report-only runs; write results to a per-run directory** (`<vm>/<vmdk>/<category>…`). | #3 residual, #7, PM-3.7, #D1b | P1 | 69k files / 275 MB / 40k report lines on a 41 MB synthetic capture [measured]; worse at 1 GB; prerequisite for Phase 3. |
| 8 | **One engine**: replace the four shell scans and `date` with a Python capture-overview, then port the describe pipeline into the package (single CLI `describe/list/stats/chart`), have `app.py` call the library in-process. | A8, A11, A6, PM-C.1, A17, #D3, #D5 | P2 | Removes ~770 lines of duplicated bash, kills the `os.chdir` race for good, makes everything testable. |
| 9 | **CSV/JSON export + percentiles (p50/p95/p99) + threshold flags** in the report, with pdisk reaching parity (MIN, scientific notation). | PM-1.6, A12, A16, README planned, #D8 | P2 | Highest product value once results are trustworthy; cheap on top of `series_stats`. |
| 10 | **Large-capture performance epic**: column-pruned streaming reader, numeric arrays instead of dict-of-strings, progress output, nightly ~1 GB RSS regression test; first publish a benchmark (the repo has none). | PM-P.1–P.5, A22, #D9 | P2 (P1 if >400 MB captures are routine) | Today ≈520 MB RSS for 41 MB when all columns are requested [measured]; `plan.md` targets 1 GB. |

---

## 5. Gaps that should become new issues (draft titles — nothing was filed)

| Draft ID | Draft title | Type | Pri. | Effort | Notes |
|---|---|---|---|---|---|
| D1 | `extract`/describe silently reports "no data" for fractional-second or ISO timestamps; accept them and exit non-zero when 0 samples are parsed | bug | P0 | M | Repro: `/workspace/esxtop-prd/sample/gen.py … ms` → 0 data points, all `n/a`. Include duplicate-timestamp collision fix |
| D1b | Report-only runs write 2 files per column (69k files on a 34k-column capture); write results into a per-run directory | debt/perf | P1 | M | Residual of #3 req. 1 and #7 |
| D2 | Add committed fixture CSVs (US/ms/ISO, naa, short/duplicate rows) and tests for extractor, visualizer round-trip and `app.py` routes | CI/test | P1 | M | Retire the 3 TODOs |
| D3 | Port describe pipeline from bash to the package; `app.py` calls the library instead of shelling out | debt | P2 | L | Subsumes `os.chdir` race, script duplication, `declare -A` bash-4 issue |
| D4 | Makefile: `extract` output name doesn't match `plot` input; `find-column` only scans first 10 columns | bug | P0 | S | Add README smoke test |
| D5 | Replace four full-file `cat \| tr \| grep/awk` passes and `date` arithmetic in `describe_extop_web.sh` with a header/timestamp-column Python overview | perf/debt | P2 | M | |
| D6 | Physical-disk coverage: include `eui.*`, `t10.*`, NVMe; add MIN column; accept scientific-notation values; remove stray `'` in `print_column_info`; `plt.close()` after saving | bug/feature | P2 | S–M | |
| D7 | Web/Docker hardening remainder: allow-list `analysis_type`, default loopback bind, compose `mem_limit`/`pids_limit`, escape names in `index.html` | security | P1 | S | |
| D8 | Report: add p50/p95/p99, latency threshold flags, CSV/JSON export (VMDK and pdisk) | feature | P2 | M | = README planned items |
| D9 | Benchmark and optimise 400 MB–1 GB captures: column-pruned streaming reader, array storage, progress, RSS regression test | perf | P1/P2 | L | Publish baseline numbers first |
| D10 | Add `set -euo pipefail` and empty-match guards to `scripts/*.sh`; report failure instead of empty tables | bug | P1 | S | |
| D11 | Repo hygiene: add LICENSE (MIT), ruff + mypy in CI, `[web]` extra in `pyproject.toml`, fix `SyntaxWarning`s in `parser.py:55,79`, `.gitignore` `*.png` vs tracked example, README tag `2026.8.16`→`2026.8.17` | chore | P1 | S | |
| D12 | Agent pipeline: Stage 2 aborts when agent writes `.agent/*`; Stage 3 rebase conflicts in `tests/conftest.py`; split `conftest.py` and ignore `.agent/` | CI/process | P1 | S | Evidence: comments on #17–#19, #28, #29 |
| D13 | Docker Hub publish workflow (multi-arch, on tag) + Dependabot + image vulnerability scan | CI | P2 | M | No publish workflow exists in repo |
| D14 | `declare -A` requires bash ≥4: document or port; host-side `make describe` fails on stock macOS bash 3.2 (unverified) | bug | P2 | S | Folded into D3 if ported |
| D15 | Python support matrix: `>=3.8` declared vs 3.10+ implied by pinned numpy/matplotlib; add CI matrix | CI | P3 | S | |
| D16 | Chart polish: y-label with counter and unit, format/size flags, min/max/avg lines (plan.md Phase 2.2/2.3/2.6) | feature | P2 | S–M | After #28 |

---

## 6. Notes and caveats

- **Nothing was filed, commented or pushed.** All recommendations (closing issues, deleting branches, ticking `plan.md`) are proposals for the owner.
- GitHub Projects (v2) are not visible to the unauthenticated REST API; they were not checked.
- Effort/priority are judgement calls from the code review; the only calibration data is the author's own estimates in `docs/improvement-action-plan.md` (Milestones A–D ≈ 20–33 h for A+B).
- [measured] figures come from synthetic PDH-CSV files generated by `/workspace/esxtop-prd/sample/gen.py` (not real esxtop output); real captures may behave differently, in particular on timestamp format and memory.
