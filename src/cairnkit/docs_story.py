"""`memory docs story` and `memory docs save`: behavior stories in the memory folder.

An agent writes a story, a plain-words page about one subject (`docs_subjects`). The tool
checks it against the shape and records the fingerprint in `<memory>/docs/index.json`, which
only the tool writes. Freshness is computed from that record each time, never stored. A story
never loads into a session and never shows in `memory search`.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from cairnkit import plainfile
from cairnkit.clock import now, stamp
from cairnkit.docs_shape import (
    CallSite,
    CodeIndex,
    Route,
    Schedule,
    Shape,
    StateFunc,
    StateGroup,
    Verb,
)
from cairnkit.docs_story_page import PageError, StoryPage, check, read_page, valid_name
from cairnkit.docs_subjects import Kind, Need, NeedKind, Subject, ranked, short_name, subjects
from cairnkit.memory import Memory, MemoryMissing
from cairnkit.paths import Project
from cairnkit.selection import clean, clean_path, shell_word
from cairnkit.store import locked
from cairnkit.writing import fail

DOCS = "docs"
STORIES = "stories"
INDEX = "index.json"
VIEW = "view.html"
VERSION = 1
GLOSSARIES = ("GLOSSARY.md", "glossary.md", "docs/GLOSSARY.md", "docs/glossary.md")
SHOWN = 12  # subjects worth a story that the list shows before it counts the rest


@dataclass(frozen=True)
class Written:
    by: str | None  # "agent:claude", as `memory add` names the author
    at: str
    commit: str | None
    fingerprint: str


@dataclass(frozen=True)
class Record:
    """What the tool wrote in index.json when a story was saved."""

    name: str
    subject: str
    kind: str
    title: str
    written: Written
    cited: tuple[str, ...]
    items: tuple[str, ...]

    def as_json(self) -> dict:
        return {
            "subject": self.subject,
            "kind": self.kind,
            "title": self.title,
            "written": {
                "by": self.written.by,
                "at": self.written.at,
                "commit": self.written.commit,
                "fingerprint": self.written.fingerprint,
            },
            "cited": list(self.cited),
            "items": list(self.items),
        }


@dataclass(frozen=True)
class NoStory:
    pass


@dataclass(frozen=True)
class Current:
    record: Record


@dataclass(frozen=True)
class Moved:
    record: Record
    added: tuple[str, ...]
    removed: tuple[str, ...]
    gaps: tuple[Need, ...]


@dataclass(frozen=True)
class Gap:
    record: Record
    gaps: tuple[Need, ...]


@dataclass(frozen=True)
class Gone:
    record: Record


Freshness = NoStory | Current | Moved | Gap | Gone


def docs_dir(memdir: Path) -> Path:
    return memdir / DOCS


def story_path(memdir: Path, name: str) -> Path:
    return memdir / DOCS / STORIES / f"{name}.md"


def _strings(value: object) -> tuple[str, ...]:
    return tuple(v for v in value if isinstance(v, str)) if isinstance(value, list) else ()


def _record(name: str, raw: object) -> Record | None:
    if not (isinstance(raw, dict) and valid_name(name)):
        return None
    written = raw.get("written")
    if not isinstance(written, dict):
        return None
    texts = [raw.get("subject"), raw.get("kind"), written.get("at"), written.get("fingerprint")]
    if not all(isinstance(text, str) for text in texts):
        return None
    by, commit = written.get("by"), written.get("commit")
    return Record(
        name=name,
        subject=str(raw["subject"]),
        kind=str(raw["kind"]),
        title=str(raw.get("title") or raw["subject"]),
        written=Written(
            by=by if isinstance(by, str) else None,
            at=str(written["at"]),
            commit=commit if isinstance(commit, str) else None,
            fingerprint=str(written["fingerprint"]),
        ),
        cited=_strings(raw.get("cited")),
        items=_strings(raw.get("items")),
    )


def read_index(memdir: Path) -> tuple[dict[str, Record], str | None]:
    """The saved stories, and a problem when index.json cannot be read. It never raises."""
    path = docs_dir(memdir) / INDEX
    if not os.path.lexists(path):
        return {}, None
    try:
        data = json.loads(plainfile.read_text(plainfile.inside(memdir, path), encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, f"{clean_path(path)} cannot be read ({exc}); a save writes it again"
    stories = data.get("stories") if isinstance(data, dict) else None
    found = {}
    for name, raw in (stories or {}).items() if isinstance(stories, dict) else ():
        record = _record(str(name), raw)
        if record is not None:
            found[record.name] = record
    return found, None


def _write_index(memdir: Path, records: dict[str, Record]) -> None:
    folder = plainfile.inside(memdir, docs_dir(memdir))
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "version": VERSION,
        "note": "Written by `memory docs save`. Do not edit; a save writes it again.",
        "stories": {name: records[name].as_json() for name in sorted(records)},
    }
    temp = folder / f".{INDEX}.{os.getpid()}.tmp"
    plainfile.write_text(temp, json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8")
    os.replace(temp, folder / INDEX)


def read_story(memdir: Path, name: str) -> str | None:
    path = story_path(memdir, name)
    try:
        if plainfile.through_link(memdir, path) or not path.is_file():
            return None
        return plainfile.read_text(path, encoding="utf-8", errors="replace")
    except OSError:
        return None


def page_tokens(text: str | None) -> list[str] | None:
    if text is None:
        return None
    try:
        return read_page(text).tokens
    except PageError:
        return None


def freshness(record: Record | None, found: dict[str, Subject], text: str | None) -> Freshness:
    """How a saved story compares with the shape now. A story file that is gone is NoStory.
    The gaps come from the story file as it is now, so an edit after the save shows."""
    if record is None or text is None:
        return NoStory()
    subject = found.get(record.subject)
    if subject is None:
        return Gone(record)
    tokens = page_tokens(text)
    gaps = tuple(subject.gaps(list(record.cited) if tokens is None else tokens))
    if subject.fingerprint != record.written.fingerprint:
        old, new = set(record.items), set(subject.items)
        return Moved(record, tuple(sorted(new - old)), tuple(sorted(old - new)), gaps)
    if gaps:
        return Gap(record, gaps)
    return Current(record)


@dataclass
class Workspace:
    """The project's shape and subjects, and the saved stories, for one command."""

    project: Project
    memdir: Path
    root: Path
    revision: str | None
    shape: Shape
    index: CodeIndex
    subjects: dict[str, Subject]
    records: dict[str, Record]
    index_problem: str | None
    glossary: str | None
    _known: set[str] | None = None

    @classmethod
    def open(cls, project: Project, path: str | None) -> Workspace:
        """Raises MemoryMissing, or ListingFailed when git cannot list the files."""
        from cairnkit.docs_inventory import inventory
        from cairnkit.docs_shape import extract

        memory = Memory.open(project, path)
        root = project.root
        inv = inventory(root)
        shape = extract(root, inv)
        index = CodeIndex(inv, shape)
        records, problem = read_index(memory.dir)
        glossary = next((name for name in GLOSSARIES if (root / name).is_file()), None)
        return cls(
            project=project,
            memdir=memory.dir,
            root=root,
            revision=inv.revision,
            shape=shape,
            index=index,
            subjects={subject.id: subject for subject in subjects(shape, index)},
            records=records,
            index_problem=problem,
            glossary=glossary,
        )

    def freshness(self, name: str) -> Freshness:
        return freshness(self.records.get(name), self.subjects, read_story(self.memdir, name))

    def known(self, token: str) -> bool:
        """Whether a code span in a story names something in the code."""
        if self._known is None:
            known: set[str] = set()
            for name in self.index.names:
                parts = name.split(".")
                known.update(".".join(parts[-k:]) for k in range(1, len(parts) + 1))
            for item in self.shape:
                if isinstance(item, Schedule):
                    known |= {item.when, item.target}
                elif isinstance(item, Route):
                    known |= {item.path, f"{item.method} {item.path}"}
                elif isinstance(item, StateFunc):
                    known |= {value.strip("'\"") for value in item.returns}
            self._known = known
        token = token.strip().removesuffix("()")
        if re.fullmatch(r"(?:HTTP )?[1-5]\d\d", token):
            return True
        if token in self._known or token.strip("'\"") in self._known:
            return True
        relative = Path(token)
        return (
            "/" in token
            and not relative.is_absolute()
            and ".." not in relative.parts
            and (self.root / relative).is_file()
        )


