"""A test run fetches nothing and leaves no folders behind, also in the programs that it starts."""

from __future__ import annotations

import http.server
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from cairnkit.adapters import BINARIES

ROOT = Path(__file__).resolve().parents[1]


def program(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    argv = [sys.executable, "-c", code, *args]
    return subprocess.run(argv, capture_output=True, text=True, timeout=60)


def test_a_started_program_finds_no_agent_app():
    code = "import shutil, sys; print(*filter(None, map(shutil.which, sys.argv[1:])))"
    assert program(code, *BINARIES.values()).stdout.split() == []


def test_a_started_program_cannot_fetch_a_page():
    code = "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=20)"
    done = program(code, "https://github.com/robots.txt")
    assert done.returncode != 0
    assert "Connection refused" in done.stderr


def test_a_started_program_reaches_a_server_of_the_test():
    """A stand-in for a model provider runs on this computer, so the dead proxy must not take it."""
    code = "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=20)"
    with http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        done = program(code, f"http://127.0.0.1:{server.server_port}/")
    assert "HTTP Error 501" in done.stderr


def test_a_server_of_the_test_asks_no_name_server():
    """`HTTPServer` asks for the name of its address. A Mac at GitHub waited 35 s for that."""
    with pytest.raises(OSError, match="tests do not use the network"):
        socket.gethostbyaddr("127.0.0.1")


@pytest.mark.parametrize(
    "url", ["https://github.com/cursor/plugins", "git@github.com:cursor/plugins"]
)
def test_a_started_git_cannot_reach_a_server(url):
    english = {**os.environ, "LC_ALL": "C"}  # git translates its messages
    argv = ["git", "ls-remote", url, "HEAD"]
    done = subprocess.run(argv, env=english, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0
    assert "not allowed" in done.stderr


INNER = """
import os, tempfile
from pathlib import Path

import pytest


def leave(folder):
    (folder / "own.txt").write_text("x")
    Path(tempfile.mkdtemp(), "temp.txt").write_text("x")
    Path(os.environ["HOME"], "home.txt").write_text("x")


def test_passes(tmp_path):
    leave(tmp_path)


SEEN = set()


@pytest.mark.parametrize("n", [1, 2])
def test_with_a_long_name_that_pytest_cuts(tmp_path, n):
    # The product keeps answers for a path in one process, so no path comes back.
    assert not SEEN & {tmp_path, os.environ["HOME"]}
    SEEN.update({tmp_path, os.environ["HOME"]})


def test_undoes_its_patches_and_sees_the_real_home(monkeypatch):
    monkeypatch.undo()
    assert Path(os.environ["HOME"], "big").is_file()
"""
SKIPS = """

def test_skips(tmp_path):
    leave(tmp_path)
    pytest.skip("not here")
"""
FAILS = """

def test_fails(tmp_path):
    leave(tmp_path)
    assert False


def test_downloads(tmp_path):
    Path(os.environ["HOME"], "pack").write_bytes(b"x" * 20_000_000)
"""


def inner_run(tmp_path: Path, text: str) -> tuple[str, list[str]]:
    """Run *text* as a test file with this conftest. Return the output and the files left."""
    (tmp_path / "temp").mkdir()
    inner = tmp_path / "test_inner.py"
    inner.write_text(text)
    argv = ["-m", "pytest", "-c", str(ROOT / "pyproject.toml"), "-p", "conftest", str(inner)]
    paths = os.pathsep.join([str(ROOT / "tests"), str(ROOT / "src")])
    temp = str(tmp_path / "temp")
    real_home = tmp_path / "real-home"
    real_home.mkdir()
    (real_home / "big").write_bytes(b"x" * 20_000_000)
    own = {
        "HOME": str(real_home),
        "TMPDIR": temp,
        "PYTEST_DEBUG_TEMPROOT": temp,
        "PYTHONPATH": paths,
    }
    env = {**os.environ, **own}
    done = subprocess.run(
        [sys.executable, *argv], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    left = sorted(p.name for p in (tmp_path / "temp").rglob("*") if p.is_file())
    return done.stdout + done.stderr, left


def test_a_run_that_passes_leaves_no_file(tmp_path):
    out, left = inner_run(tmp_path, INNER + SKIPS)
    assert "4 passed, 1 skipped" in out
    assert left == []


def test_a_failed_test_keeps_its_files_and_a_download_is_a_failure(tmp_path):
    out, left = inner_run(tmp_path, INNER + FAILS)
    assert "2 failed, 4 passed" in out
    assert "test_downloads" in out and "wrote 20 MB in 1 files into its made-up home" in out
    assert left == ["home.txt", "own.txt", "pack", "temp.txt"]
