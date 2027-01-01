"""Shared test helpers: throwaway git repos and worktrees."""

from __future__ import annotations

import contextlib
import itertools
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid
import zlib
from collections import Counter
from pathlib import Path

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        default="1/1",
        metavar="K/N",
        help="run only shard K of N, so slow CI runners can split the suite",
    )


def pytest_terminal_summary(terminalreporter):
    options = terminalreporter.config.option
    if options.durations is None:
        return
    totals = Counter()
    for reports in terminalreporter.stats.values():
        for report in reports:
            if hasattr(report, "when") and hasattr(report, "duration"):
                totals[report.nodeid.partition("::")[0]] += report.duration
    if totals:
        part = f" (-m {options.markexpr})" if options.markexpr else ""
        terminalreporter.write_sep("=", f"slowest test files{part}")
        terminalreporter.write_line("Parallel test times can add up to more than elapsed time.")
        for path, seconds in totals.most_common(25):
            terminalreporter.write_line(f"{seconds:8.2f}s {path}")


def pytest_collection_modifyitems(config, items):
    try:
        k, n = (int(part) for part in config.getoption("shard").split("/"))
    except ValueError:
        raise pytest.UsageError("--shard takes K/N, for example 2/4") from None
    if not 1 <= k <= n:
        raise pytest.UsageError(f"--shard {k}/{n}: K must be from 1 to N")
    # Hash the test id, not its position: every shard then agrees on the split
    # even when two runs collect the tests in a different order.
    keep, drop = [], []
    for item in items:
        (keep if zlib.crc32(item.nodeid.encode()) % n == k - 1 else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


# A test writes a few small files into its made-up home. A download is far bigger.
HOME_LIMIT = 10_000_000
MACHINE = pytest.StashKey[Path]()
FAILED = pytest.StashKey[bool]()


def written(folder: Path) -> dict[Path, int]:
    """Bytes on disk of each file below *folder*. Links are not followed."""
    sizes = {}
    for place, _, names in os.walk(folder):
        for name in names:
            path = Path(place, name)
            with contextlib.suppress(OSError):  # a program that still runs can remove it
                sizes[path] = path.lstat().st_blocks * 512
    return sizes


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Fail a test that wrote much into its made-up home, so that no test downloads again."""
    result = yield
    sizes = {}
    if machine := item.stash.get(MACHINE, None):
        sizes = written(machine)
        # A test can set a home of its own. After `monkeypatch.undo()` it is the real one: not read.
        home = Path(os.environ.get("HOME", machine))
        if home.is_relative_to(machine.parent):
            sizes |= written(home)
    if sum(sizes.values()) > HOME_LIMIT:
        big = max(sizes, key=sizes.get)
        pytest.fail(
            f"this test wrote {sum(sizes.values()) / 1e6:.0f} MB in {len(sizes)} files into its "
            f"made-up home, and the limit is {HOME_LIMIT / 1e6:.0f} MB. A program that it "
            f"started can have downloaded something. The biggest file is {big}",
            pytrace=False,
        )
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item):
    report = yield
    if report.failed:
        item.stash[FAILED] = True
    return report


def without_agents(path: str, folder: Path) -> str:
    """*path* (a PATH) with no agent app on it.

    A folder that holds one can also hold node or uv. So a folder of links to its other programs
    takes its place.
    """
    from cairnkit.adapters import BINARIES

    apps = set(BINARIES.values())
    places = []
    for n, entry in enumerate(path.split(os.pathsep)):
        place = Path(entry).absolute()
        if entry and any(os.path.lexists(place / app) for app in apps):
            links = folder / str(n)
            links.mkdir(parents=True)
            for program in place.iterdir():
                if program.name not in apps:
                    (links / program.name).symlink_to(program)
            entry = str(links)
        places.append(entry)
    return os.pathsep.join(places)


@pytest.fixture(scope="session", autouse=True)
def new_paths(tmp_path_factory):
    """No folder of a test gets the path of an earlier one.

    pytest removes the folder of a passed test and gives its number again. The product keeps
    answers for a path as long as the process lives, so a later test would get an old answer.
    """
    make, number = tmp_path_factory.mktemp, itertools.count()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            tmp_path_factory,
            "mktemp",
            lambda name, numbered=True: make(f"{name[:25]}-{next(number)}-", numbered),
        )
        yield


@pytest.fixture(scope="session", autouse=True)
def closed_programs(tmp_path_factory):
    """Each program that a test starts gets this environment: no agent app and no network.

    The stubs in `no_real_machine` stop only the code that runs inside the test process.
    """
    nowhere = "http://127.0.0.1:9"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", without_agents(os.environ["PATH"], tmp_path_factory.mktemp("path")))
        for name in ("http_proxy", "https_proxy", "all_proxy"):
            patch.setenv(name, nowhere)
            patch.setenv(name.upper(), nowhere)
        for name in ("no_proxy", "NO_PROXY"):
            patch.setenv(name, "127.0.0.1,localhost")  # a stand-in server of a test
        patch.setenv("GIT_ALLOW_PROTOCOL", "file")  # git reaches only folders of this computer
        yield


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout


def hung_marker() -> str:
    """Opaque token unique to one test run; safe to embed in process argv."""
    return f"cairnkit-hung-{uuid.uuid4().hex}"


def write_hung_interpreter(path: Path, marker: str, seconds: float = 60) -> None:
    """Write a fake python that hangs; *marker* stays visible in ``ps`` args.

    Uses an absolute interpreter and ``python -c`` so a restricted PATH still
    works, and so ``exec`` keeps the marker in argv (unlike ``exec /bin/sleep``).
    """
    code = f"import time; time.sleep({seconds})  # {marker}"
    path.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(code)}\n")
    path.chmod(0o755)


def processes_with_marker(marker: str) -> list[str]:
    """Running processes whose args contain *marker* (``pid ppid args`` lines)."""
    out = subprocess.check_output(["ps", "-eo", "pid=,ppid=,args="], text=True)
    found: list[str] = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 2)
        if len(parts) == 3 and marker in parts[2]:
            found.append(line)
    return found


def processor_seconds() -> float:
    """Processor time of this process and of the programs that it waited for.

    A machine that is busy with other work does not add to it, as it does to the clock."""
    used = os.times()
    return used.user + used.system + used.children_user + used.children_system


def assert_marker_gone(marker: str, *, label: str = "hung process") -> None:
    """Fail if any process still carries *marker* in its argv."""
    leftover = processes_with_marker(marker)
    assert not leftover, f"leftover {label}: {leftover}"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Tests must not see the caller's memory settings, or a git call that an earlier test cut."""
    from cairnkit import deadline

    deadline.new_command()
    for name in (
        "MEMORY_DIR",
        "MEMORY_WRITER",
        "MEMORY_NOW",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CODEX_CI",
        "CODEX_SANDBOX",
        "CODEX_THREAD_ID",
        "CURSOR_AGENT",
        "CURSOR_TRACE_ID",
        "OPENCODE",
        "OPENCODE_SESSION_ID",
        "OPENCODE_CONFIG_DIR",
        "PI_CODING_AGENT",
        "PI_CODING_AGENT_DIR",
        "PI_CODING_AGENT_SESSION_DIR",
        "GROK_SESSION_ID",
        "GROK_HOOK_EVENT",
        "GROK_WORKSPACE_ROOT",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "GROK_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(autouse=True)
def no_hooks_on_init(monkeypatch):
    """Only a test of setup connects hooks, so tests do not read the machine's agent tools."""
    from cairnkit import hooks_cmd

    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", False)


@pytest.fixture(autouse=True)
def no_real_machine(request, tmp_path_factory, monkeypatch):
    """An empty home, no network and no real install, so the skills check says nothing.

    Also pins XDG_CONFIG_HOME (and cache) under the fake machine. GitHub ubuntu
    runners often set XDG_CONFIG_HOME to the real ~/.config; without this pin,
    OpenCode detection escapes HOME and tests share / pollute the runner.

    Temporary files go under the fake machine too, and it goes away when the test passes.
    """
    from cairnkit import install_source, skills

    monkeypatch.setattr(install_source, "_direct_url", lambda: None)
    machine = tmp_path_factory.mktemp("machine")  # outside the test's own tmp folder
    request.node.stash[MACHINE] = machine
    (machine / "home").mkdir()
    monkeypatch.setenv("HOME", str(machine / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(machine / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(machine / "config"))
    # The OpenCode transcript reader looks in XDG_DATA_HOME, so no test reads a real database.
    monkeypatch.setenv("XDG_DATA_HOME", str(machine / "data"))
    (machine / "tmp").mkdir()
    monkeypatch.setenv("TMPDIR", str(machine / "tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)  # read TMPDIR again

    def offline(*args, **kwargs):
        raise OSError("tests do not use the network")

    # `HTTPServer` asks for the name of its own address. A Mac at GitHub waits 35 s for that.
    monkeypatch.setattr(socket, "gethostbyaddr", offline)
    monkeypatch.setattr(skills, "fetch_text", offline)
    monkeypatch.setattr(skills, "_which", lambda name: None)
    monkeypatch.setattr(skills, "_run", lambda argv, timeout=120: (1, "tests run no commands"))
    monkeypatch.setattr(skills, "checkout", offline)
    yield
    if FAILED not in request.node.stash:
        shutil.rmtree(machine, ignore_errors=True)


@pytest.fixture(scope="session")
def first_commit(tmp_path_factory) -> Path:
    """The repo that `repo` copies. No test gets it, so no test can change it."""
    root = tmp_path_factory.mktemp("first-commit") / "proj"
    root.mkdir()
    trace = root.parent / "trace"  # git writes here each program that it starts
    with pytest.MonkeyPatch.context() as patch:  # git reads no settings of this computer
        for name in ("HOME", "XDG_CONFIG_HOME"):
            patch.setenv(name, str(root.parent))
        patch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        patch.setenv("GIT_TRACE2_EVENT", str(trace))
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.name", "Test")
        git(root, "config", "user.email", "test@example.invalid")
        (root / "README.md").write_text("test\n")
        (root / ".gitignore").write_text(".worktrees/\n")
        git(root, "add", "-A")
        # A commit starts maintenance in the background, and its lock file goes away during a copy.
        rest = ("-c", "maintenance.auto=false", "-c", "gc.auto=0")
        git(root, *rest, "commit", "-q", "-m", "init")
    assert "child_start" not in trace.read_text(), "git started a program that can still run"
    return root


@pytest.fixture
def repo(first_commit: Path, tmp_path: Path, monkeypatch) -> Path:
    """A git repo at <tmp>/proj with one commit, on branch main. CWD is the repo."""
    root = tmp_path / "proj"
    shutil.copytree(first_commit, root)
    git(root, "update-index", "-q", "--refresh")  # the index holds the inode of each file
    monkeypatch.chdir(root)
    return root


@contextlib.contextmanager
def git_that_lists_nothing(monkeypatch, folder):
    """In this block, git cannot say which files it tracks, as when it is too slow."""
    real, own = shutil.which("git"), folder / "git"
    folder.mkdir(exist_ok=True)
    own.write_text(f'#!/bin/sh\ncase " $* " in *" ls-files "*) exit 1;; esac\nexec "{real}" "$@"\n')
    own.chmod(0o755)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
        yield


def cut_git(monkeypatch, *words: str, after: int = 0, times: int = 1) -> list[list[str]]:
    """A git call whose arguments hold `words` in this order runs past its time: the first one, or
    the one after `after` of them, or `times` of them. The returned list then holds each one."""
    real, seen, cut = subprocess.run, [], []

    def run(argv, *args, **kwargs):
        text = " ".join(argv) if isinstance(argv, list) else ""
        if text.startswith("git ") and " ".join(words) in text:
            seen.append(argv)
            if after < len(seen) <= after + times:
                cut.append(argv)
                raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    return cut


def add_worktree(repo: Path, branch: str) -> Path:
    path = repo / ".worktrees" / branch
    git(repo, "worktree", "add", "-q", "-b", branch, str(path))
    return path


def read_jsonl(path: Path) -> list[dict]:
    import json

    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.fixture
def mem(repo: Path) -> Path:
    """A repo with memory set up, with no default rules. Returns the memory folder."""
    from cairnkit.cli import main

    assert main(["init", "--no-default-rules"]) == 0
    return repo.parent / "proj.memory"


# Minimal real sources of a repo of the cairnkit kind, for its atlas pages.
PYPROJECT = (
    '[project]\nname = "cairnkit"\nversion = "0.3.0"\n'
    'description = "A private, dated memory for any project."\n'
)
SCHEMA = 'STATUSES = ("active", "superseded", "expired", "wrong", "promoted")\n'
CARDS = """\
STATES = ("backlog", "next", "doing", "blocked", "done", "dropped")
OPEN = ("doing", "blocked", "next", "backlog")


def moved(card, state, by, why=""):
    card["state"] = state
    return card
"""
HOOKRUN = """\
def run_hook(project, flag, event, agent):
    if event in ("pre-push", "post-merge"):
        return git_event(project, flag)
    payload = read_payload()
    if event == "session-start":
        return session_start(project, flag, agent, payload)
    if event in ("after-shell", "post-tool"):
        return after_shell(project, flag, agent, payload)
    if event == "legacy":
        return legacy(project)
    return stop(project, flag, agent, payload)
"""
CLI = """\
import argparse


def build_parser():
    parser = argparse.ArgumentParser(prog="memory")
    common = argparse.ArgumentParser(add_help=False)
    sub = parser.add_subparsers(dest="command")
    p = sub.add_parser("add", parents=[common], help="write a new fact")
    for name, text in (("keep", "make a short-term fact long-term"), ("promote", None)):
        p = sub.add_parser(name, parents=[common], **({"help": text} if text else {}))
    p = sub.add_parser("hook", parents=[common])
    p.add_argument(
        "event",
        choices=("session-start", "stop", "pre-push", "post-merge", "after-shell", "post-tool",
                 "prompt"),
    )
    p = sub.add_parser("card", help="add a card to the board, or move one")
    card_sub = p.add_subparsers(dest="card_command", required=True)
    h = card_sub.add_parser("add", help="write a new card")
    for action, text in (("start", "doing now"), ("show", "print one card")):
        h = card_sub.add_parser(action, help=text)
    return parser
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def plant_cairnkit(repo: Path, **sources: str) -> Path:
    """A repo of the cairnkit kind with minimal real sources. A keyword replaces one module."""
    write(repo / "pyproject.toml", PYPROJECT)
    folder = repo / "src" / "cairnkit"
    modules = {
        "__init__": "",
        "schema": SCHEMA,
        "cards": CARDS,
        "hookrun": HOOKRUN,
        "cli": CLI,
        "state": "from cairnkit import schema\n",
        "store": "",
        "memory": "def load():\n    from cairnkit import store\n",
        **sources,
    }
    for name, text in modules.items():
        write(folder / f"{name}.py", text)
    return folder


FIXTURES = Path(__file__).parent / "fixtures"

# Every rule key of the dev preset. A new or renamed rule must change this set.
DEV_KEYS = {
    "commits.co-author",
    "commits.generated",
    "commits.author",
    "basic.files",
    "basic.commands",
    "basic.privacy",
    "basic.secrets",
    "basic.assumptions",
    "basic.search-first",
    "dev.verify",
    "dev.tests",
    "dev.scope",
    "dev.ask",
    "dev.git",
    "dev.commit-secrets",
    "dev.generated",
    "dev.lockfile",
}


def make_fact(fid: str, text: str, **extra) -> dict:
    base = {
        "type": "fact",
        "id": fid,
        "kind": "fact",
        "text": text,
        "area": "general",
        "happened_at": "2026-10-01",
        "learned_at": "2026-10-01T12:00:00+00:00",
        "source": "session:2026-10-01",
        "basis": "seen",
        "status": "active",
        "scope": "long",
        "writer": "main",
    }
    base.update(extra)
    return base


def write_facts(mem: Path, records: list[dict], name: str = "main.jsonl") -> None:
    import json

    path = mem / "facts" / name
    with path.open("a") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def owner_said(monkeypatch, text: str, session: str = "s") -> None:
    """The owner types `text` in a session, and the agent's shell joins that session. Then an
    agent's `told` claim with these words binds. The synthetic transcript holds the prompt, as
    Claude Code's does, so the claim check can prove it."""
    import io
    import json

    from cairnkit.cli import main

    transcript = Path(tempfile.gettempdir()) / f"cairnkit-test-{uuid.uuid4().hex}.jsonl"
    payload = {
        "session_id": session,
        "hook_event_name": "UserPromptSubmit",
        "prompt": text,
        "transcript_path": str(transcript),
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "prompt", "--agent", "claude"]) == 0
    record = {"type": "user", "message": {"role": "user", "content": text}}
    transcript.write_text(json.dumps(record) + "\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