def _resolve(ws: Workspace, name: str, subject_flag: str | None) -> tuple[Subject | None, str]:
    """The subject of a story name, and a message when there is none."""
    record = ws.records.get(name)
    wanted = subject_flag or (record.subject if record else None)
    if wanted is None and name in ws.subjects:
        wanted = name
    if wanted is None:
        close = [s for s in ws.subjects if name in s or s in name][:5]
        hint = f" Close: {', '.join(close)}." if close else ""
        return None, (
            f"no subject or saved story named {name}. `memory docs story` lists the subjects; "
            f"name one with --subject ID.{hint}"
        )
    subject = ws.subjects.get(wanted)
    if subject is None:
        if record is not None and subject_flag is None:
            return None, (
                f"the code no longer has the subject of {name} ({record.title}). Save it with "
                "--subject ID to point it at another subject, or remove the story file."
            )
        return None, f"no subject {wanted}; `memory docs story` lists them"
    return subject, ""


def _workspace(project: Project, path: str | None) -> Workspace | int:
    from cairnkit.docs_inventory import ListingFailed

    try:
        return Workspace.open(project, path)
    except (MemoryMissing, ListingFailed) as exc:
        return fail(str(exc))


def _commit(revision: str | None) -> str:
    return revision[:7] if revision else "an unknown commit"


