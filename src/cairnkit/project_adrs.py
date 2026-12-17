"""Where a project keeps its project ADRs: the architecture decision records that git tracks in
the repo. A private decision record in the memory can be promoted to one.

The data shape: `find` gives at most MAX_PLACES `AdrPlace`s, best first, read from the disk at
each call. Nothing is stored and no ADR is copied, so a project ADR that the project changes is
never stale here. `find` makes no git call, and no config of the tool applies. Only `starts`
asks git which files it tracks.

A place comes from `.adr-dir` (adr-tools) or an `adrFolder` key of `.log4brains.yml` at the repo
root, else from a KNOWN folder name in any case. The folder name is the evidence, so each `.md`
file in it is a project ADR, except a README, an index or a template.
"""

from __future__ import annotations

import itertools
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cairnkit import plainfile
from cairnkit.paths import repo_path_problem, run_git

KNOWN = (
    "doc/adr",
    "docs/adr",
    "docs/adrs",
    "docs/decisions",
    "docs/architecture/adr",
    "docs/architecture/decisions",
    "doc/architecture/decisions",
    "architecture/decisions",
    "adr",
    "adrs",
    "decisions",
    "doc/arch",
)
MAX_PLACES = 3
MAX_FOLDERS = 20  # the folders whose files are read
MAX_ENTRIES = 2000  # the entries kept of one folder: only the names that match count
MAX_CONFIG = 64 * 1024  # the bytes read of a config file
GIT_TIMEOUT = 1.0
NOT_ADRS = ("readme.md", "index.md")
_LOG4BRAINS_KEY = re.compile(r"^\s*(?:-\s+)?adrFolder\s*:\s*(.*)$")


@dataclass(frozen=True)
class AdrPlace:
    path: str  # repo-relative folder, as it is on disk
    files: tuple[str, ...]  # the project ADR file names in it, in name order


def _entries(folder: Path, keep: Callable[[os.DirEntry], bool]) -> list[os.DirEntry]:
    """The entries of folder that `keep` takes, at most MAX_ENTRIES, so that other names, in any
    order on disk, cannot hide them."""
    try:
        with os.scandir(folder) as found:
            return list(itertools.islice(filter(keep, found), MAX_ENTRIES))
    except OSError:
        return []


_PARTS = frozenset(part for known in KNOWN for part in known.split("/"))


def _known_part(entry: os.DirEntry) -> bool:
    try:
        return entry.name.lower() in _PARTS and entry.is_dir(follow_symlinks=True)
    except OSError:
        return False


def _is_adr(entry: os.DirEntry) -> bool:
    name = entry.name.lower()
    try:
        regular = entry.is_file(follow_symlinks=False)
    except OSError:
        return False
    return regular and name.endswith(".md") and name not in NOT_ADRS and "template" not in name


def _config(root: Path, memory_dir: Path, name: str) -> list[str]:
    if repo_path_problem(root, memory_dir, name):
        return []
    try:
        text = plainfile.read_bytes(root / name, MAX_CONFIG).decode("utf-8", "replace")
    except (OSError, plainfile.NotPlain):
        return []
    return text.splitlines()


def _folder(value: str) -> str:
    """A folder as a config file names it: no `#` comment, no quotes, no leading `./`."""
    value = value.split("#", 1)[0].strip().strip("'\"").strip()
    while value.startswith("./"):
        value = value[2:]
    return value.rstrip("/")


def _configured(root: Path, memory_dir: Path) -> list[str]:
    """The folders that `.adr-dir` and `.log4brains.yml` name, in file order."""
    found = _config(root, memory_dir, ".adr-dir")[:1]
    for line in _config(root, memory_dir, ".log4brains.yml"):
        key = _LOG4BRAINS_KEY.match(line)
        if key:
            found.append(key.group(1))
    return [folder for folder in map(_folder, found) if folder]


def _known(root: Path) -> list[str]:
    """The KNOWN folders that exist, in KNOWN order, as each name is on disk. Each parent folder
    is listed once, and names compare in lower case."""
    listed: dict[str, list[str]] = {}

    def folders(rel: str) -> list[str]:
        if rel not in listed:
            listed[rel] = [e.name for e in _entries(root / rel if rel else root, _known_part)]
        return listed[rel]

    found = []
    for known in KNOWN:
        prefixes = [""]
        for part in known.split("/"):
            prefixes = [
                f"{prefix}/{name}" if prefix else name
                for prefix in prefixes
                for name in folders(prefix)
                if name.lower() == part
            ]
        found += prefixes
    return found


def find(root: Path, memory_dir: Path) -> tuple[AdrPlace, ...]:
    """The project ADR folders of the repo at root, best first, at most MAX_PLACES; () when none.

    The folders that a config names come first, in file order, then the KNOWN folders with the
    most files, then in KNOWN order. A folder is a place when it holds a project ADR file. A
    path that leads out of the repo, into `.git` or into the memory is skipped."""
    configured, known, seen, looked = [], [], set(), 0
    for rel, by_config in [(r, True) for r in _configured(root, memory_dir)] + [
        (r, False) for r in _known(root)
    ]:
        if looked >= MAX_FOLDERS:
            break
        rel = PurePosixPath(rel).as_posix()
        if repo_path_problem(root, memory_dir, rel):
            continue
        real = (root / rel).resolve()
        if real in seen or not real.is_dir():
            continue
        seen.add(real)
        looked += 1
        files = tuple(sorted(e.name for e in _entries(root / rel, _is_adr)))
        if files:
            (configured if by_config else known).append(AdrPlace(rel, files))
    known.sort(key=lambda place: -len(place.files))  # a stable sort keeps KNOWN order in a tie
    return tuple([*configured, *known][:MAX_PLACES])


def starts(root: Path, memory_dir: Path, rel: str) -> bool:
    """A promotion to the file rel offers project ADRs to a project that has none: git tracks no
    file of the places that `find` gives, and not rel. A draft is no project ADR until git tracks
    it, so a second draft, or a draft in a folder of another name, offers them again. With no
    git, each file of the places except rel counts."""
    files = [f"{place.path}/{name}" for place in find(root, memory_dir) for name in place.files]
    tracked = run_git(
        root, "--literal-pathspecs", "ls-files", "-z", "--", *dict.fromkeys([*files, rel]),
        timeout=GIT_TIMEOUT, counts=False,
    )  # fmt: skip
    if tracked is None:
        return all(file == rel for file in files)
    return not tracked.strip("\0")


def untracked(root: Path, rel: str) -> bool:
    """True only when git says it tracks no file at rel, so that the file is a draft that an agent
    may delete. When git cannot say, False: the tool never tells an agent to delete a file."""
    listed = run_git(
        root, "--literal-pathspecs", "ls-files", "-z", "--", rel, timeout=GIT_TIMEOUT, counts=False
    )
    return listed is not None and not listed.strip("\0")
