"""Find the project, its checkouts, and its memory folder."""

from __future__ import annotations

import atexit
import contextlib
import functools
import itertools
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, NamedTuple

from cairnkit import deadline, not_landed, plainfile
from cairnkit.selection import clean_path, shell_word

LINK_NAME = "memory-bank"
PATH_FILE = ".memory-path"
ENV_DIR = "MEMORY_DIR"
IDENTITY_FILE = ".identity"
RECORD_FILE = "cairnkit-memory"
COPY_NOTED_FILE = "cairnkit-copy-noted"
SHARED_SETTING = "cairnkit.sharedmemory"
NOT_EARLIER_SETTING = "cairnkit.notearlier"
UNREAD_WRITER = "branch-unread"
_GIT_LOCATION_ENV = frozenset(
    {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"}
)


@dataclass
class Project:
    """One project: the checkout we are in, the main checkout, and all worktrees.

    `home` holds .memory-path and names the default memory. It is the main checkout, or
    the bare repo when no main checkout exists. `main_root` is always a checkout.
    """

    root: Path
    main_root: Path
    checkouts: list[Path] = field(default_factory=list)
    common_dir: Path | None = None
    home: Path | None = None
    bare: bool = False
    discovery_cut: Literal["root", "worktrees"] | None = None
    # A git call of the discovery was cut or failed, so a checkout can be missing in `checkouts`.
    unlisted: bool = False
    # What `githook.git_folder` heard from git in each checkout. None: no answer in time.
    hook_folders: dict[Path, Path | None] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self.home = self.home or self.main_root

    @property
    def is_git(self) -> bool:
        return self.common_dir is not None


_INDEX_COPIES: dict[tuple[str, int, int], str] = {}
_INDEX_PATHS: dict[tuple[str, str], str] = {}


def _drop_index_copies() -> None:
    for path in _INDEX_COPIES.values():
        for name in (path, f"{path}.lock"):
            with contextlib.suppress(OSError):
                os.unlink(name)


class NotPrivate(OSError):
    """The folder for index copies is a link, or another user owns it or can write in it."""


def _mine(info: os.stat_result) -> bool:
    """True when this user owns the file. A platform with no user ids, such as Windows, has no
    other user to compare, so there it is always true."""
    getuid = getattr(os, "getuid", None)
    return getuid is None or info.st_uid == getuid()


def _copies_folder() -> Path:
    """One folder for the index copies. A copy of a killed hook is gone after an hour there.

    The temp folder can be shared, so another user can make this name first. Only a real folder
    that this user owns, with no access for others, is used or cleaned.
    """
    getuid = getattr(os, "getuid", None)
    folder = Path(tempfile.gettempdir()) / f"cairnkit-index-{getuid() if getuid else 'user'}"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or not _mine(info) or info.st_mode & 0o077:
        raise NotPrivate(f"not a private folder: {folder}")
    limit = time.time() - 3600
    with os.scandir(folder) as entries:
        for old in entries:
            with contextlib.suppress(OSError):
                if (
                    old.is_file(follow_symlinks=False)
                    and old.stat(follow_symlinks=False).st_mtime < limit
                ):
                    os.unlink(old.path)
    return folder


def _index_copy(cwd: Path, env: dict[str, str]) -> str | None:
    """A copy of the index that git uses in `cwd`, for a `git diff` to refresh in place of it.

    Never raises: with no copy, the diff runs on the real index.
    """
    with contextlib.suppress(Exception):
        where = (str(cwd), env.get("GIT_INDEX_FILE", ""))
        if where not in _INDEX_PATHS:
            found = subprocess.run(
                ["git", "rev-parse", "--path-format=absolute", "--git-path", "index"],
                cwd=cwd,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=max(min(1.0, deadline.left()), 0.01),
                env=env,
            )
            _INDEX_PATHS[where] = found.stdout.strip() if found.returncode == 0 else ""
        real = Path(_INDEX_PATHS[where]) if _INDEX_PATHS[where] else None
        if real and real.is_file():
            info = real.stat()
            key = (str(real), info.st_mtime_ns, info.st_size)
            if key not in _INDEX_COPIES:
                if not _INDEX_COPIES:
                    atexit.register(_drop_index_copies)
                fd, path = tempfile.mkstemp(prefix="index-", dir=_copies_folder())
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(plainfile.read_bytes(real))
                except BaseException:  # a hook's time budget can end it here
                    with contextlib.suppress(OSError):
                        os.unlink(path)
                    raise
                _INDEX_COPIES[key] = path
            return _INDEX_COPIES[key]
    return None


def run_git(
    cwd: Path,
    *args: str,
    timeout: float = 3.0,
    env: dict[str, str] | None = None,
    counts: bool = True,
    exact: bool = False,
) -> str | None:
    """Run git. Return its output, or None when git fails, is missing or has no time left.

    A git that runs past its time is killed, and a lock that it held stays and stops the next
    commit. A read such as `git status` takes no optional lock here. A `git diff` against the
    worktree always refreshes and writes the index, so it gets a copy of the index.

    With `counts=False`, a call whose answer can wait gets no answer quietly: its timeout does not
    mark git as stuck, and the caller's load does not say that it is partial.

    `exact` is for a comparison: the output keeps each space, line end and byte. Else its ends are
    trimmed, and a byte that is no text reads as a question mark.

    `deadline.git_unsure` counts a call with no answer, and one that ended with no answer to its
    question (`_ANSWERS`). In a folder with no repo (`_git_above`), an error is an answer too.
    """
    room = deadline.left()
    if room <= 0 or deadline.git_stuck():
        if counts:
            deadline.note_git_cut()
        return None
    env = {**(env if env is not None else os.environ), "GIT_OPTIONAL_LOCKS": "0"}
    if args and args[0] == "diff":
        copy = _index_copy(cwd, env)
        if copy:
            env["GIT_INDEX_FILE"] = copy
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=not exact,
            errors=None if exact else "replace",
            timeout=min(timeout, room),
            env=env,
        )
    except subprocess.TimeoutExpired:
        if counts:
            deadline.note_git_cut()
            if timeout <= room:
                deadline.note_git_timeout()
        return None
    except (OSError, subprocess.SubprocessError):
        # With no repo and no git program, nothing is lost: git would say that no repo is here.
        if counts and (_git_above(cwd, env) or shutil.which("git")):
            deadline.note_git_cut()
        return None
    out, (no, has_text) = result.stdout, _answers(args)
    if isinstance(out, bytes):
        said = out.decode("utf-8", "surrogateescape")
    else:  # with `-z`, a name can start with a space
        said = out if out.endswith("\0") else out.strip()
    yes = result.returncode == 0 and bool(said or not has_text)
    if counts and not yes and result.returncode not in no and _git_above(cwd, env):
        deadline.note_git_failure()
    return said if yes else None


# For the start of a question: the exit codes that say "no", and whether a "yes" always has text.
# The first match counts. Any other question has no "no", and its text can be empty. 129 is the
# usage text of a git that does not know an option. A question whose "no" has the code of an
# error is asked in another form.
_ANSWERS: tuple[tuple[str, tuple[int, ...], bool], ...] = (
    ("worktree list", (), True),
    ("rev-parse --verify --quiet", (1,), True),
    ("rev-parse -q --verify", (1,), True),
    ("rev-parse", (), True),
    ("symbolic-ref", (1,), True),
    ("merge-base --is-ancestor", (1,), False),
    ("merge-base", (1,), True),
    ("merge-tree", (1, 129), True),
    ("config", (1,), False),
    ("check-ignore", (1,), False),
)


def _answers(args: tuple[str, ...]) -> tuple[tuple[int, ...], bool]:
    asked = " ".join(args)
    known = ((no, has_text) for start, no, has_text in _ANSWERS if asked.startswith(start))
    return next(known, ((), False))


def git_missing(command: str = "") -> str | None:
    """What to say when the git program is not there. Then another run alone changes nothing."""
    if shutil.which("git"):
        return None
    again = f", then run {command} again" if command else ""
    return f"Git is not on PATH, and this repo needs it. Install Git{again}."


def no_answer() -> str:
    """Why git said nothing, as a part of a sentence."""
    return "git did not answer" if shutil.which("git") else "Git is not on PATH"


def not_sure(command: str, effect: str) -> str:
    """What a command says when `deadline.git_unsure` moved, and what that means for its output."""
    why = git_missing(command) or (
        f"Git gave no sure answer. Run {command} again. "
        "If it says so each time, `git fsck` can show why."
    )
    return f"{why} {effect}"


def git_names(listed: str | None) -> list[str]:
    """The paths in the output of a git command with `-z`. Without it, git quotes `café.py`."""
    return [name for name in (listed or "").split("\0") if name]


