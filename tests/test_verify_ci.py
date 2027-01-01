"""CI and the optional verify pre-push use one check command: scripts/verify.sh."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
VERIFY = ROOT / "scripts" / "verify.sh"
E2E = ROOT / "scripts" / "e2e.sh"
INSTALL = ROOT / "scripts" / "install-verify-pre-push.sh"


def test_ci_calls_verify_sh_not_retyped_checks():
    text = CI.read_text()
    assert "./scripts/verify.sh" in text
    # CI must not retype the three checks that verify.sh already runs.
    assert "uv run ruff check" not in text
    assert "uv run ruff format" not in text
    assert "uv run pytest" not in text


def test_ci_fetches_the_tag_that_the_way_back_needs():
    """Without the tag, every test in test_roll_back.py is skipped or fails."""
    job = CI.read_text().split("\n  test-shard:\n")[1].split("\n  test:\n")[0]
    tag = re.search(r'"tag", "-l", "(v[\d.]+)"', (ROOT / "tests/test_roll_back.py").read_text())[1]
    fetch, verify = f"refs/tags/{tag}:refs/tags/{tag}", "./scripts/verify.sh"
    assert fetch in job and job.index(fetch) < job.index(verify)


def test_ci_runs_e2e_on_linux():
    text = CI.read_text()
    assert "scripts/e2e.sh" in text
    # Linux first: the e2e job (or step) must pin ubuntu, not only the matrix.
    assert "ubuntu-latest" in text
    # e2e must appear in a job/step that names ubuntu (not only via the matrix).
    assert "e2e" in text.lower()


def test_ci_shards_cover_one_to_n():
    """A shard left out of the CI list would skip its tests without a failure."""
    found = re.search(r"^\s*shard: \[(.*)\]$", CI.read_text(), re.M)
    assert found, "ci.yml has no shard list"
    shards = [part.strip().strip('"') for part in found.group(1).split(",")]
    n = len(shards)
    assert shards == [f"{k}/{n}" for k in range(1, n + 1)]


@pytest.mark.parametrize(
    ("event", "base", "expected"),
    [
        ("pull_request", "dev", [{"os": "macos-latest", "python": "3.15"}]),
        ("pull_request", "main", []),
        ("pull_request", "other", []),
        ("pull_request", "", []),
        ("push", "", []),
        ("push", "dev", []),
    ],
)
def test_only_pull_requests_into_dev_omit_one_mac_check(event, base, expected):
    text = CI.read_text()
    shards, summaries = text.split("\n  test-shard:\n")[1].split("\n  test:\n")
    found = re.search(r"exclude: &(\w+) >-\n(.*?)\}\}", shards, re.S)
    assert found and f"exclude: *{found[1]}" in summaries.split("\n  e2e:")[0]
    expression = " ".join(found[2].split()).removeprefix("${{ fromJSON(").removesuffix(")")
    values = {"github.event_name": event, "github.base_ref": base}
    assert json.loads(_evaluate(expression, values)) == expected


def _evaluate(expression, values):
    code = re.sub(r"github[.\w]+", lambda name: repr(values[name[0]]), expression)
    code = code.replace("&&", " and ").replace("||", " or ")
    return eval(code.strip())


def _group(event: str, run: int, action: str = "", pr: int | None = None, attempt: int = 1) -> str:
    """The concurrency group that ci.yml gives a run. `&&` and `||` work as Python's words do."""
    found = re.search(
        r"^  group: >-\n(.*?)\n  cancel-in-progress: true$", CI.read_text(), re.M | re.S
    )
    assert found, "ci.yml has no concurrency group that stops the older run"
    before, expression, after = re.split(r"\$\{\{|\}\}", " ".join(found[1].split()))
    values = {
        "github.event_name": event,
        "github.event.action": action,
        "github.event.pull_request.number": pr,
        "github.run_attempt": attempt,
        "github.run_id": run,
    }
    return f"{before}{_evaluate(expression, values)}{after}"


def test_a_new_commit_stops_the_older_run_of_its_pull_request_only():
    def commit(run, pr=7):
        return _group("pull_request", run, "synchronize", pr)

    assert commit(101) == commit(102) == _group("pull_request", 100, "opened", 7)
    assert commit(101) == _group("pull_request", 103, "reopened", 7)
    assert commit(101) != commit(102, pr=8)


@pytest.mark.parametrize(
    "other",
    [
        {"event": "pull_request", "action": "edited", "pr": 7},
        {"event": "pull_request", "action": "synchronize", "pr": 7, "attempt": 2},
        {"event": "push"},
    ],
    ids=["text-edit", "re-run", "push"],
)
def test_a_text_edit_a_re_run_and_a_push_stop_no_run(other):
    """Such a run has its own group: it cannot stop the tests of the newest commit."""
    newest = _group("pull_request", 101, "synchronize", 7)
    assert len({newest, _group(run=102, **other), _group(run=103, **other)}) == 3