def _n(count: int, word: str) -> str:
    return f"{count} {word if count == 1 else word + 's'}"


def state_word(state: Freshness) -> str:
    if isinstance(state, Current):
        return "Current"
    if isinstance(state, Moved):
        return "Moved" + (" with a gap" if state.gaps else "")
    if isinstance(state, Gap):
        return "Gap"
    if isinstance(state, Gone):
        return "Gone"
    return "NoStory"


def _subject_line(subject: Subject) -> str:
    parts = ", ".join(_n(n, kind.value) for kind, n in _need_counts(subject.needs))
    return f"{subject.id}  {subject.kind}  {clean(subject.title)}  ({parts or 'nothing to cite'})"


def _need_counts(needs: tuple[Need, ...]) -> list[tuple[NeedKind, int]]:
    return [(kind, n) for kind in NeedKind if (n := sum(1 for need in needs if need.kind is kind))]


def _list(ws: Workspace, show_all: bool) -> int:
    if ws.index_problem:
        print(f"note: {ws.index_problem}")
    if ws.records:
        print(f"Stories ({len(ws.records)}) in {clean_path(ws.memdir / DOCS / STORIES)}:")
        for name in sorted(ws.records):
            record, state = ws.records[name], ws.freshness(name)
            print(
                f"  {name}  {record.kind}  {clean(record.title)}  {state_word(state)} "
                f"(saved at {_commit(record.written.commit)})"
            )
    told = {record.subject for record in ws.records.values()}
    rest = [s for s in ranked(list(ws.subjects.values())) if s.id not in told]
    worth = [s for s in rest if s.worth]
    shown = rest if show_all else worth[:SHOWN]
    if shown:
        title = "Subjects with no story" if show_all else "Subjects worth a story, ranked"
        print(f"{title} (NoStory):")
        for subject in shown:
            print(f"  {_subject_line(subject)}")
    left = len(rest) - len(shown)
    if left:
        print(f"{_n(left, 'more subject')}: `memory docs story --all` lists them.")
    if not ws.subjects:
        print(
            "The shape has no subject: no API route, no state field group with a writer, and no "
            "state function. A story needs one."
        )
        return 0
    print(
        "Write one: `memory docs story ID` prints its shape and a brief. Edit the file it names, "
        "then run `memory docs save ID`. Use another name with --subject ID."
    )
    return 0


def _at(source: object) -> str:
    path = getattr(source, "path", None)
    return f" ({clean_path(path)}:{getattr(source, 'line', 1)})" if path else ""


