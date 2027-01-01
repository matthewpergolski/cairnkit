"""`memory check`: report every problem in the memory and its links."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from cairnkit import (
    cards,
    enforcement,
    githook,
    instruction_files,
    landed,
    migrate_refs,
    native,
    plainfile,
    presets,
    refresh,
)
from cairnkit.clock import now
from cairnkit.config import config_problems, secrets_in_config
from cairnkit.deadline import git_cuts
from cairnkit.ignore import keep_out_of_git
from cairnkit.init import ensure_all_linked
from cairnkit.memory import Memory, MemoryMissing, MemoryTracked, listed
from cairnkit.migrate_refs import OLD_SUFFIX
from cairnkit.paths import (
    ENV_DIR,
    LINK_NAME,
    PATH_FILE,
    Project,
    beside_line,
    lost_memory,
    lost_note,
    merged_checker,
    no_memory_folder,
    owner_line,
    resolve_memory_dir,
    run_git,
    source_words,
    tracked_pointers,
)
from cairnkit.reading import note_files
from cairnkit.schema import validate_record
from cairnkit.secretscan import (
    find_in_record,
    find_secrets,
    mask,
    only_plain_words,
    real_secrets,
    strings_of,
)
from cairnkit.selection import RULE_WORD_LIMIT, clean, clean_path, name, shell_word
from cairnkit.state import effective_status
from cairnkit.store import Located, fact_files, read_located, repaired_lines


def _repair_cmd(memdir) -> str:
    """The command that links a checkout to memdir. Never bare init when memory exists."""
    if memdir.is_dir():
        return f"`memory init --path {shell_word(memdir)}`"
    return "`memory init`"


def check_links(project: Project, memdir) -> list[str]:
    errors = []
    repair = _repair_cmd(memdir)
    for checkout in project.checkouts:
        link = checkout / LINK_NAME
        if link.is_symlink():
            if not link.exists():
                errors.append(f"{clean_path(link)}: broken link; run {repair} to relink it")
            elif link.resolve() != memdir.resolve():
                errors.append(
                    f"{clean_path(link)}: points to {clean_path(link.resolve())}, "
                    f"not {clean_path(memdir)}; "
                    f"run {repair} to relink it"
                )
        elif link.is_dir():
            errors.append(
                f"{clean_path(link)}: a real folder, not a link; move its files to "
                f"{clean_path(memdir / 'notes')}/, "
                f"remove the folder, then run {repair}"
            )
        elif link.exists():
            errors.append(
                f"{clean_path(link)}: a file, not a link; move it away, then run {repair}"
            )
        else:
            errors.append(f"{clean_path(link)}: missing; run {repair} from {clean_path(checkout)}")
    return errors


REPAIR = "; run `memory repair`"
TODO_LABEL = "to do: "
# The kind that a to-do line had where it came from. Beside the count it would contradict it.
TODO_KIND = re.compile(r"^(memory|note|warning): ")
MAX_OLD_FILES = 500
MAX_OLD_BYTES = 256 * 1024
# What a list item adds to a line. A worklist row holds the line without it.
LINE_MARKS = re.compile(r"^[\s>*#-]+")


@dataclass
class RecordIndex:
    """What a check of one record needs to know about the others."""

    fact_ids: Counter
    known: set
    kinds: dict

    @classmethod
    def of(cls, located: list[Located]) -> RecordIndex:
        facts = [i.record for i in located if i.record.get("type") == "fact"]
        tombstones = {i.record.get("id") for i in located if i.record.get("type") == "tombstone"}
        ids = Counter(f.get("id") for f in facts)
        return cls(ids, set(ids) | tombstones, {f.get("id"): f.get("kind") for f in facts})


def record_problems(item: Located, index: RecordIndex) -> list[str]:
    """What is wrong with one record, apart from a secret. `memory repair` can settle these."""
    rec = item.record
    problems = [item.mended] if item.mended else []
    problems += validate_record(rec)
    kind = rec.get("type")
    if kind == "fact" and index.fact_ids[rec.get("id")] > 1:
        problems.append(f"duplicate id {rec.get('id')}")
    if kind == "change" and rec.get("id") not in index.known:
        problems.append(f"change names an unknown fact {rec.get('id')}")
    target = rec.get("superseded_by")
    if target and target not in index.known:
        problems.append(f"superseded_by {target} is not a known fact")
    for link in (rec.get("links") or []) + (rec.get("add_links") or []):
        if isinstance(link, dict) and link.get("id") not in index.known:
            problems.append(f"link to unknown fact {link.get('id')}")
    if kind == "change" and rec.get("enforced_by") and index.kinds.get(rec.get("id")) != "rule":
        problems.append("enforced_by is only for kind 'rule'")
    return problems


def writer_differs(item: Located) -> str | None:
    writer = item.record.get("writer")
    if writer and writer != item.path.stem and item.record.get("type") != "tombstone":
        return f"writer {writer!r} differs from the file name"
    return None


def check_records(memory: Memory) -> tuple[list[str], list[str]]:
    located, _ = read_located(fact_files(memory.dir))
    errors = [line if ": cannot read: " in line else line + REPAIR for line in memory.errors]
    errors += [end.problem for end in memory.lost_ends]
    config_errors, warnings = config_problems(memory.dir)
    errors += [line + REPAIR for line in config_errors]
    errors += [line + REPAIR for line in secrets_in_config(memory.dir, memory.env)]
    warnings = [line + REPAIR for line in warnings]
    done = repaired_lines(memory.dir, located)
    index = RecordIndex.of(located)
    for item in located:
        rec, where = item.record, f"{item.path.name}:{item.line}"
        settled = (item.path.name, item.sha) in done
        problems = [] if settled else [p + REPAIR for p in record_problems(item, index)]
        rec_id = rec.get("id")
        found = find_in_record(rec, memory.env)
        # A fact has its own line below, once. These records reach no reader or state.
        if found and rec_id and rec_id not in memory.masked and not find_secrets(rec_id):
            problems.append(
                f"{rec_id} looks like a secret ({', '.join(found)}). It stays on disk until "
                f"purged. Run `memory purge {rec_id} --reason secret --yes`."
            )
        differs = writer_differs(item)
        if differs and not settled:
            warnings.append(f"{where}: {differs}{REPAIR}")
        errors += [f"{where}: {problem}" for problem in problems]
    errors += [
        memory.secret_problem(fact_id)
        for fact_id in sorted(memory.masked)
        if not memory.only_plain(fact_id)
    ]
    errors += [memory.secret_line_problem(line) for line in memory.secret_lines]
    for state in sorted(memory.states.values(), key=lambda s: s["id"]):
        held = state.get("held_by")
        if state.get("status") == "promoted" and held and not _path_known(memory.project, held):
            errors.append(
                f"{state['id']}: held_by {held} does not exist; run "
                f'`memory change {state["id"]} --status active --reason "..."` to load the '
                f"fact again, or `memory change {state['id']} --status promoted --held-by "
                f'PATH --reason "..."` to name the file that holds it now'
            )
    # A problem can quote a stored value: `kind 'ghp_...' is not one of ...`.
    return [mask(line, memory.env) for line in errors], [
        mask(line, memory.env) for line in warnings
    ]


def _path_known(project: Project, path: str) -> bool:
    """True when the path exists in any checkout, or in the history of any branch."""
    if any(os.path.exists(checkout / path) for checkout in (project.root, *project.checkouts)):
        return True
    found = run_git(project.root, "log", "--all", "-1", "--format=%h", "--", path, timeout=2.0)
    return found is None or bool(found)  # git cannot say: a slow git is not a problem to report


def _old_copy_files(project: Project) -> list[Path]:
    """The files that a migration moved aside. Each one is text that no read can mask."""
    root = project.main_root
    found: list[Path] = []
    for folder in sorted(root.parent.glob(f"{glob.escape(root.name)}{OLD_SUFFIX}*")):
        for dirpath, _, names in os.walk(folder):
            found += [Path(dirpath) / name for name in sorted(names)]
    return [path for path in found[:MAX_OLD_FILES] if _small(path)]


def _small(path: Path) -> bool:
    try:
        return path.stat().st_size <= MAX_OLD_BYTES
    except OSError:
        return False


def history_note(memory: Memory) -> str | None:
    """Git history can hold what was committed. The tool cannot mask it and does not rewrite it."""
    root = memory.project.root
    log = run_git(root, "log", "--all", "-p", "--format=commit %h", "--", LINK_NAME, timeout=2.0)
    commit = None
    for line in (log or "").splitlines():
        if line.startswith("commit "):
            commit = line.split()[1]
        elif line.startswith("+") and not line.startswith("+++"):
            found = real_secrets(line[1:], memory.env)
            if found:
                return (
                    f"note: git history still holds a value that looks secret in {LINK_NAME}/ "
                    f"(commit {commit}: {', '.join(found)}). This tool does not rewrite history. "
                    "If the value is real, change it where it is used."
                )
    return None


@dataclass
class NoteCatch:
    """One distinct line that looks secret. The first place is the one that the agent can edit."""

    key: str
    names: list[str]
    plain: bool
    places: list[str] = field(default_factory=list)
    paths: list[Path] = field(default_factory=list)

    @property
    def problem(self) -> str:
        heading = f"{self.places[0]}: looks like a secret ({', '.join(self.names)})."
        same = f" The same line is in {', '.join(self.places[1:])}." if self.places[1:] else ""
        if self.names == ["assigned secret"] and self.places[0].startswith("notes/"):
            advice = (
                "If it is a secret, change it where it was issued and remove it from this note. "
                "If it only describes a setting, put the name alone on one line and the "
                "sentence on the next."
            )
        else:
            advice = (
                "If it is a false catch, the line can stay, but `--strict` still fails. "
                "If the value is real, change it where it is used, then replace the value "
                "in this file."
            )
        return f"{heading} {advice}{same}"

    def written_since(self, moment: float) -> bool:
        return any(path.stat().st_mtime >= moment for path in self.paths if path.exists())


def _lines_of(path: Path) -> Iterator[tuple[int, str]]:
    """The text of a file by line. A worklist row gives its strings, not its JSON punctuation."""
    try:
        # A `.bad` copy is a file that was not UTF-8, so its other text still counts.
        errors = "replace" if ".bad" in path.suffixes else "strict"
        lines = plainfile.read_text(path, encoding="utf-8", errors=errors).splitlines()
    except (OSError, UnicodeDecodeError):
        return
    for number, line in enumerate(lines, start=1):
        try:
            row = json.loads(line) if path.suffix == ".jsonl" else None
        except ValueError:
            row = None
        if isinstance(row, dict):
            yield from ((number, text) for text in strings_of(row))
        else:
            yield number, line


def note_catches(memory: Memory) -> list[NoteCatch]:
    """Each distinct line that looks secret, at the note first and then at its copies.

    A worklist row can join a note line and the line under it, so a row matches by what it holds.
    """
    folder, parent = memory.dir, memory.project.main_root.parent
    sources = [
        *((path, folder) for path in note_files(folder / "notes")),
        *((path, folder) for path in note_files(folder / "branches")),
        *((path, folder) for path in note_files(folder / "docs" / "stories")),
        *((path, parent) for path in _old_copy_files(memory.project)),
        *((path, folder) for path in sorted((folder / "proposals").glob("*.*"))),
    ]
    catches: list[NoteCatch] = []
    for path, base in sources:
        for number, line in _lines_of(path):
            found = find_secrets(line, memory.env)
            if not found:
                continue
            key = LINE_MARKS.sub("", " ".join(line.split()))
            in_row = path.suffix == ".jsonl"
            same = next((c for c in catches if c.key == key or (in_row and c.key in key)), None)
            if not same:
                same = NoteCatch(key, found, only_plain_words(line, memory.env))
                catches.append(same)
            same.places.append(f"{path.relative_to(base).as_posix()}:{number}")
            same.paths.append(path)
    return catches


DUPLICATES_DOC = (
    "https://github.com/matthewpergolski/cairnkit/blob/main/docs/layering.md#if-you-have-duplicates"
)


def duplicate_rules(memory: Memory) -> list[str]:
    """Warnings for active rules that an instruction file already says, word for word."""
    found = instruction_files.items(memory.project.root)
    if not found:
        return []
    moment, is_merged = now(), merged_checker(memory.project.root)
    warnings = []
    for state in sorted(memory.states.values(), key=lambda s: s.get("learned_at", "")):
        if state.get("kind") != "rule":
            continue
        if effective_status(state, moment, is_merged)[0] != "active":
            continue
        item = instruction_files.home(found, str(state.get("text", "")))
        if item:
            warnings.append(
                f"{item.file}:{item.line}: repeats rule fact {state['id']}; keep one copy "
                f"(see {DUPLICATES_DOC})"
            )
    return warnings


def false_enforcement(memory: Memory, state: githook.HookState) -> list[str]:
    """Warnings for active rules that name a check that is not there."""
    moment, is_merged = now(), merged_checker(memory.project.root)
    # The hidden-hook warning already explains a git hook that does not run, and it must not
    # fail --strict.
    hidden = state.dead or state.hidden
    return [
        f"rule {state['id']}: enforced_by {state['enforced_by']}: no such check here. Add the "
        f"check, or run `memory change {state['id']} --no-enforced-by --reason WHY`"
        for state in sorted(memory.states.values(), key=lambda s: s.get("learned_at", ""))
        if state.get("kind") == "rule"
        and effective_status(state, moment, is_merged)[0] == "active"
        and enforcement.is_false(memory.project, state)
        and not (hidden and state["enforced_by"].startswith("githook:"))
    ]


def unsure_enforcement(memory: Memory) -> list[str]:
    """Notes for active rules that name a test which may come from elsewhere. They fail nothing."""
    return [
        f"note: rule {state['id']}: could not confirm {state['enforced_by']}. The test can "
        "come from a parent class, an import or other code, or the file cannot be parsed. The load "
        "lists the rule as advisory. If the test is gone, run "
        f"`memory change {state['id']} --no-enforced-by --reason WHY`."
        for state in sorted(active_rules(memory), key=lambda s: s.get("learned_at", ""))
        if enforcement.is_unsure(memory.project, state)
    ]


def advisory_rules(memory: Memory) -> list[str]:
    """Active rules that no check enforces: they are prose only."""
    moment, is_merged = now(), merged_checker(memory.project.root)
    lines = []
    for state in sorted(memory.states.values(), key=lambda s: s.get("learned_at", "")):
        if state.get("kind") != "rule":
            continue
        if (
            state.get("enforced_by")
            and not enforcement.is_false(memory.project, state)
            and not enforcement.is_unsure(memory.project, state)
        ):
            continue
        if effective_status(state, moment, is_merged)[0] == "active":
            lines.append(clean(f"- [{state['id']}] {state.get('text', '')}"))
    return lines


# Rules are loaded in full in every session. Above this many words, a rule set
# costs a lot of context: merge rules, or end the ones that no longer apply.
RULE_WORD_CAP = 500


def active_rules(memory: Memory) -> list[dict]:
    moment, is_merged = now(), merged_checker(memory.project.root)
    return [
        state
        for state in memory.states.values()
        if state.get("kind") == "rule" and effective_status(state, moment, is_merged)[0] == "active"
    ]


def preset_note(project: Project, memdir) -> str:
    """One line when a preset in use has rules that the memory lacks. It adds nothing."""
    try:
        used, missing = presets.available(project, memdir)
    except Exception:
        return ""
    if not missing:
        return ""
    names = ", ".join(item.rule.key for item in missing)
    return f"note: new preset rules available: {names}; run `memory preset add {' '.join(used)}`"


def print_advisory(memory: Memory) -> None:
    lines = advisory_rules(memory)
    print(f"{len(lines)} advisory rule(s): no check fails when one is broken.")
    for line in lines:
        print(line)
    if lines:
        print("To enforce one: add a check, then `memory change ID --enforced-by TYPE:VALUE`.")


def _bad_path_file(project: Project) -> list[str]:
    """A path file that is not text is ignored, so the memory can be a different one."""
    try:
        plainfile.read_text(project.home / PATH_FILE)
    except OSError:
        return []
    except UnicodeDecodeError:
        return [f"{PATH_FILE} is not text, so it is ignored. Fix it: memory init --path FOLDER"]
    return []


@dataclass
class Health:
    """The one answer about a memory. Status, check, load and stop read it.

    `errors` fail `memory check`. `warnings` fail `--strict`. `todo` is work outside the facts. It
    fails no check, because it must not stop a commit, and an `ok` beside it would be false.
    """

    memdir: Path | None = None
    source: str = ""
    memory: Memory | None = None
    missing: str | None = None
    gone: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    todo: list[str] = field(default_factory=list)
    # Notes on a state that only the owner can end. No agent can end one, so it is no to-do: a
    # to-do that came back in each session taught agents to skip the to-dos.
    owner_only: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    # The warnings that come from a line in a note. A stop must know which file holds each one.
    note_catches: list[NoteCatch] = field(default_factory=list)
    # Note lines with one plain word behind a secret label. Most are no secret.
    plain_words: list[NoteCatch] = field(default_factory=list)

    def shown_info(self) -> list[str]:
        """The notes for a person or an agent who reads the check. A plain-word line shows once:
        in a real project the same false catch came back on each check, and a line that never
        ends teaches an agent to skip it."""
        fresh = _untold(self.memdir, self.plain_words) if self.memdir else self.plain_words
        return [*plain_word_note(fresh), *self.owner_only, *self.info]

    def answer(self, strict: bool = False) -> str:
        if self.missing:
            return f"memory: not loaded: {self.missing}"
        errors = len(self.errors) + (len(self.warnings) if strict else 0)
        warnings = 0 if strict else len(self.warnings)
        counts = [
            f"{count} {label}"
            for count, label in (
                (errors, "error(s)"),
                (warnings, "warning(s)"),
                (len(self.todo), "to do"),
            )
            if count
        ]
        if counts:
            shown, source = clean_path(self.memdir), source_words(self.source)
            return f"memory check: {', '.join(counts)} in {shown} (folder from {source})"
        files = len(fact_files(self.memdir))
        return f"memory check: ok ({files} fact file(s) in {clean_path(self.memdir)})"

    def todo_lines(self) -> list[str]:
        """Each to-do on its own line, with the label that the count in `answer` uses."""
        return [TODO_LABEL + TODO_KIND.sub("", line) for line in self.todo]

    @property
    def is_ok(self) -> bool:
        return not (self.missing or self.errors or self.warnings or self.todo)

    def details(self, strict: bool = False) -> list[str]:
        return [
            *(f"warning: {line}" for line in ([] if strict else self.warnings)),
            *(f"error: {line}" for line in (self.warnings if strict else []) + self.errors),
        ]

    def exit_code(self, strict: bool = False) -> int:
        if self.missing:
            return 1 if self.gone else 0
        return 1 if self.errors or (strict and self.warnings) else 0


PLAIN_TOLD = ".plain-words-told"


def _untold(memdir: Path, catches: list[NoteCatch]) -> list[NoteCatch]:
    """The catches that no check has shown yet. Marks them as shown. On any error, all of them."""
    path = memdir / PLAIN_TOLD
    keys = {hashlib.sha256(catch.key.encode()).hexdigest()[:16]: catch for catch in catches}
    try:
        told = set(json.loads(plainfile.read_text(path, encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        told = set()
    fresh = [catch for key, catch in keys.items() if key not in told]
    if fresh:
        try:
            temp = plainfile.inside(memdir, path.with_name(f"{PLAIN_TOLD}.{os.getpid()}.tmp"))
            plainfile.write_text(temp, json.dumps(sorted(told | set(keys))), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            return catches
    return fresh


OWNER_TOLD = ".owner-notes-told"


def untold_owner_notes(memdir: Path, lines: list[str], session: str | None) -> list[str]:
    """The owner notes for a load: each one until a session saw it, then in that session only,
    whose load can take several passes. When the record cannot be written, none, because the
    note would show in each session. `memory check` and `memory status` show each note always."""
    if not lines:
        return []
    session = session or f"load-{os.getpid()}"
    path = memdir / OWNER_TOLD
    keys = {hashlib.sha256(line.encode()).hexdigest()[:16]: line for line in lines}
    try:
        told = json.loads(plainfile.read_text(path, encoding="utf-8"))
        told = told if isinstance(told, dict) else {}
    except (OSError, ValueError):
        told = {}
    fresh = {key: session for key in keys if key not in told}
    told |= fresh
    if fresh:
        try:
            temp = plainfile.inside(memdir, path.with_name(f"{OWNER_TOLD}.{os.getpid()}.tmp"))
            plainfile.write_text(temp, json.dumps(told), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            return []
    return [line for key, line in keys.items() if told[key] == session]


def plain_word_note(catches: list[NoteCatch]) -> list[str]:
    if not catches:
        return []
    places = [f"{catch.places[0]} ({', '.join(catch.names)})" for catch in catches]
    return [
        f"note: {len(catches)} note line(s) hold one plain word that a secret label or a `.env` "
        f"file names: {listed(places)}. Most often this is no secret. If one is real, change it "
        "where it is used, then replace the value in the note."
    ]


def _hook_lines(state: githook.HookState, health: Health) -> None:
    if state.dead:
        health.errors.append(state.line)
    elif state.line.startswith("git hooks: on"):
        health.info.append(state.line)
    elif state.line.startswith("note: "):
        health.owner_only.append(state.line)
    elif state.line:
        health.todo.append(state.line)


ALL_RULES = "`memory load --budget 0` lists all."


def _rule_ids(rules: list[dict], longest: bool = False) -> str:
    def size(state: dict) -> int:
        return -len(str(state.get("text", "")).split()) if longest else 0

    return listed([name(state["id"]) for state in sorted(rules, key=lambda s: (size(s), s["id"]))])


def board_problems(memory: Memory, all_cards: bool = False) -> list[str]:
    """Each file in the board folder that is no card. The board and the load leave it out. A hook
    reads only the open cards, so its cost does not grow with the done ones; `all_cards` reads
    `board/done/` too."""
    linked = next(
        (
            place
            for place in (cards.folder(memory), cards.done_folder(memory))
            if os.path.lexists(place) and plainfile.through_link(memory.dir, place)
        ),
        None,
    )
    if linked is not None:
        where = clean_path(linked.relative_to(memory.dir))
        return [
            f"{where} is a link, or under a link, in the memory folder. The tool reads and writes "
            "no card through a link, so the board and the load show no card and `memory card` "
            "refuses each write. To keep the memory on another disk, move the whole memory "
            "folder and point `memory init --path` or MEMORY_DIR at it."
        ]
    found = cards.scan_all(memory) if all_cards else cards.scan(memory)
    return [
        f"{cards.FOLDER}/{clean_path(file)}: no card that the tool can read ({why}). The board "
        "and the load skip it, and nothing needs it. If it held work that is still open, add "
        "that work again with `memory card add`."
        for file, why in found.bad
    ]


def _read_health(
    project: Project, flag: str | None, compare: refresh.Compare, all_cards: bool = False
) -> Health:
    memdir, source = resolve_memory_dir(project, flag)
    health = Health(memdir, source, linked=ensure_all_linked(project, flag))
    health.warnings += _bad_path_file(project)
    health.owner_only += [
        f"note: git tracks {clean_path(path)}, so the tool does not use it to find the memory. "
        "A file that git tracks comes with the repo, not from you. Only the owner can end this, "
        f"with a commit that removes it from git. `git log -- {path.name}` shows who added it."
        for path in tracked_pointers(project)
    ]
    has_facts = (memdir / "facts").is_dir()
    if not has_facts and source not in ("flag", ENV_DIR):
        lost = lost_memory(project)
        if lost:
            health.missing, health.gone = lost_note(lost), bool(lost.gone)
            return health
    if not memdir.is_dir() and not any((c / LINK_NAME).is_symlink() for c in project.checkouts):
        health.missing = no_memory_folder(memdir, source)
        return health
    health.errors += check_links(project, memdir)
    if not has_facts:
        health.errors.append(f"{clean_path(memdir)}: no facts/ folder; run `memory init`")
        return health
    health.errors += keep_out_of_git(project, memdir)
    memory = health.memory = Memory.open(project, flag)
    record_errors, warnings = check_records(memory)
    health.errors += record_errors
    cuts = git_cuts()
    hooks = githook.hook_state(project)
    hook_cut = git_cuts() != cuts
    health.warnings += warnings + duplicate_rules(memory) + false_enforcement(memory, hooks)
    health.info += unsure_enforcement(memory)
    health.warnings += board_problems(memory, all_cards)
    catches = note_catches(memory)
    health.note_catches = [catch for catch in catches if not catch.plain]
    health.warnings += [catch.problem for catch in health.note_catches]
    health.plain_words = [catch for catch in catches if catch.plain]
    # The load tells the agent that a plain word can stay, so --strict must not fail on it.
    health.info += [
        f"note: {memory.secret_problem(fact_id)}"
        for fact_id in sorted(memory.masked)
        if memory.only_plain(fact_id)
    ]
    health.info += list(filter(None, (history_note(memory), native.secret_note(memory))))
    health.info += list(filter(None, (owner_line(project, memdir), beside_line(project, memdir))))
    rules = active_rules(memory)
    one_time = [state for state in rules if landed.one_time(state)]
    lasting = [state for state in rules if state not in one_time]
    words = sum(len(str(state.get("text", "")).split()) for state in lasting)
    more = sum(len(str(state.get("text", "")).split()) for state in one_time)
    if words > RULE_WORD_CAP:
        health.todo.append(
            f"note: {len(lasting)} active rule(s) hold {words} words; every session loads up to "
            f"{RULE_WORD_LIMIT} words of them. Above {RULE_WORD_CAP} words, merge rules or end "
            f"the ones that do not apply. The longest: {_rule_ids(lasting, longest=True)}. "
            f"{ALL_RULES}"
        )
    if one_time and words + more > RULE_WORD_CAP:
        health.todo.append(
            f"note: {len(one_time)} rule(s) that may be for one piece of work hold {more} more "
            f"words: {_rule_ids(one_time)}. They count toward the {RULE_WORD_LIMIT} words of "
            "rules that a session loads, and the load holds them back first. End each one whose "
            f"work is done. {ALL_RULES}"
        )
    if words + more > RULE_WORD_CAP:
        health.info += list(filter(None, [landed.stale_line(memory, rules)]))
    stray = migrate_refs.stray_files(memdir)
    open_work = (migrate_refs.pending_line(memdir), migrate_refs.stray_line(stray))
    health.todo += [line for line in open_work if line]
    health.info += migrate_refs.stray_notes(stray)
    _hook_lines(hooks, health)
    # For a hook that it can fix, repo_line says only what the hook state already said.
    repo = (
        refresh.gone_python_line(project)
        if hooks.fixable
        else refresh.repo_line(project, flag, compare, hook_cut=hook_cut)
    )
    if repo:
        health.todo.append(repo)
    changed = refresh.changed_line(project)
    if changed:
        health.todo.append(changed)
    note = preset_note(project, memdir)
    if note:
        health.info.append(note)
    return health


def read_health(
    project: Project,
    flag: str | None = None,
    compare: refresh.Compare = False,
    all_cards: bool = False,
) -> Health:
    """Compute the answer once. A command never fails on the way to saying what is wrong.

    `compare` reads the repo files to find out if another build of this version writes them
    differently. A hook that runs on each turn leaves it off. `all_cards` also reads the done
    and dropped cards, for `memory check`.
    """
    try:
        return _read_health(project, flag, compare, all_cards)
    except MemoryTracked as exc:
        return Health(missing=str(exc), gone=True)
    except MemoryMissing as exc:
        return Health(missing=str(exc))
    except Exception as exc:
        return Health(missing=f"unexpected error: {exc}", gone=True)


def run_check(
    project: Project,
    flag: str | None,
    strict: bool = False,
    advisory: bool = False,
) -> int:
    health = read_health(project, flag, compare=True, all_cards=True)
    for line in health.linked:
        print(line)
    if advisory and health.memory:
        print_advisory(health.memory)
    for line in health.details(strict):
        print(line)
    print(health.answer(strict))
    for line in health.todo_lines() + health.shown_info():
        print(line)
    return health.exit_code(strict)
