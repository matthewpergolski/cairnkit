"""One opened memory: the folder, its settings, and its records."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from cairnkit.config import load_config
from cairnkit.envsecrets import EnvValues, read_env_values
from cairnkit.init import is_linked
from cairnkit.paths import (
    LINK_NAME,
    Project,
    lost_memory,
    lost_note,
    memory_tracked_by,
    no_memory_folder,
    resolve_memory_dir,
)
from cairnkit.secretscan import (
    find_in_closed_fields,
    find_in_record,
    find_secrets,
    mask_closed_fields,
    mask_record,
)
from cairnkit.selection import clean_path, shell_word
from cairnkit.state import effective_status, fold
from cairnkit.store import BadLine, encode, fact_files, repaired_lines, scan

SHOWN_IDS = 5
ON_DISK = "Reads mask it, and it stays on disk until purged."
LEAVE_IT = (
    "Leave the fact. The file keeps the true word, the mask is harmless, and nothing more is "
    "needed. A rewrite cannot hold the word."
)


class MemoryMissing(Exception):
    """The memory folder does not exist."""


class MemoryTracked(MemoryMissing):
    """Git tracks files in the memory folder, so anyone who commits to that repo can write them."""


def tracked_line(tree: Path, memdir: Path) -> str:
    rel = memdir.resolve().relative_to(tree).as_posix()
    return (
        f"git in {clean_path(tree)} tracks files in the memory folder {clean_path(memdir)}. "
        "Anyone who commits to that repo can write them, so the tool does not read them. "
        "Check what git holds there, then remove it from the index: "
        f"git -C {shell_word(tree)} rm -r --cached -- {shell_word(rel)}"
    )


@dataclass
class SecretLine:
    """A line that no fact state covers, so only its place in the file can name it."""

    file: str
    line: int
    sha: str
    names: list[str]
    text: str

    @property
    def ref(self) -> str:
        return f"line-{self.sha}"


@dataclass
class LostEnd:
    """A damaged line that can have ended a note that still loads. No repair settles it."""

    line: BadLine
    ids: list[str]  # the notes that still load, and "" for an id that cannot be read

    @property
    def problem(self) -> str:
        line, known = self.line, ", ".join(note for note in self.ids if note)
        if known:
            return (
                f"{line.place}: {line.why}. It may have ended {known}, which still loads. If it "
                f"did, run `memory change {known.replace(',', '')} --status wrong --reason WHY`. "
                'If the note is still true, write it again: `memory add "TEXT" --supersedes ID`.'
            )
        return (
            f"{line.place}: {line.why}. It may have ended a note, and the id cannot be read. Read "
            f"the rest with `memory show {line.ref}`. If it ended a note that still loads, run "
            "`memory change ID --status wrong --reason WHY`. Then remove this line with "
            f"`memory purge {line.ref} --reason WHY --yes`."
        )


def _is_the_end(end: dict, state: dict | None, purged: set[str]) -> bool:
    """No other line ended this note, and none brought it back. An id that holds a value names no
    note, and the ids go to the output and to `repairs.jsonl`."""
    if state is None or find_secrets(end["id"]):
        return False
    if end["type"] == "tombstone":
        return end["id"] not in purged
    changes = [change for change in state["history"] if change.get("status") is not None]
    return bool(changes) and changes[-1] is end


def _replace(fact_id: str) -> str:
    return (
        f'write the same words without the value with `memory add "TEXT" --supersedes '
        f"{fact_id}`, then purge the old record with `memory purge {fact_id} --reason secret "
        "--yes`"
    )


def listed(ids: list[str]) -> str:
    more = f" and {len(ids) - SHOWN_IDS} more" if len(ids) > SHOWN_IDS else ""
    return ", ".join(ids[:SHOWN_IDS]) + more


@dataclass
class Memory:
    project: Project
    dir: Path
    source: str
    config: dict = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    states: dict[str, dict] = field(default_factory=dict)
    # id -> what was found. `states` holds only the masked text, so no reader can print a value.
    masked: dict[str, list[str]] = field(default_factory=dict)
    secret_lines: list[SecretLine] = field(default_factory=list)
    lost_ends: list[LostEnd] = field(default_factory=list)
    bad_lines: list[BadLine] = field(default_factory=list)  # the settled ones too
    # (file name, line hash) of a damaged line -> the ends of notes that only it holds.
    still_ends: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    env: EnvValues = field(default_factory=EnvValues)

    @classmethod
    def open(cls, project: Project, flag: str | None = None) -> Memory:
        memdir, source = resolve_memory_dir(project, flag)
        if not (memdir / "facts").is_dir():
            lost = lost_memory(project)
            if lost:
                raise MemoryMissing(lost_note(lost))
            raise MemoryMissing(no_memory_folder(memdir, source))
        tree = memory_tracked_by(project, memdir)
        if tree is not None:
            raise MemoryTracked(tracked_line(tree, memdir))
        memory = cls(project, memdir, source, load_config(memdir), env=read_env_values(project))
        memory.reload()
        return memory

    def reload(self) -> None:
        located, bad = scan(fact_files(self.dir))
        done = repaired_lines(self.dir, located)
        # In the order of the files: of two changes in one second, the later line counts.
        rows = [(item.path, item.line, [item.record]) for item in located]
        rows += [(item.path, item.line, item.effects) for item in bad]
        self.records = [rec for *_, recs in sorted(rows, key=lambda r: r[:2]) for rec in recs]
        self.secret_lines, self.bad_lines = [], bad
        for item in bad:
            found = find_secrets(item.text, self.env)
            if found:
                self.secret_lines.append(
                    SecretLine(item.path.name, item.line, item.sha, found, item.text)
                )
        for item in located:
            rec = item.record
            found = find_in_closed_fields(rec)
            if rec.get("id") is None:
                found = found or find_in_record(rec, self.env)
            if found:
                text = str(rec.get("text") or rec.get("reason") or encode(rec))
                self.secret_lines.append(
                    SecretLine(item.path.name, item.line, item.sha, found, text)
                )
        self.states, self.masked, self.still_ends = {}, {}, {}
        states = fold(self.records)
        purged = {i.record["id"] for i in located if i.record["type"] == "tombstone"}
        for item in bad:
            ends = [e for e in item.effects if _is_the_end(e, states.get(e["id"]), purged)]
            if ends:
                self.still_ends.setdefault((item.path.name, item.sha), []).extend(ends)
        for fact_id, state in states.items():
            found = find_in_record(state, self.env)
            if found:
                self.masked[fact_id] = found
                state = mask_record(state, self.env)
            if find_in_closed_fields(state):
                state = mask_closed_fields(state)
            self.states[state["id"]] = state
        active = {i for i, s in self.states.items() if effective_status(s)[0] == "active"}
        self.lost_ends, self.errors = [], []
        for item in bad:
            # What no later command ended or replaced.
            still_open = [i for i in dict.fromkeys(item.ended) if not i or i in active]
            if still_open:
                self.lost_ends.append(LostEnd(item, still_open))
            elif not self.settled(item, done):
                ends = dict.fromkeys(self.ended_by(item))
                self.errors.append(item.message + "".join(f"; it still ends {i}" for i in ends))

    def ended_by(self, item: BadLine) -> list[str]:
        """The notes that are ended by this damaged line and by nothing else."""
        return [end["id"] for end in self.still_ends.get((item.path.name, item.sha), [])]

    def settled(self, item: BadLine, done: dict[tuple[str, str], set[str]]) -> bool:
        """A repair settled this line, and it named each note that the line ends."""
        told = done.get((item.path.name, item.sha))
        return told is not None and told.issuperset(self.ended_by(item))

    @property
    def where(self) -> str:
        """How text for an agent names this folder: the link, only when it leads here."""
        return LINK_NAME if is_linked(self.project.root, self.dir) else clean_path(self.dir)

    def writer_file(self, writer: str) -> Path:
        return self.dir / "facts" / f"{writer}.jsonl"

    def fact(self, fact_id: str) -> dict | None:
        state = self.states.get(fact_id)
        if state is None or state.get("status") == "purged":
            return None
        return state

    def only_plain(self, fact_id: str) -> bool:
        return self.env.only_plain(self.masked[fact_id])

    def shaped(self, fact_id: str) -> bool:
        """The fact holds a value with a built-in secret shape, not only a `.env` value."""
        return fact_id in self.masked and self.env.shaped(self.masked[fact_id])

    def secret_problem(self, fact_id: str) -> str:
        """One fact, for `check`, `show` and the stop. No line number, so it stays one notice."""
        state = self.states[fact_id]
        found = ", ".join(self.masked[fact_id])
        purge = f"memory purge {fact_id} --reason secret --yes"
        if state.get("status") != "active":
            return (
                f"{fact_id} is not active and holds a value that looks secret ({found}). {ON_DISK} "
                f"Read the rest with `memory show {fact_id}`, then run `{purge}`."
            )
        if self.only_plain(fact_id):
            return f"{fact_id} holds a word that a `.env` secret also uses ({found}). {LEAVE_IT}"
        return (
            f"{fact_id} holds a value that looks secret ({found}). {ON_DISK} "
            f"To end this, {_replace(fact_id)}. The new text needs no value."
        )

    def secret_line_problem(self, line: SecretLine) -> str:
        found = ", ".join(line.names)
        return (
            f"{line.file}:{line.line} holds a value that looks secret ({found}), and it is not a "
            f"fact that loads. It stays on disk until purged. Read the rest with `memory show "
            f"{line.ref}`, write again what is true, then run "
            f"`memory purge {line.ref} --reason secret --yes`."
        )

    def secret_notes(self) -> list[str]:
        """What `memory load` tells the agent: a few short lines, with no value."""
        active = [i for i in sorted(self.masked) if self.states[i].get("status") == "active"]
        ended = [i for i in sorted(self.masked) if i not in active]
        plain = [i for i in active if self.only_plain(i)]
        shaped = [i for i in active if i not in plain]
        notes = []
        if shaped:
            notes.append(
                f"{listed(shaped)}: holds a value that looks secret, shown as `[secret: ...]`. "
                f"For each ID, {_replace('ID')}. The new text needs no value."
            )
        if plain:
            notes.append(
                f"{listed(plain)}: holds a word that a `.env` secret also uses, shown as "
                f"`[secret: NAME]`. {LEAVE_IT}"
            )
        if ended:
            notes.append(
                f"{listed(ended)}: not active, and holds a value that looks secret. Read the rest "
                "with `memory show ID`, then run `memory purge ID --reason secret --yes`."
            )
        if self.secret_lines:
            refs = [line.ref for line in self.secret_lines]
            notes.append(
                f"{listed(refs)}: a damaged line holds a value that looks secret. Read the rest "
                "with `memory show ID`, write again what is true, then run "
                "`memory purge ID --reason secret --yes`."
            )
        return notes