def find_project(cwd: Path | None = None) -> Project:
    cuts, unsure = deadline.git_cuts(), deadline.git_unsure()
    project = _discover(Path(cwd or Path.cwd()).absolute(), cuts)
    if project.is_git and deadline.git_cuts() != cuts and not project.discovery_cut:
        project.discovery_cut = "root"
    if project.is_git:
        project.unlisted = deadline.git_unsure() != unsure
    return project


def _discover(cwd: Path, cuts: int) -> Project:
    top = run_git(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        found = _repo_above(cwd)
        if found and deadline.git_cuts() > cuts:
            return _project_from_files(*found)
        root = plain_root(cwd)
        # A bare repo and a git folder have no work tree to name, and that is an answer.
        failed = _git_above(cwd) and run_git(cwd, "rev-parse", "--is-inside-work-tree") != "false"
        return Project(root=root, main_root=root, checkouts=[root], unlisted=failed)
    root = Path(top)
    shared = run_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    seen = _checkouts(root)
    if not shared or not seen:  # no answer in time: the files of git say the same
        found = _repo_above(root)
        if found:
            project = _project_from_files(*found)
            if shared and deadline.git_cuts() != cuts:
                project.discovery_cut = "worktrees"
            return project
    if not shared:
        return Project(root=root, main_root=root, checkouts=[root], unlisted=True)
    common = Path(shared)
    first, bare, listed, _ = seen or (root, False, [], None)
    home = first
    if home == common and not bare:
        # A submodule or a separate git dir: git lists its git dir, not its checkout.
        tree = run_git(common, "config", "core.worktree")
        home = Path(os.path.normpath(common / tree)) if tree else root
    checkouts = [home if path == common else path for path in listed] or [root]
    main_root = checkouts[0] if bare else home
    if main_root not in checkouts:
        checkouts.insert(0, main_root)
    return Project(
        root=root, main_root=main_root, checkouts=checkouts, common_dir=common, home=home, bare=bare
    )


def repo_path_problem(root: Path, memory_dir: Path, rel: str) -> str | None:
    """Why the repo path rel is no place in the repo to read, or None. The check uses the real
    path, so a link cannot lead out of the repo, into .git or into the memory."""
    root = root.resolve()
    try:
        real = (root / rel).resolve()
    except (OSError, RuntimeError):
        return "cannot be read"
    memory_dir = memory_dir.resolve()
    if PurePosixPath(rel).parts[:1] == (LINK_NAME,) or memory_dir in (real, *real.parents):
        return "is in the memory folder"
    if root not in real.parents:
        return "leads outside the repo"
    # In any case: a file system that ignores case opens .git as .GIT.
    if any(
        part.lower() == ".git"
        for part in (*PurePosixPath(rel).parts, *real.relative_to(root).parts)
    ):
        return "is in .git"
    return None


def disk_spelling(root: Path, rel: str) -> str:
    """The repo path rel as the disk spells each part. On a file system that ignores case, a path
    typed in another case opens the same file, but git and a string compare see another name."""
    parts, folder = [], root
    for part in PurePosixPath(rel).parts:
        try:
            names = os.listdir(folder)
        except OSError:
            return rel
        if part not in names:
            same = [name for name in names if name.lower() == part.lower()]
            if len(same) != 1:
                return rel
            part = same[0]
        parts.append(part)
        folder = folder / part
    return "/".join(parts)


def inside_git_folder(cwd: Path) -> bool:
    """True in a bare repo or in a .git folder. No setup belongs there, because no checkout is."""
    return run_git(cwd, "rev-parse", "--is-inside-git-dir") == "true"


GIT_FOLDER_REFUSAL = (
    "error: {cwd} is a git folder, not a checkout. Nothing changed. Run this in a checkout. "
    "For a bare repo, add a worktree first: `git worktree add ../NAME`."
)


def _git_dir(folder: Path) -> Path | None:
    """The git dir of this checkout, read with no git. None when `.git` here holds no repo."""
    marker = folder / ".git"
    try:
        if marker.is_file():
            marker = folder / plainfile.read_text(marker).removeprefix("gitdir:").strip()
        return marker if (marker / "HEAD").is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def _git_above(cwd: Path, env: Mapping[str, str] = os.environ) -> bool:
    """True when a folder from cwd up holds a `.git`, or GIT_DIR names a repo. Also when git cannot
    use it: the repo is away, it is not whole, or nobody here can read it. Then an error of git is
    not the answer "no repo". A folder that we cannot look into can hold one too. Never raises."""
    if env.get("GIT_DIR"):
        return True
    for folder in (cwd, *cwd.parents):
        try:
            os.lstat(folder / ".git")
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            pass
        return True
    return False


def _repo_above(cwd: Path) -> tuple[Path, Path] | None:
    """(root, common git dir) when git gave no answer: a timeout does not mean "no repo"."""
    for folder in (cwd, *cwd.parents):
        found = _git_dir(folder)
        if found:
            try:
                shared = plainfile.read_text(found / "commondir").strip()
            except (OSError, UnicodeDecodeError):
                shared = "."
            return folder, Path(os.path.normpath(found / shared))
    return None


def _project_from_files(root: Path, common: Path) -> Project:
    """The project of a checkout when git gave no answer.

    A linked worktree belongs to the checkout that holds `.git`, or to a bare repo, which has no
    index. With the worktree as its own home, the load would look for another memory."""
    home = main_root = root
    if Path(os.path.normpath(_git_dir(root) or common)) != common:
        checkout = common.name == ".git" and (common / "index").is_file()
        if checkout or not (common / "index").is_file():
            home = common.parent if common.name == ".git" else common
        main_root = home if checkout else root
    known = list(dict.fromkeys((main_root, root)))
    return Project(root=root, main_root=main_root, checkouts=known, common_dir=common, home=home)


def plain_root(cwd: Path) -> Path:
    """Outside git: the nearest folder, from cwd up, with a memory link or .memory-path.

    The walk does not check the home folder or the file system root, so one
    stray link there cannot catch every folder. With no match, cwd is the root.
    """
    stops = {Path.home().absolute(), Path(cwd.anchor)}
    folder = cwd
    while folder not in stops:
        link, path_file = folder / LINK_NAME, folder / PATH_FILE
        if (link.is_symlink() and _owner_put(None, link)) or (
            path_file.is_file() and _owner_put(None, path_file)
        ):
            return folder
        if folder.parent == folder:
            break
        folder = folder.parent
    return cwd


class Checkouts(NamedTuple):
    first: Path  # the main checkout, or the bare repo
    bare: bool
    folders: list[Path]  # each checkout that exists
    branches: set[str]  # the branches that are checked out


def _checkouts(root: Path) -> Checkouts | None:
    """The list of git. None when git gave no sure answer."""
    before = deadline.git_unsure()
    out = run_git(root, "worktree", "list", "--porcelain")
    if not out:  # with no repo, this folder is the only one
        return Checkouts(root, False, [root], set()) if deadline.git_unsure() == before else None
    entries = [entry.split("\n") for entry in out.split("\n\n")]
    live = [e for e in entries if not any(line.startswith("prunable") for line in e)]
    folders = [Path(e[0].removeprefix("worktree ")) for e in live if "bare" not in e]
    mark = "branch refs/heads/"
    names = {line.removeprefix(mark) for e in live for line in e if line.startswith(mark)}
    first = Path(entries[0][0].removeprefix("worktree "))
    return Checkouts(first, "bare" in entries[0], [p for p in folders if p.is_dir()], names)


def resolve_memory_dir(project: Project, flag: str | None = None) -> tuple[Path, str]:
    """Return the memory folder and where the setting came from.

    Order: flag, MEMORY_DIR, the .memory-path target when it holds a memory, a link that
    resolves to a memory, the place this repo last recorded, the .memory-path target, then
    the default folder. A name is only a guess, so a link or a record beats it. A link that can lead
    to another project's memory does not count.
    """
    if flag:
        return Path(flag).expanduser().absolute(), "flag"
    env = os.environ.get(ENV_DIR)
    if env:
        return Path(env).expanduser().absolute(), ENV_DIR
    named = _path_file_target(project)
    if named and holds_memory(named):
        return named, PATH_FILE
    linked = linked_memory(project)
    if linked and not _is_stray(project, linked):
        return linked, "link"
    recorded = _recorded_memory(project)
    if recorded:
        return recorded, "this repo's record"
    if named:
        return named, PATH_FILE
    return default_memory_dir(project), "default"


# The sources of resolve_memory_dir whose own name does not read well after "from".
SOURCE_WORDS = {"flag": "--path", "link": f"the {LINK_NAME} link", "default": "the default place"}


def source_words(source: str) -> str:
    return SOURCE_WORDS.get(source, source)


def no_memory_folder(memdir: Path, source: str) -> str:
    return (
        f"no memory folder at {clean_path(memdir)} (from {source_words(source)}); run `memory init`"
    )


def holds_memory(folder: Path) -> bool:
    return (folder / "facts").is_dir()


def _path_file_target(project: Project) -> Path | None:
    path_file = project.home / PATH_FILE
    if not path_file.is_file() or not _owner_put(project, path_file):
        return None
    try:
        lines = plainfile.read_text(path_file).splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    first = lines[0].strip() if lines else ""
    if not first:
        return None
    target = Path(first).expanduser()
    if not target.is_absolute():
        target = project.home / target
    return Path(os.path.normpath(target))


def linked_memory(project: Project) -> Path | None:
    """The memory that an existing link resolves to. The main checkout's link goes first."""
    for checkout in [project.main_root, *project.checkouts]:
        link = checkout / LINK_NAME
        if link.is_symlink() and holds_memory(link) and _owner_put(project, link):
            return link.resolve()
    return None


def _is_stray(project: Project, linked: Path) -> bool:
    """True when the memory has not the recorded id, and only another worktree leads to it or this
    repo moved. For a worktree that its repo does not know, the repo there can be another one."""
    record = _read_record(project)
    if record is None:
        moved = moved_worktree(project)
        return bool(moved and moved.now and (moved.repo / moved.record).parent.exists())
    stays = record.repo in (None, project_key(project))
    if stays and (project.main_root / LINK_NAME).resolve() == linked:
        return False
    return not _is_recorded(record, linked)


def _owner_put(project: Project | None, path: Path) -> bool:
    """True for a pointer that the owner put here: a file of this user that git does not track.

    A file that git tracks came with the repo, from anyone who can commit to it. A file of another
    user, such as one in a shared folder outside git, came from that user. When git cannot say,
    the pointer counts: the owner wrote it, and to set it aside loses the owner's memory.
    """
    try:
        if not _mine(path.lstat()):
            return False
    except OSError:
        return False
    return project is None or not project.is_git or pointer_tracked(path) is not True


def _pointers(project: Project) -> list[Path]:
    """Each `.memory-path` and `memory-bank` link that the memory search can read, in order."""
    found = [project.home / PATH_FILE] if (project.home / PATH_FILE).is_file() else []
    links = (c / LINK_NAME for c in dict.fromkeys([project.main_root, *project.checkouts]))
    return found + [link for link in links if link.is_symlink()]


def tracked_pointers(project: Project) -> list[Path]:
    """The pointers that the memory search reads and git tracks. None of them counts.

    The search reads `.memory-path`, then each link up to the first one that it uses.
    """
    if not project.is_git:
        return []
    found = []
    for path in _pointers(project):
        found.append(path)
        if path.name == LINK_NAME and holds_memory(path) and pointer_tracked(path) is not True:
            break
    return [path for path in found if pointer_tracked(path) is True]


def unverified_pointers(project: Project) -> list[Path]:
    """The pointers for which git gave no answer, such as when a hook's time ran out."""
    if not project.is_git:
        return []
    return [path for path in _pointers(project) if pointer_tracked(path) is None]


class Identity(NamedTuple):
    """What a memory says about itself. A memory from before the owner line has no owner."""

    id: str
    roots: set[str]
    owner: Path | None


class Record(NamedTuple):
    """What a repo says about its memory. A record from before the repo line has no repo."""

    id: str
    place: Path
    repo: Path | None


def read_identity(folder: Path) -> Identity | None:
    """A memory's id, its project's root commits and its owner. None when it has no id."""
    try:
        lines = plainfile.read_text(folder / IDENTITY_FILE).splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines or not lines[0].strip():
        return None
    roots = set(lines[1].split()) if len(lines) > 1 else set()
    return Identity(lines[0].strip(), roots, Path(lines[2]) if len(lines) > 2 else None)


def write_identity(folder: Path, identity: Identity) -> None:
    """Replace the file whole, so a reader never sees half of it."""
    roots = " ".join(sorted(identity.roots))
    temp = plainfile.inside(folder, folder / f"{IDENTITY_FILE}.{os.getpid()}")
    plainfile.write_text(temp, f"{identity.id}\n{roots}\n{identity.owner}\n")
    os.replace(temp, folder / IDENTITY_FILE)


def project_key(project: Project) -> Path:
    """The one path that names this project in each of its checkouts."""
    return (project.common_dir or project.home).resolve()


def record_file(project: Project) -> Path | None:
    return project.common_dir / RECORD_FILE if project.common_dir else None


def _read_record(project: Project) -> Record | None:
    """The memory that this repo last saw."""
    return _record_in(record_file(project))


def _record_in(path: Path | None) -> Record | None:
    try:
        lines = plainfile.read_text(path).splitlines() if path else []
    except (OSError, UnicodeDecodeError):
        return None
    if len(lines) < 2:
        return None
    return Record(lines[0], Path(lines[1]), Path(lines[2]) if len(lines) > 2 else None)


def recorded_repo(project: Project) -> Path:
    """The repo that this repo's record names. A copied or a moved repo brings the first one's."""
    record = _read_record(project)
    return record.repo if record and record.repo else project_key(project)


def _has_id(folder: Path, memory_id: str) -> bool:
    identity = read_identity(folder)
    return holds_memory(folder) and identity is not None and identity.id == memory_id


def _is_recorded(record: Record, folder: Path) -> bool:
    """True for the memory with the recorded id. A copy that leaves out the dot files loses the id,
    so a memory with none counts too, but only at the recorded place."""
    if read_identity(folder) is None:
        return holds_memory(folder) and folder.resolve() == record.place.resolve()
    return _has_id(folder, record.id)


def _is_away(project: Project, record: Record) -> bool:
    """True when this repo did not move, but the folder that held its memory is gone too. Such a
    place can be on a disk that is not connected, and a memory elsewhere can be an old copy."""
    return record.repo == project_key(project) and not record.place.parent.is_dir()


def _candidates(project: Project, moved: MovedWorktree | None = None) -> list[Path]:
    """The memories near the project that can be its own: at an expected place, one level inside
    one (a move into a folder that exists puts it there), and each copy. It chooses none."""
    record = _read_record(project)
    known = [record] if record else []
    links = (_dangling_target(project), linked_memory(project), *_earlier_memories(project))
    places = [*itertools.islice(_default_places(project), 2), *links]
    if moved:
        known = [r for repo in moved.now if (r := _record_in(repo / moved.record))]
        repos = (moved.repo, *moved.now)
        places += [r.with_name(f"{r.name.removesuffix('.git')}.memory") for r in repos]
    places = [place for place in (*places, *(r.place for r in known)) if place]
    folders = (f for p in places for parent in (p.parent, p) for f in _folders(parent))
    near = {f.resolve(): f for f in reversed([*folders]) if holds_memory(f)}
    expected = {place.resolve() for place in places}
    named = {f for real, f in near.items() if expected & {real, real.parent}}
    ids = {r.id for r in known} | {i.id for f in named if (i := read_identity(f))}
    return sorted(f for f in near.values() if f in named or any(_has_id(f, i) for i in ids))


def _recorded_memory(project: Project) -> Path | None:
    """The memory with the recorded id, at its recorded place or moved under an expected name.

    A copy has the same id, so the id alone cannot tell the real memory from an old backup.
    With more than one, or with a name that nothing expects, a person or agent must choose.
    """
    record = _read_record(project)
    if record is None:
        return None
    if _is_recorded(record, record.place):
        return record.place
    linked = linked_memory(project)
    if _is_away(project, record) or (linked and _is_stray(project, linked)):
        return None
    found = [folder for folder in _candidates(project) if _has_id(folder, record.id)]
    expected = (record.place, *itertools.islice(_default_places(project), 2))
    beside = len(found) == 1 and found[0].parent in (project.home.parent, record.place.parent)
    return found[0] if beside and found[0].name in {p.name for p in expected} else None


OURS, COPY, ANOTHER, UNCLAIMED = "ours", "copy", "another", "unclaimed"


def _still_uses(owner: Path, memory_id: str, memdir: Path) -> bool:
    """True when the project at `owner` still exists and still uses this folder.

    A copy of a memory has the same id, so the place in the record tells the two apart.
    """
    try:
        lines = plainfile.read_text(owner / RECORD_FILE).splitlines()
    except (OSError, UnicodeDecodeError):
        lines = []
    if lines:
        return lines[0] == memory_id and lines[1:2] in ([], [str(memdir.resolve())])
    link = owner / LINK_NAME
    return link.is_symlink() and link.resolve() == memdir.resolve()


def _linked_here(project: Project, memdir: Path) -> bool:
    """True when the owner linked this project's folder to the memory.

    `git add -A` in a new repo also adds the link. Such a link is older than the git folder. One
    that came with a repo is newer, because git writes it after it makes its folder.
    """
    link = project.home / LINK_NAME
    if not link.is_symlink() or link.resolve() != memdir.resolve():
        return False
    if _owner_put(project, link):
        return True
    try:
        made = (project.common_dir / "description").stat()  # written once, by `git init`
        info = link.lstat()
    except OSError:
        return False
    return _mine(info) and info.st_mtime_ns < made.st_mtime_ns


def owns(project: Project, identity: Identity, memdir: Path) -> bool:
    """True when the owner line names this project. Its folder can have got a git folder, or have
    lost it, since the line was written."""
    owner = identity.owner
    if owner is None or owner == project_key(project):
        return owner is not None
    return _repo_of(owner) == project.home.resolve() and _linked_here(project, memdir)


def owner_state(project: Project, memdir: Path) -> tuple[str, Path | None]:
    """Whose memory this is: (OURS, None), (COPY, owner), (ANOTHER, owner, when known) or
    (UNCLAIMED, the owner that left).

    A move and a copy look alike from inside a repo, so with its owner gone, this memory belongs
    to no repo until one of them takes it with `memory init`, unless its root commits say that it
    belongs to another history. The usual call reads two small files and runs no git.
    """
    identity = read_identity(memdir)
    here = project_key(project)
    if identity is None or owns(project, identity, memdir):
        return OURS, None
    if identity.owner and _still_uses(identity.owner, identity.id, memdir):
        record = _read_record(project)
        copied = record and record.id == identity.id and record.repo not in (None, here)
        return (COPY if copied else ANOTHER), identity.owner
    ours = root_commits(project)
    if identity.roots and ours and not identity.roots & ours:
        return ANOTHER, None
    return (UNCLAIMED, identity.owner) if identity.owner else (OURS, None)


def _repo_of(key: Path) -> Path:
    return key.parent if key.name == ".git" else key


def _shown(owner: Path | None) -> str:
    return f"another project ({clean_path(_repo_of(owner))})" if owner else "another project"


def _other_claimants(project: Project, memdir: Path, gone: Path) -> list[Path]:
    """Repos beside this one or beside the gone owner whose record names this memory."""
    identity = read_identity(memdir)
    here = project_key(project)
    parents = dict.fromkeys((project.home.parent, _repo_of(gone).parent))
    return [
        folder
        for parent in parents
        for folder in _folders(parent)
        if (folder / ".git").resolve() != here and _still_uses(folder / ".git", identity.id, memdir)
    ]


def _keep_apart(project: Project, memdir: Path) -> str:
    """The command for a memory of this repo that keeps these facts."""
    place = default_memory_dir(project)
    if place.exists():
        place = place.with_name(f"{project.home.name}-own.memory")
    old, new = shell_word(memdir), shell_word(place)
    return f"`cp -R {old} {new} && memory init --path {new}`"


def owner_line(project: Project, memdir: Path) -> str | None:
    """The one line that says this memory belongs to another project. None when it does not."""
    state, owner = owner_state(project, memdir)
    if state == OURS:
        return None
    if state == COPY:
        return (
            f"note: {clean_path(memdir)} belongs to {_shown(owner)}, and this repo holds a "
            "record from before "
            "a copy or a move. What you add here goes there. To keep these facts in a memory of "
            f"this repo: {_keep_apart(project, memdir)}."
        )
    if project.is_git and (
        run_git(project.root, "config", "--local", "--bool", "--get", SHARED_SETTING) == "true"
    ):
        return None
    if state == UNCLAIMED:
        others = _other_claimants(project, memdir, owner)
        if not others:
            return None
        names = " and ".join(clean_path(folder) for folder in others)
        return (
            f"note: {clean_path(memdir)} was set up by {clean_path(_repo_of(owner))}, "
            "which is gone, and "
            f"{names} also "
            "uses it. Each can be that repo moved or a copy of it, so each reads and writes its "
            "facts. `memory init` in the repo that keeps it takes it. To keep these facts in a "
            f"memory of this repo: {_keep_apart(project, memdir)}."
        )
    share = f" To share on purpose: `git config {SHARED_SETTING} true`." if project.is_git else ""
    return (
        f"note: {clean_path(memdir)} belongs to {_shown(owner)}, so both projects read and write "
        "its facts. For a memory of its own: "
        f"`memory init --path {shell_word(default_memory_dir(project))}`.{share}"
    )


def copy_line_once(project: Project, memdir: Path) -> str | None:
    """The line for a copied or a moved repo, the first time only in each state."""
    state = owner_state(project, memdir)[0]
    line = owner_line(project, memdir) if state in (COPY, UNCLAIMED) else None
    if line is None or not project.is_git:
        return None
    marker = project_key(project) / COPY_NOTED_FILE
    noted = f"{project_key(project)} {state}"
    try:
        if plainfile.read_text(marker) == noted:  # a second copy brings this file along
            return None
    except (OSError, UnicodeDecodeError):
        pass
    with contextlib.suppress(OSError):
        plainfile.write_text(marker, noted)
    return line


def load_owner_line(project: Project, memdir: Path) -> str | None:
    """Each load says it, unless this is a copied or a moved repo, which hears it once."""
    if owner_state(project, memdir)[0] in (COPY, UNCLAIMED):
        return copy_line_once(project, memdir)
    return owner_line(project, memdir)


def _folders(parent: Path) -> list[Path]:
    try:
        return sorted(p for p in parent.iterdir() if p.is_dir())
    except OSError:
        return []


def tree_env() -> dict[str, str]:
    """The environment for git in a folder that the caller names.

    A git hook sets GIT_DIR. With it, git reads that repo and calls the current folder its
    top, whichever folder that is.
    """
    return {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_ENV}


_LISTED: dict[tuple[str, str, int, int], bool] = {}
_INDEX_READ_LIMIT = 64 * 1024 * 1024
_FULL_PATH_INDEXES = (b"\0\0\0\x02", b"\0\0\0\x03")


def _index_may_list(git_dir: Path, rel: str) -> bool:
    """False only when the index file shows, with no git, that it lists neither rel nor a path
    under it.

    Index versions 2 and 3 hold each path in full. A split index (extension "link"), a sparse
    index ("sdir"), version 4 or a name that is not ASCII can hide a path, so then git must say.
    """
    if not rel.isascii():
        return True
    try:
        data = plainfile.read_bytes(git_dir / "index", limit=_INDEX_READ_LIMIT)
    except OSError:
        return True
    if data[:4] != b"DIRC" or data[4:8] not in _FULL_PATH_INDEXES:
        return True
    if b"link" in data or b"sdir" in data:
        return True
    name = rel.encode()
    return name + b"\0" in data or name + b"/" in data


def git_lists(tree: Path, rel: str) -> bool | None:
    """True when git in the work tree `tree` tracks rel or a file under it. None when git cannot
    say. The tree is the top of a checkout, and only its own index counts.

    The index file answers a "no" with no git where it can. Each answer is kept until the index
    changes, so a hook seldom runs git for it.
    """
    git_dir = _git_dir(tree)
    if git_dir is None:
        return False  # not the top of a checkout, such as a bare repo: no index of its own
    try:
        info = (git_dir / "index").stat()
    except FileNotFoundError:
        return False  # git makes the index at the first add
    except OSError:
        return None
    key = (str(tree), rel, info.st_mtime_ns, info.st_size)
    if key not in _LISTED:
        if _index_may_list(git_dir, rel):
            listed = run_git(tree, "--literal-pathspecs", "ls-files", "--", rel, env=tree_env())
            if listed is None:
                return None
            _LISTED[key] = bool(listed)
        else:
            _LISTED[key] = False
    return _LISTED[key]


def pointer_tracked(path: Path) -> bool | None:
    """Whether git tracks this `.memory-path` or `memory-bank`. None when git cannot say.

    A pointer sits at the top of a checkout, so only that checkout's index counts. A repo
    above it, such as a home folder kept in git, does not choose this project's memory.
    """
    return git_lists(path.parent, path.name)


def memory_tracked_by(project: Project, folder: Path) -> Path | None:
    """The work tree of a repo that holds the project and tracks the memory folder or a file in it.

    Such a repo shares the memory with each person who commits to the project: the project repo
    itself, or a repo above it. Any other repo, such as a repo of the memory folder itself or one
    that backs up several memories, is the owner's private history. When git cannot say, None.
    """
    real = Path(os.path.realpath(folder))
    for tree in (real, *real.parents):
        if not holds_project(project, tree) or _git_dir(tree) is None:
            continue
        if git_lists(tree, real.relative_to(tree).as_posix()):
            return tree
    return None


def holds_project(project: Project, tree: Path) -> bool:
    """True when a checkout of the project is in this work tree, so its repo can share the
    memory with the project."""
    real = Path(os.path.realpath(tree))
    checkouts = {project.root, *project.checkouts}
    return any(Path(os.path.realpath(c)).is_relative_to(real) for c in checkouts)


def enclosing_trees(folder: Path) -> list[Path]:
    """Every git work tree that holds this folder, nearest first."""
    trees: list[Path] = []
    here = folder.resolve()
    while True:
        while not here.is_dir():
            here = here.parent
        top = run_git(here, "rev-parse", "--show-toplevel", env=tree_env())
        if not top:
            return trees
        trees.append(Path(top))
        if Path(top).parent == Path(top):
            return trees
        here = Path(top).parent


def _default_places(project: Project) -> Iterator[Path]:
    """The folders that a memory with no stated place can have, by name, in order."""
    home = project.home
    if project.bare:
        # In the layout proj/.bare the worktrees sit beside it, and proj names the project.
        stem = home.parent.name if home.name.startswith(".") else home.name.removesuffix(".git")
        base = home.parent / f"{stem}.memory"
    else:
        sibling = home.parent / f"{home.name}.memory"
        if holds_memory(sibling):
            yield sibling
        base = _place_outside_trees(home, sibling)
    yield base
    stem = base.name.removesuffix(".memory")
    yield base.with_name(f"{stem}-own.memory")
    for number in itertools.count(2):
        yield base.with_name(f"{stem}-own-{number}.memory")


def _is_ours(project: Project, folder: Path) -> bool:
    """True when something shows that a memory found only by its name is this project's.

    A deleted or a renamed project can leave its memory beside a new one with the same name. The
    proof is this folder's own link, this repo's record, a shared root commit, or the line that
    each setup since 0.3.0 writes in this repo's exclude file. An owner that still uses the memory
    is proof against it.
    """
    identity = read_identity(folder)
    owner = identity.owner if identity else None
    if owner is None:
        if _linked_here(project, folder):
            return True
    elif owner != project_key(project):
        if owns(project, identity, folder):
            return True
        if _still_uses(owner, identity.id, folder):
            return False
    record = _read_record(project)
    if record:
        return _recorded_memory(project) in (folder, folder.resolve())
    if identity and identity.roots:
        ours = root_commits(project)
        if ours & identity.roots:
            return True
        if ours:
            return False
    return _was_set_up(project)


def _was_set_up(project: Project) -> bool:
    """True when `memory init` ran in this repo. A new repo or a fresh clone has no such line."""
    if project.common_dir is None:
        return False
    try:
        path = project.common_dir / "info" / "exclude"
        lines = plainfile.read_text(path, errors="replace").splitlines()
    except OSError:
        return False
    return LINK_NAME in lines


def _default_place(project: Project) -> tuple[Path, list[Path]]:
    """The first default place that is free or ours, and the memories before it that are not."""
    unproven: list[Path] = []
    for place in _default_places(project):
        if not holds_memory(place) or _is_ours(project, place):
            return place, unproven
        if place not in unproven:
            unproven.append(place)
    raise AssertionError("the places do not end")


def default_memory_dir(project: Project) -> Path:
    return _default_place(project)[0]


def unproven_memories(project: Project) -> list[Path]:
    """Memories under this project's name that nothing shows to be its own. None is read."""
    return _default_place(project)[1]


def unproven_note(folders: list[Path], start: bool = True) -> str:
    """One line: where the older notes are, how to take them, and how to start empty."""
    places = " and ".join(clean_path(folder) for folder in folders)
    commands = " or ".join(f"`memory init --path {shell_word(folder)}`" for folder in folders)
    empty = " To start empty: `memory init`." if start else ""
    return (
        f"Older notes are at {places}. Nothing shows that they belong to this project, so they "
        f"are not used here. To take them: {commands}.{empty} An agent asks the person first."
    )


def _place_outside_trees(home: Path, sibling: Path) -> Path:
    trees = enclosing_trees(home.parent)
    if not trees or not os.access(trees[-1].parent, os.W_OK):
        return sibling
    # A folder inside a work tree can be committed by `git add -A` or deleted by `git clean`.
    outermost = trees[-1]
    path = home.resolve().relative_to(outermost)
    return outermost.parent / f"{'.'.join((outermost.name, *path.parts))}.memory"


@dataclass
class LostMemory:
    """What this project knows about a memory that it cannot reach."""

    gone: Path | None
    found: list[Path]
    default: Path
    unproven: list[Path] = field(default_factory=list)
    root: Path | None = None
    worktree: MovedWorktree | None = None


class MovedWorktree(NamedTuple):
    """A git worktree that its repo does not know any more. `now` has each folder that lists it."""

    repo: Path
    record: Path
    now: list[Path]


def moved_worktree(project: Project) -> MovedWorktree | None:
    marker = project.root / ".git"
    if project.is_git or not marker.is_file():
        return None
    try:
        named = plainfile.read_text(marker, errors="replace").removeprefix("gitdir:").strip()
        git_dir = Path(os.path.normpath(project.root / named))
        if git_dir.exists() or git_dir.parent.name != "worktrees":
            return None
    except OSError:  # we cannot look there, so nothing shows that the repo moved
        return None
    repo = _repo_of(git_dir.parent.parent)
    entry = git_dir.relative_to(repo) / "gitdir"
    now = []
    for folder in (*project.root.parents, *_folders(repo.parent), *_folders(project.root.parent)):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            place = (folder / entry).parent / plainfile.read_text(folder / entry).strip()
            if place.is_relative_to(repo):  # a worktree inside the repo moved with it
                place = folder / place.relative_to(repo)
            if place.resolve() == marker.resolve() and folder.resolve() not in now:
                now.append(folder.resolve())
    return MovedWorktree(repo, entry.parents[2] / RECORD_FILE, now)


def lost_memory(project: Project) -> LostMemory | None:
    """Read only. None means that nothing shows that this project had a memory.

    `gone` is proof that it had one. `found` alone is only a folder that could be its memory.
    `unproven` is a memory under this project's own name that can be another project's.
    """
    record, moved = _read_record(project), moved_worktree(project)
    gone = _dangling_target(project) or (record.place if record else None)
    found = _candidates(project, moved) if gone or moved else _earlier_memories(project)
    if moved and not (moved.now or found):
        moved = None  # nothing near can be its project, so it is a folder like any other
    gone = gone or (moved.repo if moved else None)
    default, unproven = _default_place(project)
    if gone is None and not found and not unproven:
        return None
    return LostMemory(gone, found, default, unproven, project.main_root, moved)


def described(folder: Path, command: bool = True) -> str:
    """A memory, its owner and its number of notes. A path that shows exactly gets its command."""
    identity = read_identity(folder)
    owner = clean_path(_repo_of(identity.owner)) if identity and identity.owner else "not known"
    count = 0
    for file in (folder / "facts").glob("*.jsonl"):
        with contextlib.suppress(OSError):
            count += plainfile.read_bytes(file).count(b'"text":')
    exact = command and clean_path(folder) == str(folder)
    shown = f"`memory init --path {shell_word(folder)}`" if exact else clean_path(folder)
    return f"{shown} (owner: {owner}; notes written: {count})"


def earlier_note(found: list[Path]) -> str:
    """One short note. It names only a folder under a name this project is known to have had."""
    commands = " or ".join(f"`memory init --path {shell_word(folder)}`" for folder in found)
    return f"A memory beside this project could be its own under an earlier name: {commands}."


def beside_line(project: Project, memdir: Path) -> str | None:
    """Said at each load and check until the folder is adopted, denied or gone."""
    found = [f for f in _earlier_memories(project) if f.resolve() != memdir.resolve()]
    if not found:
        return None
    deny = " and ".join(
        f"`git config --add {NOT_EARLIER_SETTING} {clean_path(f.name)}`" for f in found
    )
    return f"note: {earlier_note(found)} If not: {deny}."


def lost_note(lost: LostMemory) -> str:
    """Say what is known and the one command that is needed."""
    if lost.gone is None and lost.unproven:
        return unproven_note([*lost.unproven, *lost.found])
    if lost.gone is None:
        return f"{earlier_note(lost.found)} If not, run `memory init`."
    # A bare init would hide a memory that this project is known to have.
    parts = [f"This project's memory was at {clean_path(lost.gone)}, and it is not there."]
    if lost.worktree:
        parts = [f"Git in {clean_path(lost.worktree.repo)} does not know this worktree any more."]
        near = ", ".join(map(clean_path, lost.worktree.now)) or "no folder near"
        parts.append(f"Git lists it in: {near}.")
    if not lost.gone.parent.is_dir():
        parts.append("If it is on another disk, connect that disk.")
    names = " or ".join(described(folder, not lost.worktree) for folder in lost.found)
    if names:
        parts.append(f"Found, and each can be an old copy or another project's: {names}.")
    if lost.worktree:
        parts.append("The README of cairnkit has the steps under `After a rename or a move`.")
    elif names:
        inexact = [folder for folder in lost.found if clean_path(folder) != str(folder)]
        root = clean_path(lost.root)
        if len(inexact) < len(lost.found):
            parts.append(f"Choose one, and run its command in the folder {root}.")
        if inexact:
            parts.append("A name without a command is not shown exactly. To choose that one, run")
            parts.append(f"`memory init` in the folder {root}, with `--path` and the exact folder.")
        parts.append("An agent asks the person first.")
    else:
        parts.append("If you moved it, run `memory init --path NEW_PLACE`. To start a new memory")
        parts.append(f"instead: `memory init --path {shell_word(lost.default)}`.")
    return " ".join(parts)


def old_copy_note(project: Project, folder: Path) -> str | None:
    """One sentence when an old copy is surely the memory of another project, else None."""
    identity, record = read_identity(folder), _read_record(project)
    if identity is None or (record and record.id == identity.id):
        return None
    ours = root_commits(project)
    other_history = ours and identity.roots and not ours & identity.roots
    if owner_state(project, folder)[0] != ANOTHER and not other_history:
        return None
    return f"{described(folder, command=False)} is a memory of another project."


def _dangling_target(project: Project) -> Path | None:
    for checkout in [project.main_root, *project.checkouts]:
        link = checkout / LINK_NAME
        if link.is_symlink() and not link.exists():
            return Path(os.path.normpath(checkout / os.readlink(link)))
    return None


def _known_names(project: Project) -> set[str]:
    """Names this project is known to have had: in its record, and its remote's last part."""
    record = _read_record(project)
    names = {record.place.name.removesuffix(".memory")} if record else set()
    if record and record.repo:
        names.add(_repo_of(record.repo).name)
    url = run_git(project.root, "config", "--local", "--get", "remote.origin.url")
    if url:
        names.add(url.rstrip("/").replace(":", "/").rpartition("/")[2].removesuffix(".git"))
    return names


def _earlier_memories(project: Project) -> list[Path]:
    """Memories beside the project under a name that it is known to have had.

    Only `<name>.memory` with no folder `<name>` fits. An owner that still uses the memory rules
    it out, and so do root commits that this repo lacks. An empty repo has no root commits, so
    no memory that had commits can be its own. A local setting can deny a folder by name.
    """
    orphans = [
        folder
        for folder in _folders(project.home.parent)
        if folder.name.endswith(".memory")
        and not folder.with_suffix("").is_dir()
        and holds_memory(folder)
        and (folder / "config.toml").is_file()
    ]
    if not orphans or not project.is_git:
        return []
    names = _known_names(project)
    orphans = [folder for folder in orphans if folder.with_suffix("").name in names]
    if not orphans:
        return []
    denied = run_git(project.root, "config", "--local", "--get-all", NOT_EARLIER_SETTING) or ""
    ours = root_commits(project)
    found = []
    for folder in orphans:
        if folder.name in denied.splitlines():
            continue
        identity = read_identity(folder)
        if identity and identity.owner and _still_uses(identity.owner, identity.id, folder):
            continue
        if identity and identity.roots and not identity.roots & ours:
            continue
        found.append(folder)
    return found


def root_commits(project: Project) -> set[str]:
    if not project.is_git:
        return set()
    return set((run_git(project.root, "rev-list", "--max-parents=0", "HEAD") or "").split())


def current_branch(root: Path) -> str | None:
    """The branch of this checkout. During a rebase, the branch being rebased."""
    name = run_git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return name or _branch_from_files(root)


def _branch_from_files(root: Path) -> str | None:
    """The branch that the git dir names: a rebase's branch, else HEAD's. This needs no git."""
    folder = _git_dir(root)
    if folder is None:
        return None
    for path in (
        folder / "rebase-merge/head-name",
        folder / "rebase-apply/head-name",
        folder / "HEAD",
    ):
        try:
            text = plainfile.read_text(path).strip().removeprefix("ref: ")
        except (OSError, UnicodeDecodeError):
            continue
        # A reftable repo keeps this placeholder in HEAD.
        name = text.removeprefix("refs/heads/")
        return None if name == text or name == ".invalid" else name
    return None


def writer_name(root: Path) -> str:
    """The writer is MEMORY_WRITER, else the branch name, else `main`.

    In a repo where git gave no answer and the files name no branch, the name says so. Such a
    note must not land on `main`, because no session on another branch would see it.
    """
    cuts = deadline.git_cuts()
    name = os.environ.get("MEMORY_WRITER") or current_branch(root)
    if not name:
        name = UNREAD_WRITER if deadline.git_cuts() > cuts and _git_dir(root) else "main"
    safe = "".join(c if c.isalnum() or c in "._-" else "-" for c in name).strip(".-")
    return safe or "main"


def earlier_names(root: Path, branch: str | None) -> set[str] | None:
    """The names this branch had before `git branch -m`, from its reflog. None when git gives no
    sure answer. A branch with no commit has no ref and no reflog."""
    if not branch:
        return set()
    log = run_git(root, "reflog", "show", "--format=%gs", f"refs/heads/{branch}", timeout=1.0)
    if log is None:
        return None if branch_exists(root, branch) else set()
    prefix = "Branch: renamed refs/heads/"
    return {
        line[len(prefix) :].split(" to ", 1)[0]
        for line in log.split("\n")
        if line.startswith(prefix)
    }


# UNSURE has a space, so that no branch has this name.
OPEN, DONE, UNKNOWN, UNSURE = "open", "done", "unknown", "not sure"
# Work can land here first. A branch that merges only into another branch has not landed.
INTEGRATION_BRANCHES = ("dev", "develop")
_SAME_CHANGE_CHECKS = 30
_SAME_CHANGE_FILES = 100


@dataclass(eq=False)
class Branches:
    """One picture of the branches, for all notes of a command (`branches`). Whatever it holds
    comes from here, and no second question to git can contradict it."""

    root: Path
    main: str | None  # the branch that work merges into: origin's HEAD, else main, else master
    refs: dict[str, str]  # each local and remote ref, with its commit
    _listed: Checkouts | None = None
    _failed: int | None = None  # the count of git when it gave no sure list

    def checkouts(self) -> Checkouts | None:
        """Read when a step first needs them. After no sure answer, this picture asks again only
        when git gave one more unsure answer since then. A new picture always asks."""
        if not self._listed and self._failed != deadline.git_unsure():
            self._listed = _checkouts(self.root)
            self._failed = deadline.git_unsure()
        return self._listed

    def checked_out(self, name: str) -> bool | None:
        """Does a checkout have this branch? None when git gave no sure list."""
        listed = self.checkouts()
        return name in listed.branches if listed else None

    def holds(self, old: Branches) -> bool:
        """True when nothing that was read into `old` is different here."""
        same = (self.main, self.refs) == (old.main, old.refs)
        return same and (not old._listed or old._listed == self.checkouts())

    def local(self, name: str) -> str | None:
        return self.refs.get(f"refs/heads/{name}")

    def copies(self, name: str) -> list[str]:
        """The commits of the remote copies. `name` is `far` or `origin/far`."""
        far = ((ref.removeprefix("refs/remotes/"), ref) for ref in self.refs)
        return [
            self.refs[ref]
            for short, ref in far
            if short != ref and name in (short, short.partition("/")[2])
        ]

    def tip(self, name: str) -> str | None:
        """The commit of a local branch, else of a remote copy. None when no ref has the name."""
        return self.local(name) or next(iter(self.copies(name)), None)

    def bases(self, branch: str | None = None) -> list[str]:
        """The commits where work lands: of the local and `origin` copies, not of `branch`."""
        if not self.main:
            return []
        names = {self.main, *INTEGRATION_BRANCHES} - {branch}
        wanted = [
            f"{place}/{name}" for place in ("refs/heads", "refs/remotes/origin") for name in names
        ]
        return sorted({self.refs[ref] for ref in wanted if ref in self.refs})


_BRANCH_ROW = re.compile(r"(refs/[^ ]+) ([0-9a-f]{40,64}) ([^ ]*) \.")
_shared: ContextVar[dict | None] = ContextVar("shared_branches", default=None)


@contextlib.contextmanager
def shared_branches(new: bool = False) -> Iterator[None]:
    """All steps of a command use one picture of the branches, and each branch is read once. In a
    program that stays, each request needs a `new` one."""
    if _shared.get() is not None and not new:
        yield
        return
    token = _shared.set({})
    try:
        yield
    finally:
        _shared.reset(token)


def branches(root: Path) -> Branches | None:
    """The picture of the branches now. None when git gave no sure answer: then the next step of
    the command asks again."""
    shared = _shared.get()
    if shared is not None and root in shared:
        return shared[root]
    before = deadline.git_unsure()
    seen = _read_branches(root)
    if deadline.git_unsure() != before:
        return None
    if shared is not None:
        shared[root] = seen
    return seen


def newest_branches(root: Path) -> Branches | None:
    """A new picture, for a write that now has its lock. Later steps of the command use it too.
    When nothing changed, the old one stays, with the answers of its readers."""
    shared = _shared.get()
    if shared is None:
        return branches(root)
    old = shared.pop(root, None)
    seen = branches(root)
    if old and seen and seen.holds(old):
        shared[root] = old
        return old
    for key in [key for key in shared if key != root]:
        del shared[key]  # a reader with the old picture
    return seen


def _read_branches(root: Path) -> Branches:
    form = "--format=%(refname) %(objectname) %(symref) ."
    out = run_git(root, "for-each-ref", form, "refs/heads", "refs/remotes")
    rows = [_BRANCH_ROW.fullmatch(line) for line in out.split("\n")] if out else []
    if not all(rows):
        deadline.note_git_failure()
    if out == "" and run_git(
        root, "rev-parse", "--verify", "--quiet", "--abbrev-ref", "HEAD"
    ) not in (None, "HEAD"):
        deadline.note_git_failure()  # a branch with a commit is checked out
    found = {row[1]: row for row in rows if row}
    head = found.get("refs/remotes/origin/HEAD")
    if head:
        name = head[3].split("/", 2)[-1]
    else:  # git does not list an origin/HEAD whose branch is gone
        name = run_git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD") or ""
    others = (n for n in ("main", "master") if f"refs/heads/{n}" in found)
    main = name.split("/", 1)[-1] or next(others, None)
    return Branches(root, main, {ref: row[2] for ref, row in found.items()})


def default_branch(root: Path) -> str | None:
    """The branch that work merges into. None also when git gave no sure answer."""
    seen = branches(root)
    return seen.main if seen else None


def branch_reader(root: Path) -> BranchReader:
    shared = _shared.get()
    if shared is None:
        return BranchReader(root)
    # A cut during optional session work must not supply an incomplete answer to the load.
    return shared.setdefault((root, deadline.git_unsure()), BranchReader(root))


def _sure(ask):
    """Keep each answer. It is UNSURE when git gave no sure answer to a question behind it."""

    @functools.cache
    def asked(*args):
        before = deadline.git_unsure()
        answer = ask(*args)
        return answer if deadline.git_unsure() == before else UNSURE

    return asked


class BranchReader:
    """Reads (branch, recorded tip) to OPEN, DONE, UNKNOWN or UNSURE, and keeps each answer.

    A false end is worse than a stale note, so each read needs evidence.

    Work lands in the default branch or an integration branch, local or on `origin`.
    Open: a branch checked out in a worktree, a remote copy whose work did not land,
    and a branch whose reflog shows no commit of its own in a base.
    Done: a branch that is not checked out and whose own commits landed by a merge or a squash,
    a remote copy with no local branch whose tip a squash or a merge commit took, and a branch in
    no ref whose recorded tip landed, or that a reflog shows was renamed.
    Unknown: a branch in no ref with no such record. It can be a typo, a branch that comes later,
    a branch that is not fetched, a branch in another clone, or a branch deleted with work that
    did not land. A renamed branch reads as its new name.
    Unsure: git gave no sure answer to a question behind this one, so the caller must not guess.
    With no sure picture of the branches or the checkouts, each branch is unsure. Else another
    branch still gets its own answer.
    """

    def __init__(self, root: Path) -> None:
        self._root = root
        self._picture = functools.cache(lambda: branches(root))
        self._evidence: dict[str, dict] = {}  # what the picture said for the answer on a branch
        self._current = _sure(self._read_current)
        self._read = _sure(self._read_recorded)

    def __call__(self, branch: str, tip: str | None = None) -> str:
        return self._read(branch, tip)

    def _ask(self, branch: str) -> Callable:
        """Ask the picture a question for the answer on `branch`, and keep what it said."""
        said = self._evidence.setdefault(branch, {})

        def ask(question, *args):
            said[question, args] = answer = question(self._picture(), *args)
            return answer

        return ask

    def _read_current(self, branch: str) -> str:
        return _read_branch(self._root, branch, self._ask(branch)) if self._picture() else UNSURE

    def _read_recorded(self, branch: str, tip: str | None) -> str:
        status = self._current(branch)
        if status != UNKNOWN or not tip:
            return status
        landed = _recorded_landed(self._root, tip, self._ask(branch)(Branches.bases, branch))
        return DONE if landed else status

    def recheck(self) -> tuple[Callable[[str | None], bool], Callable[[], Checkouts | None]]:
        """For a write that now has its lock: what still stands in a new picture, and the checkouts.

        A branch stands when the new picture says the same to each question behind its answer, and
        None, the main lines, when their commits are the same. While the caller holds the lock, this
        asks git for the branches, and for the checkouts when an answer or a missing file needs
        them, but never about history. They need no sure answer about the branches."""
        old, new = self._picture(), newest_branches(self._root)

        def stands(branch: str | None) -> bool:
            if not old or not new:
                return False
            said = self._evidence.get(branch) if branch else {(Branches.bases, ()): old.bases()}
            return bool(said) and all(ask(new, *args) == said[ask, args] for ask, args in said)

        return stands, new.checkouts if new else functools.cache(lambda: _checkouts(self._root))


def merged_checker(root: Path, read=None):
    """Return a cached function: is the work of this branch surely done? `read` is the
    `branch_reader` of a caller that also asks which answers are UNSURE."""
    read = read or branch_reader(root)

    def is_merged(branch: str, tip: str | None = None) -> bool:
        return read(branch, tip) == DONE

    return is_merged


def branch_exists(root: Path, name: str) -> bool:
    """True for a local branch, or a remote copy named `far` or `origin/far`, or when git cannot
    say."""
    seen = branches(root)
    return seen is None or seen.tip(name) is not None


def _renamed_to(root: Path, name: str) -> str | None:
    """The new name of a renamed branch, "" when there is none, None when git cannot say.

    It reads the reflogs, which git keeps for 90 days by default.
    """
    marker = f"Branch: renamed refs/heads/{name} to refs/heads/"
    ask = ("log", "-g", "--all", "--format=%gs", _UTF_8, "--fixed-strings")
    log = run_git(root, *ask, f"--grep-reflog={marker}")
    if log is None:
        return None
    lines = [line for line in log.split("\n") if line.startswith(marker)]
    return lines[0].removeprefix(marker) if lines else ""


def _read_branch(root: Path, branch: str, ask: Callable) -> str:
    main = ask(getattr, "main")
    if not main or branch == main:
        return OPEN
    names = {branch}
    while not (tip := ask(Branches.local, branch)):
        copies = ask(Branches.copies, branch)
        if copies:
            bases = ask(Branches.bases, branch)
            landed = all(any(_copy_landed(root, c, b) for b in bases) for c in copies)
            return DONE if landed else OPEN
        renamed = _renamed_to(root, branch)
        if renamed == "":
            return DONE if len(names) > 1 else UNKNOWN
        if renamed is None or renamed in names:
            return OPEN
        names.add(renamed)
        branch = renamed
    live = ask(Branches.checked_out, branch)
    if live is None:
        return UNSURE
    if branch == main or live:
        return OPEN
    bases = ask(Branches.bases, branch)
    return DONE if any(_landed(root, branch, tip, b) for b in bases) else OPEN


IN_BASE, SQUASHED, NOT_THERE = "in base", "squashed", "not there"
_UTF_8 = "--encoding=UTF-8"  # a setting can make `git log` print another one


def _taken(root: Path, tip: str, base: str) -> str:
    """How the commit `base` holds the work of the commit `tip`.

    Both are commit ids, so NOT_THERE stays true and the tidy keeps it (`not_landed`). It does not
    keep it when a git call failed or got no answer, because that reads as "no" too.
    """
    if not_landed.known(tip, base):
        return NOT_THERE
    before = deadline.git_unsure()
    fork = _common(root, tip, base)
    if fork == tip:
        return IN_BASE
    if fork and _squashed(root, fork, tip, base):
        return SQUASHED
    if deadline.git_unsure() == before:
        not_landed.keep(tip, base)
    return NOT_THERE


def _landed(root: Path, branch: str, tip: str, base: str) -> bool:
    how = _taken(root, tip, base)
    return how == SQUASHED or (how == IN_BASE and _made_commit_landed(root, branch, tip, base))


def _copy_landed(root: Path, tip: str, base: str) -> bool:
    """A remote copy has no reflog of its work, so a tip in the base needs a merge that names it."""
    how = _taken(root, tip, base)
    if how != IN_BASE:
        return how == SQUASHED
    merges = run_git(root, "log", "--merges", "--format=%P", _UTF_8, f"{tip}..{base}") or ""
    return any(tip in line.split()[1:] for line in merges.splitlines())


def _recorded_landed(root: Path, recorded: str | None, bases: list[str]) -> bool:
    """A gone branch ended if its recorded commit landed. A commit that did not is live work."""
    if not recorded or not _commit_here(root, recorded):
        return False
    return any(_taken(root, recorded, b) != NOT_THERE for b in bases)


def _commit_here(root: Path, commit: str | None) -> bool:
    """True when this clone has the commit. Another clone's unpushed tip is not here."""
    ask = ("rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
    return bool(commit) and run_git(root, *ask) is not None


def _common(root: Path, commit: str, base: str) -> str | None:
    """The newest commit that both have. It is `commit` itself when the base holds that."""
    found = _ids(run_git(root, "merge-base", commit, base), 1, base)
    return found[0] if found else None


def _ids(answer: str | None, count: int, like: str) -> list[str] | None:
    """The ids in an answer, each as long as the id `like`. An answer with other text, or with more
    or fewer ids, is not sure."""
    if answer is None:
        return None
    ids = answer.split("\n")
    if len(ids) == count and all(re.fullmatch(f"[0-9a-f]{{{len(like)}}}", item) for item in ids):
        return ids
    deadline.note_git_failure()
    return None


# The reflog actions that make a new commit on the branch. A fast-forward, a reset and a
# create move a branch to a commit that was made elsewhere.
_MADE_HERE = ("commit", "cherry-pick:", "revert:", "am:")
_REFLOG_CHECKS = 20


def _made_commit_landed(root: Path, branch: str, tip: str, base: str) -> bool:
    """True when the reflog shows a commit made on this branch, and it is in the base.

    The tip is in the base. That proves nothing by itself: a new branch with no commits has one too.
    A rebase rewrites the commits that were made, so its result counts after one of them.
    """
    log = run_git(root, "log", "-g", "--format=%H %gs", _UTF_8, f"refs/heads/{branch}") or ""
    commits, actions = [], []
    for line in log.split("\n"):
        commit, _, action = line.partition(" ")
        commits.append(commit)
        actions.append(action)
    made = [i for i, a in enumerate(actions) if a.startswith(_MADE_HERE) or "Merge made" in a]
    if not made:
        return False
    rebased = [i for i, a in enumerate(actions[: made[-1]]) if a.startswith("rebase")]
    checks = sorted({*made, *rebased})[:_REFLOG_CHECKS]
    made_here = (commits[i] for i in checks)
    return any(made == tip or _common(root, made, base) == made for made in made_here)


def _squashed(root: Path, fork: str, tip: str, base: str) -> bool:
    """True when the branch changes something after `fork`, and the base holds that change.

    The base holds it when a merge of the branch changes nothing (needs git 2.38), or when one
    commit there makes the same change, for a base that changed those lines later. A commit copied
    with its author date and subject is a cherry-pick, not a squash, so that branch stays open.
    """
    if fork == base:  # the branch goes on from the base, so nothing of it is there
        return False
    if not (_merge_changes_nothing(root, fork, tip, base) or _same_change(root, fork, tip, base)):
        return False
    stamp = ("--format=%ae %at %s", _UTF_8)
    logs = (run_git(root, "log", *stamp, f"{fork}..{end}", exact=True) for end in (tip, base))
    ours, theirs = ({*(log or "").split("\n")} - {""} for log in logs)
    if not ours or not theirs:  # a commit is there, so git must list it
        deadline.note_git_failure()
        return False
    return not ours & theirs


def _merge_changes_nothing(root: Path, fork: str, tip: str, base: str) -> bool:
    """True when the branch changes something and the base has all of it."""
    # With four arguments a git before 2.38 prints its usage. With three it ends with an error.
    merged = run_git(root, "merge-tree", "--write-tree", "--no-messages", base, tip)
    if not merged:
        return False
    trees = run_git(root, "rev-parse", *(f"{commit}^{{tree}}" for commit in (base, tip, fork)))
    both, three = _ids(merged.split("\n")[0], 1, base), _ids(trees, 3, base)
    return bool(both and three) and both[0] == three[0] and three[1] != three[2]


# The whole change, whatever the settings of the repo: each file, its own bytes and full ids.
_ALL_FILES = "--ignore-submodules=none"
_PATCH = (
    *("--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "--submodule=short"),
    *("--src-prefix=a/", "--dst-prefix=b/", _ALL_FILES),
)
_SAID = ("old mode ", "new mode ", "new file mode ", "deleted file mode ", "rename ", "copy ")


def _parts(patch: str | None) -> list[str]:
    """The part of each file in a patch."""
    return f"\n{patch or ''}".split("\ndiff --git ")[1:]


def _has_lines(part: str) -> bool:
    return "\n@@ " in part


class _Change(NamedTuple):
    """What the part of one file in a patch says. Context and line numbers move when the base
    moves, so they are not here."""

    lines: list[str]  # the name, and each added and removed line; empty when there is no such line
    rest: list[str]  # the name, the mode, a rename, and with no line the id of the new content


def _change(part: str) -> _Change:
    head, _, hunks = part.partition("\n@@ ")
    name, *more = head.split("\n")
    rest = [name, *(line for line in more if line.startswith(_SAID))]
    if not hunks:
        ids = (line.split()[1] for line in more if line.startswith("index "))
        return _Change([], rest + [both.partition("..")[2] for both in ids])
    lines, changed = [name], False
    for line in hunks.split("\n")[1:]:
        # "\\ No newline at end of file" belongs to the line above it.
        changed = line[:1] in ("+", "-") or (changed and line[:1] == "\\")
        if changed:
            lines.append(line)
    return _Change(lines, rest)


def _lines(changes: list[_Change]) -> list[list[str]]:
    return [change.lines for change in changes if change.lines]


def _same_change(root: Path, fork: str, tip: str, base: str) -> bool:
    """True when one recent commit of the base makes the whole change of the branch (`_change`).

    A patch is long, and the names of its files are short. So git shows the patches only of the
    commits that touch each file of the branch.
    """
    files = git_names(run_git(root, "diff", "--name-only", "-z", _ALL_FILES, fork, tip))
    if not files:
        return False
    names = ("--full-diff", "--name-only", "--no-renames", "--no-follow", "--no-show-signature")
    form = (_ALL_FILES, _UTF_8, "--format=%x00%x00%H", "-z", f"-{_SAME_CHANGE_CHECKS}")
    recent = (f"{fork}..{base}", "--", *files[:_SAME_CHANGE_FILES])
    log = run_git(root, "log", *names, *form, *recent) or ""
    steps = (step.strip("\0").partition("\0\n") for step in log.split("\0\0") if step)
    touched = {commit: set(names.split("\0")) for commit, _, names in steps}
    if not touched:
        return False

    # Git can show a rename under one name only. So a file decides here only when it shows a line.
    exactly = functools.partial(run_git, root, exact=True)
    left_out = [{*files} - there for there in touched.values()]
    if all(left_out):  # a look at a few files can do, and the whole patch can be long
        few = sorted({min(missing) for missing in left_out})
        only = ("--diff-filter=M", fork, tip, "--", *few)  # a new file can be a rename
        parts = _parts(exactly("--literal-pathspecs", "diff", *_PATCH, *only))
        if len(parts) == len(few) and all(map(_has_lines, parts)):
            return False
    parts = _parts(exactly("diff", *_PATCH, fork, tip))
    lined, aligned = set(), len(parts) == len(files)
    if aligned:  # git shows one part for each file, in order
        lined = {file for file, part in zip(files, parts, strict=True) if _has_lines(part)}
    commits = [commit for commit, there in touched.items() if lined <= there]
    if not any(map(_has_lines, parts)) or not commits:
        return False
    want = [_change(part) for part in parts]
    form = (_UTF_8, "--format=%x00%H", "--no-walk")
    log = exactly("log", "-p", *_PATCH, *form, *commits) or ""
    # A line can hold a NUL too.
    steps = re.split("^\0([0-9a-f]{40,64})$", log, flags=re.MULTILINE)[1:]
    for commit, step in zip(steps[::2], steps[1::2], strict=True):
        found = [_change(part) for part in _parts(step)]
        if _lines(found) != _lines(want):
            continue
        if found == want:
            return True
        # The lines are the same. Each other file must be the same too in this commit.
        seen = {f for f, one in zip(files, want, strict=True) if one in found} if aligned else set()
        if _same_files(root, fork, tip, commit, touched[commit], seen):
            return True
    return False


def _same_files(root: Path, fork: str, tip: str, commit: str, more: set[str], seen: set) -> bool:
    """True when each file of the branch, and each file of `more`, is the same in `commit` and in
    the branch: its content, its mode, or that it is gone. The files in `seen` need no look."""
    ask = ("diff", "--name-only", "-z", "--no-renames", _ALL_FILES)
    ours, other = (run_git(root, *ask, *pair) for pair in ((fork, tip), (tip, commit)))
    if ours is None or other is None:
        return False
    return not (({*git_names(ours)} | more) - seen) & {*git_names(other)}
