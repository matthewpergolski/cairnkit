"""The files that decide what a lookup says. While none of them changes, a client asks no more.

The OpenCode 2 plugin adds the notes to each model request. It keeps the last text, and before each
request it compares these stamps, which starts no program.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

from cairnkit import envsecrets, paths
from cairnkit.clock import now, parse_time
from cairnkit.paths import LINK_NAME, PATH_FILE, Project, record_file
from cairnkit.store import REPAIRS, fact_files

# The order of the notes moves a little with their age, and no stamp shows that.
MOST_SECONDS = 300


def _folders(top: Path) -> Iterator[Path]:
    """Git replaces a ref file for each update, so the folder of the ref gets a new time."""
    for folder, _, _ in os.walk(top):
        yield Path(folder)


def _paths(project: Project, memdir: Path) -> Iterator[Path]:
    yield from (memdir / "facts", memdir / "config.toml", memdir / REPAIRS, *fact_files(memdir))
    yield project.home / PATH_FILE
    for checkout in (project.main_root, *project.checkouts):
        yield checkout / LINK_NAME / "facts"
    for root in (project.root, project.main_root):
        for tree in (root, *root.parents):  # an index says whether git tracks the memory
            if folder := paths._git_dir(tree):
                yield folder / "index"
    if folder := paths._git_dir(project.root):
        yield folder / "HEAD"
    if project.common_dir:
        yield record_file(project)
        yield from (project.common_dir / "packed-refs", project.common_dir / "worktrees")
        yield from _folders(project.common_dir / "refs" / "heads")
        yield from _folders(project.common_dir / "refs" / "remotes")
        yield project.common_dir / "reftable" / "tables.list"


def _stamp(path: Path) -> str:
    """The plugin makes the same text with `statSync`. An empty stamp means no such file.

    The change time shows a write that keeps the old time, and a file that can be read now. On
    Windows, Python and Node mean different things by it."""
    try:
        info = path.stat()
    except OSError:
        return ""
    changed = 0 if os.name == "nt" else info.st_ctime_ns
    return f"{info.st_mtime_ns} {changed} {info.st_size} {info.st_ino}"


class Stamps(NamedTuple):
    files: list[tuple[str, str]]
    # Any file that comes or goes gives its folder a new stamp. Then the names decide.
    folders: list[tuple[str, str, list[str]]]


def stamps(project: Project, memdir: Path) -> Stamps:
    """Take these before the read, so that a change during the read counts as a change."""
    roots = dict.fromkeys((project.root, project.main_root))
    found = [envsecrets.search(root, _stamp) for root in roots]
    env = [path for each in found for path in (*each.files, *each.others)]
    folders = {str(folder.path): folder for each in found for folder in each.folders}
    return Stamps(
        [(str(path), _stamp(path)) for path in dict.fromkeys((*env, *_paths(project, memdir)))],
        [(path, folder.stamp, folder.names) for path, folder in folders.items()],
    )


def seconds(facts: Iterable[dict]) -> float:
    """How long the text can stay: until the first of these notes ends."""
    left = [MOST_SECONDS]
    moment = now()
    for fact in facts:
        if fact.get("scope") == "short" and fact.get("expires_at"):
            with contextlib.suppress(ValueError):  # such a note does not end by its date
                left.append((parse_time(fact["expires_at"]) - moment).total_seconds())
    return max(0, min(left))
