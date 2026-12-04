"""Guards for the agent-pipeline unblock (issue #44, backlog D12).

Stage 2 aborted when the agent's scratch files showed up as non-test changes,
and Stage 3 rebases conflicted in tests/conftest.py. These tests pin the two
fixes: ``.agent/`` is git-ignored, and test helpers live in auto-registered
modules so parallel branches add files instead of editing a shared one.
"""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is required")


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd), capture_output=True, text=True, check=True,
    ).stdout


@needs_git
def test_agent_scratch_dir_is_gitignored():
    for name in (".agent/issue.md", ".agent/report.json", ".agent/nested/x.txt"):
        result = subprocess.run(
            ["git", "check-ignore", "-q", name], cwd=str(REPO_ROOT)
        )
        assert result.returncode == 0, "%s must be git-ignored" % name


@needs_git
def test_agent_scratch_files_leave_the_working_tree_clean(tmp_path):
    """What Stage 2 sees: only the .gitignore, then the agent writes .agent/."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    shutil.copy(REPO_ROOT / ".gitignore", repo / ".gitignore")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-q", "-m", "base")

    (repo / ".agent").mkdir()
    (repo / ".agent" / "issue.md").write_text("issue body\n")
    (repo / ".agent" / "report.json").write_text("{}\n")

    assert _git(repo, "status", "--porcelain", "--untracked-files=all") == ""


def test_tests_conftest_is_a_frozen_shim():
    """No fixtures or helpers may accumulate in tests/conftest.py again."""
    tree = ast.parse((REPO_ROOT / "tests" / "conftest.py").read_text())
    functions = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
    assert functions == ["__getattr__"]
    assert not [n for n in tree.body if isinstance(n, ast.ClassDef)]
    assert not [n for n in tree.body if isinstance(n, ast.Assign)]


def test_every_support_module_is_registered_as_a_plugin(pytestconfig):
    support = REPO_ROOT / "tests" / "support"
    expected = {"tests.support." + p.stem for p in support.glob("*.py")
                if not p.stem.startswith("_")}
    assert expected, "tests/support has no modules"
    for name in expected:
        assert pytestconfig.pluginmanager.has_plugin(name), name


def test_legacy_conftest_imports_still_resolve():
    from tests.conftest import (  # noqa: F401
        DESCRIBE_SCRIPT, VM_LAYOUT, _STAT_ALIASES, expected_stats, write_csv,
    )

    with pytest.raises(AttributeError):
        from tests import conftest
        conftest.no_such_helper


def test_support_fixtures_are_available_without_importing_them(multi_vm_csv, stats_csv):
    path, expected = multi_vm_csv
    assert path.exists() and expected
    assert stats_csv[0].exists()


@needs_git
def test_two_agent_branches_adding_support_modules_rebase_cleanly(tmp_path):
    """The Stage 3 failure mode: two branches each add test helpers."""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    shutil.copytree(REPO_ROOT / "tests" / "support", repo / "tests" / "support",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("conftest.py",):
        shutil.copy(REPO_ROOT / name, repo / name)
    shutil.copy(REPO_ROOT / "tests" / "conftest.py", repo / "tests" / "conftest.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")

    for branch, fixture in (("agent/tests/1", "alpha"), ("agent/tests/2", "beta")):
        _git(repo, "checkout", "-q", "-b", branch, "main")
        (repo / "tests" / "support" / (fixture + ".py")).write_text(
            "import pytest\n\n\n@pytest.fixture\ndef %s_fixture():\n    return 1\n" % fixture
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", fixture)

    _git(repo, "rebase", "agent/tests/1")  # raises CalledProcessError on conflict
    names = {p.name for p in (repo / "tests" / "support").glob("*.py")}
    assert {"alpha.py", "beta.py"} <= names

    # ...and the root conftest registers both without being edited.
    ns = {"__file__": str(repo / "conftest.py")}
    exec((repo / "conftest.py").read_text(), ns)
    assert "tests.support.alpha" in ns["pytest_plugins"]
    assert "tests.support.beta" in ns["pytest_plugins"]


def test_pipeline_is_documented_for_operators():
    doc = (REPO_ROOT / "docs" / "AGENT_PIPELINE.md").read_text()
    assert ".agent/" in doc
    assert "tests/support" in doc
    assert "tests/conftest.py" in doc