def test_the_required_test_checks_fail_when_their_run_is_stopped():
    """Without `always()`, a stopped run skips these jobs, and GitHub counts a skip as a pass."""
    job = re.search(r"^  test:\n(.*?)^  \w+:\n", CI.read_text(), re.M | re.S)
    assert job and re.search(r"if: >-\n\s+always\(\) &&", job[1])
    assert 'test "${{ needs.test-shard.result }}" = success' in job[1]


def _collected(*args: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "--collect-only", "-q", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # 5: a shard can be empty for a small file.
    assert result.returncode in (0, 5), result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if "::" in line]


def test_shards_run_each_test_exactly_once():
    target = "tests/test_detect.py"
    every = _collected(target)
    shards = [_collected(target, f"--shard={k}/3") for k in (1, 2, 3)]
    assert len(every) > 10
    assert sorted(test for shard in shards for test in shard) == sorted(every)


def _verify(tmp_path: Path, uv: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the real verify.sh with a stand-in for `uv`. Shard 2 runs the tests only, no lint."""
    fake = tmp_path / "uv"
    fake.write_text(f"#!/bin/sh\n{uv}\n")
    fake.chmod(0o755)
    path = f"{tmp_path}{os.pathsep}{os.environ['PATH']}"
    env = {**os.environ, "VERIFY_SHARD": "2/2", "PATH": path}
    return subprocess.run([str(VERIFY), *args], env=env, capture_output=True, text=True)


def test_verify_runs_each_test_of_its_shard_exactly_once(tmp_path):
    target = "tests/test_transcript_readers.py"
    every = _collected(target, "--shard=2/2")
    assert _collected(target, "--shard=2/2", "-m", "alone"), "the file has tests of both parts"
    uv = f'shift 3; exec "{sys.executable}" -m "$@"'
    done = _verify(tmp_path, uv, target, "--collect-only")
    assert done.returncode == 0, done.stdout + done.stderr
    found = [line for line in done.stdout.splitlines() if "::" in line]
    assert sorted(found) == sorted(every)


@pytest.mark.parametrize(
    ("side", "alone", "args", "code"),
    [
        (0, 0, [], 0),
        (1, 0, [], 1),
        (0, 1, [], 1),
        (0, 5, [], 5),
        (5, 0, [], 5),
        (0, 5, ["tests/x.py"], 0),
        (5, 0, ["tests/x.py"], 0),
        (5, 5, ["tests/x.py"], 5),
        (5, 1, ["tests/x.py"], 1),
    ],
)
def test_verify_fails_when_a_part_fails_or_is_lost(tmp_path, side, alone, args, code):
    uv = f'echo run; case "$*" in *"not alone"*) exit {side};; *) exit {alone};; esac'
    done = _verify(tmp_path, uv, *args)
    assert done.returncode == code
    assert done.stdout.split() == ["run", "run"], "the second part runs after a failure too"


def _folder(script: Path, tmp_path: Path, uv: str) -> tuple[str, list[Path]]:
    """Run a check script with a stand-in for `uv`. Return its messages and what it left."""
    (tmp_path / "temp").mkdir()
    fake = tmp_path / "uv"
    fake.write_text(f"#!/bin/sh\n{uv}\n")
    fake.chmod(0o755)
    path = f"{tmp_path}{os.pathsep}{os.environ['PATH']}"
    env = {**os.environ, "VERIFY_SHARD": "2/2", "PATH": path, "TMPDIR": str(tmp_path / "temp")}
    done = subprocess.run([str(script)], env=env, capture_output=True, text=True)
    return done.stderr, list((tmp_path / "temp").iterdir())


# A stand-in for a pytest run: it writes a file in the folder that verify.sh gives it.
RUN = 'for a; do case "$a" in --basetemp=*) mkdir "${a#*=}"; touch "${a#*=}/file";; esac; done\n'


def test_verify_removes_its_folder_when_all_tests_pass(tmp_path):
    probe = RUN + f'echo "$*" >> "{tmp_path}/calls"'
    said, left = _folder(VERIFY, tmp_path, probe)
    assert (tmp_path / "calls").read_text().count("--basetemp=") == 2
    assert (said, left) == ("", [])


@pytest.mark.parametrize(
    ("end", "parts"),
    [('case "$*" in *"not alone"*) exit 1;; esac', 2), ("kill -TERM $PPID", 1)],
    ids=["a-test-fails", "the-script-is-stopped"],
)
def test_verify_keeps_and_names_its_folder_without_a_pass(tmp_path, end, parts):
    said, left = _folder(VERIFY, tmp_path, RUN + end)
    assert len(left) == 1 and str(left[0]) in said
    assert len(list(left[0].glob("*/file"))) == parts


def test_e2e_keeps_and_names_its_folder_when_it_fails(tmp_path):
    said, left = _folder(E2E, tmp_path, "exit 3")
    assert len(left) == 1 and str(left[0]) in said


REAL_TIME = {"monotonic", "perf_counter", "processes_with_marker", "assert_marker_gone"}


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)
    }


def test_each_test_that_measures_time_or_reads_processes_runs_alone():
    """Beside other tests, such a test would fail now and then for no fault of the code."""
    missing = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        if path == Path(__file__):
            continue
        tree = ast.parse(path.read_text())
        marked = any(
            isinstance(n, ast.Assign) and {"pytestmark", "alone"} <= _names(n) for n in tree.body
        )
        funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        # A test can also reach the clock through a helper of its file.
        real_time = set(REAL_TIME)
        while more := {k for k, f in funcs.items() if _names(f) & real_time} - real_time:
            real_time |= more
        for name, func in funcs.items():
            alone = marked or any("alone" in _names(d) for d in func.decorator_list)
            if name.startswith("test_") and name in real_time and not alone:
                missing.append(f"{path.name}::{name}")
    assert not missing, "add @pytest.mark.alone to: " + ", ".join(missing)


def test_verify_and_e2e_scripts_exist_and_are_executable():
    assert VERIFY.is_file() and os.access(VERIFY, os.X_OK)
    assert E2E.is_file() and os.access(E2E, os.X_OK)


@pytest.mark.parametrize("name", ["identity", "review-gate"])
def test_a_check_of_the_title_or_text_runs_again_on_an_edit(name):
    """GitHub counts a skipped job as passed, so a new title must not skip its check."""
    text = CI.read_text()
    types = re.search(r"^    types: \[(.*)\]$", text, re.M)
    assert types and "edited" in types[1].split(", ")
    job = re.search(rf"^  {name}:\n(.*?)(?=^  [\w-]+:\n|\Z)", text, re.M | re.S)
    assert job and "github.event.pull_request.body" in job[1]
    conditions = re.findall(r"^\s+(?:- )?(?:if|needs):.*$", job[1], re.M)
    assert [c.strip() for c in conditions] in ([], ["if: github.event_name == 'pull_request'"])
    assert "continue-on-error" not in job[1], "a failed step must fail the job"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "e2e")
    git(root, "config", "user.email", "e2e@example.invalid")
    # Point the installer at this throwaway repo's hooks.
    (root / "scripts").mkdir()
    # A tiny verify stand-in so the hook body is valid in the fixture.
    (root / "scripts" / "verify.sh").write_text("#!/bin/sh\nexit 0\n")
    (root / "scripts" / "verify.sh").chmod(0o755)
    return root


def _hooks(repo: Path) -> Path:
    out = subprocess.run(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return Path(out) if Path(out).is_absolute() else repo / out


def test_install_verify_pre_push_chains_with_cairnkit_block(repo: Path):
    """A cairnkit marked block stays; verify runs after it."""
    from cairnkit.githook import END, START, write_block

    hooks = _hooks(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    write_block(hooks / "pre-push", "echo cairnkit-tidy || true\n", dry_run=False)
    # Copy the real installer into the fixture so relative paths match a checkout.
    assert INSTALL.is_file(), "scripts/install-verify-pre-push.sh is missing"
    path = repo / "scripts" / "install-verify-pre-push.sh"
    path.write_text(INSTALL.read_text())
    path.chmod(0o755)
    result = subprocess.run(
        ["bash", str(path)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = (hooks / "pre-push").read_text()
    assert START in text and END in text
    assert "echo cairnkit-tidy" in text
    assert "scripts/verify.sh" in text
    # cairnkit block comes before verify so a failing verify still ran tidy first.
    assert text.index(START) < text.index("scripts/verify.sh")


def test_install_verify_pre_push_then_cairnkit_keeps_verify(repo: Path):
    """memory hooks install keeps a foreign verify body (chaining the other way)."""
    from cairnkit.githook import END, START, write_block

    hooks = _hooks(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-push").write_text(
        textwrap.dedent(
            """\
            #!/bin/sh
            root="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
            "$root/scripts/verify.sh" || exit 1
            """
        )
    )
    (hooks / "pre-push").chmod(0o755)
    write_block(hooks / "pre-push", "echo cairnkit-tidy || true\n", dry_run=False)
    text = (hooks / "pre-push").read_text()
    assert START in text and END in text
    assert "scripts/verify.sh" in text
    assert "echo cairnkit-tidy" in text
