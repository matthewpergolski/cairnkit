"""The tool version that last wrote a repo's files, and `memory init --refresh`.

memory writes some files into a repo: the rules block, the agent hooks and the
git hooks. It records its version in the memory folder when it writes them.
`memory init --refresh` rewrites the files that hold memory's text, in place.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path
from typing import Literal

from cairnkit import (
    __version__,
    adapters,
    githook,
    install_source,
    instructions,
    markers,
    plainfile,
    rules_target,
)
from cairnkit.clock import now, stamp
from cairnkit.config import load_config
from cairnkit.deadline import build_cuts, command_cuts, git_cuts
from cairnkit.ignore import NO_ANSWER, exclude, tracked_where_it_is
from cairnkit.paths import Project, resolve_memory_dir
from cairnkit.selection import clean_path, shell_word
from cairnkit.skills import cache_dir, is_behind

STAMP = "tool-version.json"
# Untracked block homes only. Tracked CLAUDE.md / AGENTS.md are migrated out, not refreshed.
BLOCK_FILES = (
    "AGENTS.local.md",
    "CLAUDE.local.md",
    ".cursor/rules/cairnkit.mdc",
    ".pi/APPEND_SYSTEM.md",
)
COMMAND = "memory init --refresh"
_HOOK_PYTHON = re.compile(r"""(?:'([^']+)'|([^\s"'`\\]+)) (?:-P )?-m cairnkit hook""")
# A start of the tool with no -P, which earlier builds wrote. It imports from the folder it runs in.
_OPEN_LAUNCH = re.compile(
    r"""(?<!-P )(?:-m cairnkit hook|-c 'import cairnkit')|(?<!"-P", )"-m", "cairnkit", "hook\""""
)
# 0.3.1 builds on the dev channel wrote this line into post-merge. It printed on each merge.
OLD_DOCS_CHECK_MARK = "# cairnkit:docs-check"
COMPARED = "build-compare"
Compare = bool | Literal["local"]
# The compare answers of this process. A load runs read_health once for each pass.
_compared: dict[tuple, bool] = {}


def tool_version() -> str:
    return __version__


def build_commit() -> str | None:
    """The commit of the running build. Two dev builds can share one version number."""
    try:
        return install_source.running_commit()
    except Exception:
        return None


def _origin(version: str | None, recorded: str | None, running: str | None) -> str:
    """Which build wrote the repo files, and which build runs now."""
    from cairnkit.install_source import ref_tag

    this = f"{tool_version()}{ref_tag(running)}"
    if not version:
        return f"come from an older memory; this is {this}"
    if version == tool_version() and not recorded:
        return f"come from an older build of memory {version}; this is {this}"
    if version == tool_version() and recorded == running:
        return f"differ from what memory {this} writes"
    return f"come from memory {version}{ref_tag(recorded)}; this is {this}"


def _memdir(project: Project, flag: str | None) -> Path | None:
    memdir, _ = resolve_memory_dir(project, flag)
    return memdir if (memdir / "facts").is_dir() else None


def read_stamp(memdir: Path) -> dict:
    try:
        data = json.loads(plainfile.read_text(memdir / STAMP, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def not_done(command: str) -> str:
    """What a command that writes repo files says, with exit 1, when `record` returns False.
    Without the git program, another run alone changes nothing."""
    if shutil.which("git") is None:
        return f"Git is not on PATH, and this repo needs it. Install Git, then run {command} again."
    return f"This is not done. Run {command} again when git answers."


def was_cut(project: Project) -> bool:
    """True when git gave no answer in this command, so a step can have left out a file. A plain
    folder needs no git."""
    git, build = command_cuts()
    return bool(project.discovery_cut or (project.is_git and git) or build)


def record(
    project: Project, flag: str | None, blocks: Collection[str] = (), *, build: bool = True
) -> bool:
    """Record this build as the one that wrote the repo files, and `blocks` as files with a rules
    block. Call it once, at the end of a command. Never raises.

    It returns False when git gave no answer in this command. Then a file can be old, and only
    the old build on record makes a later load warn about it, so that stays. `blocks` are noted
    also then, because nothing else finds a file that the person chose. With `build=False` it
    records no build.
    """
    memdir = commit = None
    with contextlib.suppress(Exception):
        memdir = _memdir(project, flag)
        commit = build_commit() if build else None
    answered = not was_cut(project)
    if memdir is not None:
        _write_stamp(memdir, commit, blocks, build and answered)
    return answered


def _write_stamp(memdir: Path, commit: str | None, files: Collection[str], build: bool) -> None:
    """With `build=False`, add only the files and keep the build that is on record."""
    with contextlib.suppress(Exception):
        old = read_stamp(memdir)
        blocks = sorted({*(old.get("blocks") or []), *files})
        data = {"version": tool_version(), "at": stamp(now()), "blocks": blocks}
        if commit:
            data["commit"] = commit
        if not build:
            if not files:
                return
            data = {**old, "blocks": blocks}
        if {**data, "at": None} == {**old, "at": None}:
            return  # nothing new: a second run changes nothing
        path = plainfile.inside(memdir, memdir / STAMP)
        plainfile.write_text(path, json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _holds(path: Path, *marks: str) -> bool:
    try:
        text = plainfile.read_text(path, encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(mark in text for mark in marks)


def _agent_text(path: Path) -> str:
    """What is ours in an agent hook file. Empty when it holds no memory hook."""
    try:
        return adapters.our_text(
            path, plainfile.read_text(path, encoding="utf-8", errors="replace")
        )
    except OSError:
        return ""


def _has_block(path: Path) -> bool:
    """True when a git hook holds a start or an end marker, new or old."""
    return _holds(path, *(mark for pair in githook.PAIRS for mark in pair))


def block_paths(project: Project, memdir: Path) -> list[Path]:
    # Include legacy CLAUDE.md / AGENTS.md so wrote_files still sees old installs.
    rels = sorted(
        set(BLOCK_FILES) | {"CLAUDE.md", "AGENTS.md"} | set(read_stamp(memdir).get("blocks") or [])
    )
    return [checkout / rel for checkout in project.checkouts for rel in rels]


def _agents(project: Project, linked: bool = False) -> dict[str, list[Path]]:
    """For each agent, the checkouts whose hook config already holds memory's hooks.

    A file behind a link counts only with `linked`: the writer skips it, so a check that asks
    for a refresh because of it would ask for ever.
    """
    found = {}
    for name, adapter in adapters.ADAPTERS.items():
        holders = [
            c
            for c in project.checkouts
            if _agent_text(c / adapter.rel) and (linked or not adapters.behind_link(c, adapter.rel))
        ]
        if holders:
            found[name] = holders
    return found


def _hook_text_is_old(project: Project) -> bool:
    """A hook block from this version number that older dev builds wrote differently."""
    folder = githook.hooks_dir(project) if project.is_git else None
    if folder is None:
        return False
    if _holds(folder / "post-merge", OLD_DOCS_CHECK_MARK) or _holds(
        folder / "pre-push", githook.OLD_FIX_MODE
    ):
        return True
    if _has_block(folder / "pre-commit") and not _holds(
        folder / "pre-commit", githook.PYTHON_GONE_MARK
    ):
        return True
    if not githook.guard_installed(project):
        return False
    return not (
        _holds(folder / "commit-msg", githook.IDENTITY_MARK)
        and _holds(folder / "pre-push", githook.PUSH_MARK)
    )


def _local_hooks(project: Project) -> list[str]:
    folder = githook.hooks_dir(project) if project.is_git else None
    if folder is None:
        return []
    names = (
        "pre-commit",
        "post-checkout",
        "pre-push",
        "post-merge",
        "post-commit",
        "commit-msg",
    )
    return [h for h in names if _has_block(folder / h)]


def _leftovers(project: Project, memdir: Path) -> list[str]:
    """What an older memory left, at any version number. The version cannot show these."""
    from cairnkit.legacy import CANDIDATE_FILE

    found = []
    for hook in _local_hooks(project):
        path = githook.hooks_dir(project) / hook
        old = _holds(path, *(mark for pair in githook.PAIRS[1:] for mark in pair))
        if hook == "post-commit" or old:
            found.append(f"an old {hook} block")
    if (memdir / CANDIDATE_FILE).exists():
        found.append("facts that 0.3.1 mined")
    return found


def wrote_files(project: Project, memdir: Path) -> bool:
    return bool(
        any(_holds(p, *(s for s, _ in instructions.PAIRS)) for p in block_paths(project, memdir))
        or _agents(project)
        or _local_hooks(project)
    )


def _hook_texts(project: Project) -> list[str]:
    """The text of each git hook that holds memory's hooks, and our part of each agent file."""
    folder = githook.hooks_dir(project) if project.is_git else None
    hooks = [folder / hook for hook in _local_hooks(project)] if folder else []
    texts = []
    for name, holders in _agents(project).items():
        for path in (checkout / adapters.ADAPTERS[name].rel for checkout in holders):
            text = _agent_text(path)
            for line in adapters.changed_lines(name, path):  # a refresh leaves these as they are
                text = text.replace(line, "")
            texts.append(text)
    for path in hooks:
        with contextlib.suppress(OSError):
            texts.append(plainfile.read_text(path, encoding="utf-8", errors="replace"))
    return texts


def gone_pythons(project: Project, texts: list[str] | None = None) -> list[str]:
    """The absolute Python paths in this repo's hooks that no longer run."""
    texts = _hook_texts(project) if texts is None else texts
    found = {a or b for text in texts for a, b in _HOOK_PYTHON.findall(text)}
    return sorted(p for p in found if p.startswith("/") and not os.access(p, os.X_OK))


def gone_python_line(project: Project, texts: list[str] | None = None) -> str | None:
    gone = gone_pythons(project, texts)
    if not gone:
        return None
    return (
        f"memory: this repo's hooks run {', '.join(gone)}, which is gone, so they do nothing. "
        f"Run `{COMMAND}` now. It rewrites them in place."
    )


def changed_line(project: Project) -> str | None:
    """One line when a hook line that a person changed runs a Python that is gone."""
    found = [
        (path, gone)
        for name, adapter in adapters.ADAPTERS.items()
        for path in (checkout / adapter.rel for checkout in project.checkouts)
        if (gone := gone_pythons(project, adapters.changed_lines(name, path)))
    ]
    if not found:
        return None
    where = "; ".join(f"{path} runs {', '.join(gone)}" for path, gone in found)
    return (
        "memory: a hook line that holds something of the person too runs a Python that is gone, so "
        f"that hook does nothing: {where}. `{COMMAND}` does not change such a line. Tell the "
        f"person to write {sys.executable} there, or to delete the line and run "
        "`memory hooks install`."
    )


INCOMPLETE = "Git did not answer in time. The comparison is incomplete. Run this command again."


def repo_line(
    project: Project, flag: str | None, compare: Compare = False, *, hook_cut: bool = False
) -> str | None:
    """One line when repo files are older than this tool. Never raises.

    With `compare`, files from another build of this version count when this build would write
    them differently. Loads compare the current checkout and shared Git hooks.
    """
    cuts = git_cuts()
    try:
        memdir = _memdir(project, flag)
        if memdir is None:
            return None
        state = githook.hook_state(project)
        if state.fixable:
            return "memory: " + state.line.removeprefix("warning: ")
        texts = _hook_texts(project)
        line = gone_python_line(project, texts)
        if line:
            return line
        written = read_stamp(memdir)
        version, recorded = written.get("version"), written.get("commit")
        recorded = recorded if isinstance(recorded, str) else None
        leftovers = _leftovers(project, memdir)
        if leftovers and (not version or not is_behind(version, tool_version())):
            return (
                f"memory: this repo still holds {' and '.join(leftovers)} from an older memory. "
                f"Run `{COMMAND}` now. It removes them."
            )
        stale_hook = _hook_text_is_old(project) or any(map(_OPEN_LAUNCH.search, texts))
        running = None
        fix = f"Run `{COMMAND}` now. It rewrites them in place."
        if compare is True and (project.discovery_cut or hook_cut or git_cuts() != cuts):
            return INCOMPLETE
        if version:
            current = not is_behind(version, tool_version()) and not stale_hook
            if compare and current and version == tool_version() and recorded:
                before = build_cuts()
                running = build_commit()
                if build_cuts() != before:
                    return INCOMPLETE if compare is True else None
            if current and not (running and recorded != running):
                return None
            if current:
                if compare == "local" and (
                    project.discovery_cut == "root" or hook_cut or git_cuts() != cuts
                ):
                    return None
                try:
                    if not _writes_other_files(project, flag, memdir, recorded, running, compare):
                        return None
                except Exception:
                    if git_cuts() != cuts:
                        return INCOMPLETE if compare is True else None
                    # A refresh fails for the same reason, so the line must not ask for one.
                    fix = (
                        f"The tool could not compare the files. `{COMMAND} --dry-run` shows why. "
                        f"Fix that, then run `{COMMAND}`."
                    )
        elif not wrote_files(project, memdir) and not stale_hook:
            return None
        return (
            "memory: this repo's hooks and rules block "
            f"{_origin(version, recorded, running or build_commit())}. {fix}"
        )
    except Exception:
        return INCOMPLETE if compare is True and git_cuts() != cuts else None


def _ensure_local_block(project: Project, dry_run: bool) -> list[str]:
    """A block that stays in a tracked file still gets its current copy in the local file."""
    path = project.root / rules_target.LOCAL
    if _holds(path, instructions.START):
        return []
    if path.exists() and instructions.planned(path) == "other encoding":
        return [f"skip {instructions.other_encoding_message(path)}"]
    if not dry_run:
        instructions.write_block(path)
        exclude(project, [rules_target.LOCAL])
    return [f"write the rules block to {path}"]


def _end_mined_facts(project: Project, flag: str | None) -> list[str]:
    """A tool with no session-start hook has only this step to end them."""
    from cairnkit import legacy
    from cairnkit.autotidy import LOG_NAME
    from cairnkit.memory import Memory

    with contextlib.suppress(Exception):
        memory = Memory.open(project, flag)
        ended = legacy.clean(memory)
        if ended:
            log = shell_word(f"{memory.where}/{LOG_NAME}")
            return [
                f"end {len(ended)} fact(s) that 0.3.1 mined from commits. "
                f"They stay in the archive. `grep mined {log}` lists each id with its undo "
                "command. `memory show ID` prints one."
            ]
    return []


def _plan(project: Project, flag: str | None, memdir: Path, dry_run: bool):
    """The steps that rewrite the repo files, and the files too broken to rewrite.

    With `dry_run`, it only reads. Raises adapters.BadConfig.
    """
    from cairnkit.hooks_cmd import add_grok_compaction, guard_patterns

    steps: list[str] = []
    broken: list[Path] = []
    migrate_steps, migrate_broken = instructions.migrate_shared_blocks(
        project, dry_run, checkouts=project.checkouts
    )
    steps += migrate_steps
    broken += migrate_broken
    if any(step.startswith("note: tracked") for step in migrate_steps):
        steps += _ensure_local_block(project, dry_run)
    shared_names = {"CLAUDE.md", "AGENTS.md"}
    for path in block_paths(project, memdir):
        if path.name in shared_names:
            continue  # migrated above; never refresh a tracked shared file in place
        result = instructions.replace_block(path, dry_run=True)
        tracked = tracked_where_it_is(path) if result == "updated" else False
        if tracked is None:
            steps.append(f"skip {path}: {NO_ANSWER}. It stays as it is.")
        elif tracked:
            steps.append(
                f"note: {path} is tracked by git and holds an old cairnkit block. The tool does "
                "not change a tracked file."
            )
        elif result == "updated":
            instructions.replace_block(path, dry_run)
            steps.append(f"update the rules block in {path}")
        elif result == "broken":
            broken.append(path)
        elif result == "other encoding":
            steps.append(f"skip {instructions.other_encoding_message(path)}")
    steps += rules_target.loop_steps(project.checkouts)
    for name, holders in _agents(project, linked=True).items():
        steps += adapters.apply(project, name, install=True, dry_run=dry_run, checkouts=holders)
    steps += add_grok_compaction(project, memdir, steps, dry_run)
    patterns = guard_patterns(project, flag)
    bodies = {
        "pre-commit": githook.pre_commit_body(),
        "post-checkout": githook.post_checkout_body(),
        "pre-push": githook.pre_push_body(patterns if githook.guard_installed(project) else None),
        "post-merge": githook.post_merge_body(),
        "commit-msg": githook.guard_body(patterns),
    }
    hooks = _local_hooks(project)
    broken += githook.broken_paths(project, hooks)
    for hook in hooks:
        if githook.is_broken(githook.hooks_dir(project) / hook):
            continue
        if hook == "post-commit":  # 0.3.1 mined commits here. Nothing runs there now.
            steps += githook.uninstall(project, hook, dry_run)
            continue
        steps += githook.install(project, hook, bodies[hook], dry_run)
    return steps, broken


def _is_plain(step: str) -> bool:
    return step.startswith(("skip", "note"))


def _unanswered(steps: list[str]) -> bool:
    """True when git did not answer about a file, so an old block can be there still."""
    return any(NO_ANSWER in step for step in steps)


def _writes_other_files(
    project: Project, flag: str | None, memdir: Path, recorded: str, running: str, compare: Compare
) -> bool:
    """True when this build would rewrite a repo file. It writes no repo file. Raises when the
    compare fails, and keeps no answer then.

    The answer holds until the record, the running build or the guard patterns change, so it is
    kept in the user cache, one small file for each repo. When the cache cannot be read or
    written, it compares.
    """
    config = load_config(memdir)
    patterns = json.dumps([config["guard_patterns"], config["guard_identity_patterns"]])
    key = (str(project.root), str(memdir), recorded, running, patterns, compare)
    if key in _compared:
        return _compared[key]
    path = cache_dir() / COMPARED / f"{hashlib.sha1(key[0].encode()).hexdigest()[:16]}.json"
    with contextlib.suppress(OSError, ValueError, AttributeError):
        data = json.loads(plainfile.read_text(path, encoding="utf-8"))
        if data.get("key") == list(key) and isinstance(data.get("differs"), bool):
            _compared[key] = data["differs"]
            return data["differs"]
    if compare == "local":
        project = replace(project, checkouts=[project.root])
    cuts = git_cuts()
    steps, _ = _plan(project, flag, memdir, dry_run=True)
    if (project.is_git and git_cuts() != cuts) or _unanswered(steps):
        raise RuntimeError(NO_ANSWER)
    differs = _compared[key] = not all(map(_is_plain, steps))
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{os.getpid()}")
        plainfile.write_text(temp, json.dumps({"key": key, "differs": differs}) + "\n", "utf-8")
        os.replace(temp, path)
    return differs


def run_refresh(project: Project, flag: str | None, dry_run: bool) -> int:
    if project.discovery_cut:
        print(not_done(f"`{COMMAND}`"))
        return 1
    memdir = _memdir(project, flag)
    if memdir is None:
        print("error: there is no memory here. Run `memory init` first.", file=sys.stderr)
        return 1
    try:
        steps, broken = _plan(project, flag, memdir, dry_run)
    except adapters.BadConfig as exc:
        print(f"error: {clean_path(exc)}")
        return 1
    if not dry_run:
        steps += _end_mined_facts(project, flag)
    if dry_run:
        print("Dry run: nothing will change.")
    for step in steps:
        print(("would " if dry_run and not _is_plain(step) else "") + step)
    own = githook.own_hooks_line(project)
    if own:
        print(own)
    for path in broken:
        print(markers.broken_message(path, COMMAND))
    build = not (dry_run or broken or _unanswered(steps))
    if not record(project, flag, build=build) or _unanswered(steps):
        print(not_done(f"`{COMMAND}`"))
        return 1
    if broken:
        return 1
    if not steps:
        print("The repo files are current. Nothing to do.")
    return 0