def shape_lines(ws: Workspace, subject: Subject) -> list[str]:
    """The subject's shape with `file:line`, for the agent. It is printed, never stored."""
    origin = subject.origin
    lines = []
    if isinstance(origin, Route):
        lines.append(f"Handler: {origin.handler}{_at(origin.source)}")
        before = ", ".join(origin.before) or "nothing"
        lines.append(
            f"Runs before: {before}" + (", and maybe more" if origin.before_unknown else "")
        )
        lines.append(f"Outcomes (HTTP status codes): {', '.join(map(str, origin.outcomes))}")
        lines += [f"On a schedule: {item.when}{_at(item.source)}" for item in subject.schedules]
        lines += [
            f"Called from: {item.source.path}:{item.source.line}"
            for item in ws.shape
            if isinstance(item, CallSite) and item.route_path == origin.path and origin.mounted
        ]
    elif isinstance(origin, StateGroup):
        for item in origin.fields:
            what = " ".join(item.values) or item.kind.value
            lines.append(f"Field: {item.model}.{item.field} ({what}){_at(item.source)}")
        for write in origin.writes:
            sets = ", ".join(f"{name}={value}" for name, value in write.fields)
            lines.append(f"Write: {write.function} sets {sets}{_at(write.source)}")
    elif isinstance(origin, StateFunc):
        lines.append(f"Function: {origin.function}{_at(origin.source)}")
        lines.append(f"Returns one of: {', '.join(origin.returns)}")
    reach = subject.reach
    if reach:
        lines.append(
            f"It reaches {_n(len(reach.functions), 'project function')}"
            + (" (the walk stopped there)" if reach.cut else "")
            + ". What each one does:"
        )
        by_function: dict[str, list] = {}
        for step in reach.steps:
            by_function.setdefault(step.function, []).append(step)
        for name, at in reach.functions:
            steps = [s for s in by_function.get(name, []) if s.verb is not Verb.CALLS]
            calls = sorted({s.target for s in by_function.get(name, []) if s.verb is Verb.CALLS})
            lines.append(f"  {name}{_at(at)}")
            if calls:
                lines.append(f"    calls {', '.join(calls)}")
            lines += [f"    {step.verb} {step.target}{_at(step.source)}" for step in steps]
    return [clean_keep(line) for line in lines]


def clean_keep(line: str) -> str:
    """`clean` keeps no leading spaces; an indent shows what belongs to what."""
    indent = len(line) - len(line.lstrip(" "))
    return " " * indent + clean(line)


def _needs_lines(subject: Subject) -> list[str]:
    lines = []
    for need in subject.needs:
        if need.kind is NeedKind.OUTCOME:
            lines.append(f"  outcome `{need.name}`")
        elif need.kind is NeedKind.SCHEDULE:
            lines.append(f"  schedule `{need.name}`{_at(need.source)}")
        elif need.kind is NeedKind.STATE:
            lines.append(f"  state `{short_name(need.name)}`")
        else:
            lines.append(f"  write site `{short_name(need.name)}`{_at(need.source)}")
    return [clean_keep(line) for line in lines]


def change_lines(state: Freshness) -> list[str]:
    if isinstance(state, Moved):
        return [*(f"+ {line}" for line in state.added), *(f"- {line}" for line in state.removed)]
    return []


def brief(ws: Workspace, subject: Subject, name: str) -> list[str]:
    path = story_path(ws.memdir, name)
    flow = subject.kind is Kind.FLOW
    save = f"memory docs save {name}" + ("" if name == subject.id else f" --subject {subject.id}")
    lines = [
        f"Write the story of this {subject.kind} in plain words, for a person who reads no code.",
        "Front matter, these fields only (Nessa Docs):",
        f"  id: {name}",
        "  title: what a person calls it",
        f"  kind: {subject.kind}",
        "  status: implemented (or mixed, and say which part is not built)",
        "  summary: one sentence",
        "  parent: null",
        "  sources: the repo paths you read, as a list",
        "  diagramLinks: {} (or a node id: the name of another story)",
        "  diagramDetails: optional; each entry is diagram: 0, a node or an edge (from, to, "
        "label), and section: the exact text of one heading in the page",
        "Body: a short paragraph, then "
        + (
            "a numbered list of the steps"
            if flow
            else "a table of each state and what can happen in it"
        )
        + ", then one Mermaid block that starts with "
        + ("`flowchart TD`" if flow else "`stateDiagram-v2`")
        + ", then one heading for each part that needs more words.",
        "Words: Simplified Technical English. Short sentences, one idea each, active voice. "
        "Name each state and step as a person sees it, not as the code names it. No long dash.",
        "Cite each write site and each outcome with a `Code:` line (Code: `host_email.ask`; an "
        "outcome as Code: `409`), or list it under a `Not shown` heading with a reason "
        "(- `host_email.clear`: the admin page only). Each code span must name something in the "
        "code.",
        "The tool writes who wrote the story and the shape tables in the view. Do not write them, "
        "and do not edit index.json.",
    ]
    if ws.glossary:
        lines.append(
            f"Use the words of {ws.glossary} for the names of states and steps, where it has them."
        )
    lines += [
        f"Edit: {shell_word(path)}",
        f"Then run: {save}",
    ]
    return lines


