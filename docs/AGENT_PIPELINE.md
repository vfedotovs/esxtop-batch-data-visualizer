# Operating the agentic-dev pipeline

Work items in `plan.md` are turned into GitHub issues by the agentic-dev slicer
(Stage 1) and implemented by an agent in two further stages:

- **Stage 2** writes failing tests on branch `agent/tests/<n>-...`. It aborts
  with "agent touched non-test files" if the agent's working tree differs from
  the base anywhere outside the test files.
- **Stage 3** implements the change on `agent/impl/<n>-...`, rebases onto the
  tests branch and opens a draft PR.

The pipeline itself lives outside this repository; only its inputs are
configured here.

## Scratch files: `.agent/` is ignored

The agent writes scratch files (`.agent/issue.md`, `.agent/report.json`) into
the checkout. Before this change they showed up as untracked files, so Stage 2
reported them as non-test changes and aborted (issues #28 and #29, since
2026-09-09). `.agent/` is now listed in `.gitignore`, so `git status` stays
clean and the scope check only sees real changes.

Any further scratch path the pipeline starts using must be added to the
`.gitignore` section "Scratch files written by the agentic-dev pipeline".
If your Stage 2 check lists files with something other than `git status`
(for example `find` or `git add -f`), exclude `.agent/` there too.

## Test helpers: do not edit `tests/conftest.py`

Stage 3 rebases failed repeatedly on `tests/conftest.py` (three comments each on
#17-#19) because every agent appended fixtures to the same 550-line file.
That file is now a frozen shim. Fixtures and helpers live in `tests/support/`;
the repo-root `conftest.py` auto-registers every module in that directory.

For agents and operators:

- Add test-only helpers or fixtures as a **new module** in `tests/support/`.
  Stage 2 therefore only creates new files, which cannot conflict in Stage 3.
- Never modify `tests/conftest.py` or the root `conftest.py`.
- See `tests/support/README.md` for the conventions.

## Re-running a blocked issue

After this change is merged to `main`, re-run the pipeline for #28 (and #29):
remove the `agent-failed` label (or follow your usual re-run procedure) so the
slicer or Stage 2 picks it up again. Nothing else needs to change.