def _detail(ws: Workspace, name: str, subject: Subject) -> int:
    record = ws.records.get(name)
    text = read_story(ws.memdir, name)
    state = freshness(record, ws.subjects, text)
    print(f"# {name}: a {subject.kind} about {clean(subject.title)} (subject {subject.id})")
    print(f"State: {state_word(state)}")
    if record is not None:
        print(
            f"Saved at {_commit(record.written.commit)} by {record.written.by or 'an agent'} "
            f"on {record.written.at}."
        )
    print(f"\n## The shape, from the code, no model, at {_commit(ws.revision)}")
    print("\n".join(shape_lines(ws, subject)))
    print("\nCite each of these, or list it under Not shown with a reason:")
    print("\n".join(_needs_lines(subject)) or "  nothing")
    if isinstance(state, (Moved, Gap)) and state.gaps:
        print("Not cited now: " + ", ".join(f"`{short_name(g.name)}`" for g in state.gaps))
    print("\n## What changed in the shape since the story was saved")
    changes = change_lines(state)
    if record is None:
        print("No story saved yet.")
    else:
        print("\n".join(clean_keep(line) for line in changes) if changes else "Nothing.")
    print("\n## The story now")
    print(text.rstrip() if text is not None else "No story file yet.")
    print("\n## Brief")
    print("\n".join(brief(ws, subject, name)))
    return 0


def run_story(
    project: Project, path: str | None, name: str | None, subject: str | None, show_all: bool
) -> int:
    ws = _workspace(project, path)
    if isinstance(ws, int):
        return ws
    if name is None:
        if subject:
            return fail("--subject goes with a NAME")
        return _list(ws, show_all)
    if not valid_name(name):
        return fail(f"{name!r} is not a story name; use lowercase kebab-case, such as guest-reply")
    found, why = _resolve(ws, name, subject)
    if found is None:
        return fail(why)
    return _detail(ws, name, found)


def run_save(project: Project, path: str | None, name: str, subject: str | None) -> int:
    from cairnkit.skills import running_tool

    if not valid_name(name):
        return fail(f"{name!r} is not a story name; use lowercase kebab-case, such as guest-reply")
    ws = _workspace(project, path)
    if isinstance(ws, int):
        return ws
    found, why = _resolve(ws, name, subject)
    if found is None:
        return fail(why)
    file = story_path(ws.memdir, name)
    text = read_story(ws.memdir, name)
    if text is None:
        return fail(
            f"no story file at {clean_path(file)}. `memory docs story {name}` says what to write "
            "there.\nNothing was saved."
        )
    problems: list[str]
    try:
        page: StoryPage | None = read_page(text)
    except PageError as exc:
        page, problems = None, [str(exc)]
    if page is not None:
        problems = check(page, name=name, kind=found.kind.value, root=ws.root, known=ws.known)
        problems += [
            f"not cited: {need.kind.value} `{short_name(need.name)}`{_at(need.source)}. Cite it "
            "in a `Code:` line, or list it under a `Not shown` heading with a reason"
            for need in found.gaps(page.tokens)
        ]
    if problems:
        print(f"error: {clean_path(file)} was not saved:", file=sys.stderr)
        for problem in problems:
            print(f"  {clean(problem)}", file=sys.stderr)
        return 1
    assert page is not None
    tool = running_tool()
    record = Record(
        name=name,
        subject=found.id,
        kind=found.kind.value,
        title=found.title,
        written=Written(
            by=f"agent:{tool}" if tool else None,
            at=stamp(now()),
            commit=ws.revision,
            fingerprint=found.fingerprint,
        ),
        cited=tuple(sorted(set(page.tokens))),
        items=found.items,
    )
    with locked(docs_dir(ws.memdir) / ".index.lock", root=ws.memdir):
        records, _ = read_index(ws.memdir)
        records[name] = record
        _write_index(ws.memdir, records)
    print(
        f"saved {name}: a {found.kind} about {clean(found.title)}, at {_commit(ws.revision)}, "
        f"fingerprint {found.fingerprint[:19]}. `memory docs --open` shows it."
    )
    return 0
