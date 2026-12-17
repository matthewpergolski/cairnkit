"""`memory docs story` and `memory docs save`: behavior stories in the memory folder.

An agent writes a story, a plain-words page about one subject (`docs_subjects`). The tool
checks it against the shape and records the fingerprint in `<memory>/docs/index.json`, which
only the tool writes. Freshness is computed from that record each time, never stored. A story
never loads into a session and never shows in `memory search`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cairnkit import plainfile
from cairnkit.clock import now, stamp
from cairnkit.docs_inventory import ProjectInventory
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
from cairnkit.docs_story_page import (
    PageError,
    StoryPage,
    check,
    front_matter,
    read_page,
    role_notes,
    valid_name,
)
from cairnkit.docs_subjects import (
    Kind,
    Need,
    NeedKind,
    Process,
    Subject,
    process_subject,
    ranked,
    short_name,
    split_source,
    subjects,
)
from cairnkit.memory import Memory, MemoryMissing
from cairnkit.paths import Project
from cairnkit.selection import clean, clean_path, shell_word
from cairnkit.store import locked
from cairnkit.writing import fail

DOCS = "docs"
STORIES = "stories"
INDEX = "index.json"
VIEW = "view.html"
LOCK = ".index.lock"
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
    key: str  # Subject.key
    kind: str
    title: str
    written: Written
    cited: tuple[str, ...]
    items: tuple[str, ...]

    def as_json(self) -> dict:
        return {
            "key": self.key,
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


@dataclass(frozen=True)
class Missing:
    """A saved story whose file is gone: `memory docs forget NAME` drops the record."""

    record: Record


@dataclass(frozen=True)
class Unreadable:
    """A saved story whose file cannot be read as a page now, such as an empty file."""

    record: Record
    problem: str


Freshness = NoStory | Current | Moved | Gap | Gone | Missing | Unreadable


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
    texts = [raw.get("key"), raw.get("kind"), written.get("at"), written.get("fingerprint")]
    if not all(isinstance(text, str) for text in texts):
        return None
    by, commit = written.get("by"), written.get("commit")
    return Record(
        name=name,
        key=str(raw["key"]),
        kind=str(raw["kind"]),
        title=str(raw.get("title") or raw["key"]),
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
    """The saved stories that can be read, and a problem when index.json, or a record in it,
    cannot be read. It never raises."""
    path = docs_dir(memdir) / INDEX
    if not os.path.lexists(path):
        return {}, None
    try:
        data = json.loads(plainfile.read_text(plainfile.inside(memdir, path), encoding="utf-8"))
    except RecursionError:
        return {}, f"{clean_path(path)} cannot be read (it nests too deep)"
    except (OSError, ValueError) as exc:
        return {}, f"{clean_path(path)} cannot be read ({exc})"
    stories = data.get("stories") if isinstance(data, dict) else None
    if not isinstance(stories, dict):
        return {}, f"{clean_path(path)} cannot be read (it has no map of stories)"
    found, bad = {}, []
    for name, raw in stories.items():
        record = _record(str(name), raw)
        if record is None:
            bad.append(str(name))
        else:
            found[record.name] = record
    if bad:
        names = ", ".join(clean(name)[:40] for name in sorted(bad)[:5])
        return found, f"{_n(len(bad), 'record')} in {clean_path(path)} cannot be read: {names}"
    return found, None


def replace_file(memdir: Path, path: Path, text: str) -> None:
    """Write a file of the memory folder whole, through a temp file and `os.replace`. A link at
    the path or above it is refused (plainfile.Linked), so no write lands outside the folder."""
    folder = plainfile.inside(memdir, path.parent)
    folder.mkdir(parents=True, exist_ok=True)
    plainfile.inside(memdir, path)
    fd, temp = tempfile.mkstemp(dir=folder, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def _aside(path: Path) -> Path:
    base = f"{path.name}.bad-{time.strftime('%Y%m%dT%H%M%S')}"
    found, count = path.with_name(base), 1
    while os.path.lexists(found):
        count += 1
        found = path.with_name(f"{base}-{count}")
    return found


def update_index(memdir: Path, change: Callable[[dict[str, Record]], None]) -> str | None:
    """Change the saved records inside the lock, and write index.json again. An index.json that
    cannot be read moves aside first, so no write drops what it held. Returns a note that says
    where it went. Raises OSError, such as plainfile.Linked."""
    path = docs_dir(memdir) / INDEX
    with locked(docs_dir(memdir) / LOCK, root=memdir):
        records, problem = read_index(memdir)
        note = None
        if problem:
            aside = _aside(path)
            if os.path.lexists(path):
                os.rename(plainfile.inside(memdir, path.parent) / path.name, aside)
            note = (
                f"{problem}. The tool moved it to {clean_path(aside)} and kept each record "
                "that it could read. `memory docs story` lists the stories with no record."
            )
        change(records)
        data = {
            "version": VERSION,
            "note": "Written by `memory docs save`. Do not edit; a save writes it again.",
            "stories": {name: records[name].as_json() for name in sorted(records)},
        }
        replace_file(memdir, path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return note


def read_story(memdir: Path, name: str) -> str | None:
    path = story_path(memdir, name)
    try:
        if plainfile.through_link(memdir, path) or not path.is_file():
            return None
        return plainfile.read_text(path, encoding="utf-8", errors="replace")
    except OSError:
        return None


def story_names(memdir: Path) -> list[str]:
    """The names of the story files, saved or not."""
    folder = memdir / DOCS / STORIES
    return sorted(
        path.stem for path in plainfile.files_in(memdir, folder, "*.md") if valid_name(path.stem)
    )


def source_items(root: Path, paths: tuple[str, ...]) -> tuple[str, ...]:
    """One fingerprint line per source. The digest is the raw file bytes."""
    found = []
    for path in paths:
        file = root / path
        if file.is_file():
            digest = "sha256:" + hashlib.sha256(plainfile.read_bytes(file)).hexdigest()
        else:
            digest = "missing"
        found.append(f"source {path} {digest}")
    return tuple(found)


def source_changes(added: tuple[str, ...], removed: tuple[str, ...]) -> list[str] | None:
    """Plain words for a process diff. None when the lines are not all source lines."""
    lines = [*added, *removed]
    if not lines or any(split_source(line) is None for line in lines):
        return None
    gone: set[str] = set()
    changed: set[str] = set()
    for line in added:
        path, digest = split_source(line)  # type: ignore[misc]
        if digest == "missing":
            gone.add(path)
        else:
            changed.add(path)
    for line in removed:
        path, _ = split_source(line)  # type: ignore[misc]
        if path not in gone:
            changed.add(path)
    changed -= gone
    return [
        *(f"the file `{path}` is gone" for path in sorted(gone)),
        *(f"the file `{path}` changed" for path in sorted(changed)),
    ]


def _page_paths(page: StoryPage) -> tuple[str, ...]:
    raw = page.front.get("sources")
    if not isinstance(raw, list):
        return ()
    return tuple(item for item in raw if isinstance(item, str))


def _page_title(page: StoryPage, name: str) -> str:
    title = page.front.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return name


def process_of(ws: Workspace, name: str) -> Subject:
    """The process subject of a story file. A file that does not parse still returns one,
    so freshness can say Unreadable instead of Gone."""
    record = ws.records.get(name)
    text = read_story(ws.memdir, name)
    if text:
        try:
            page = read_page(text)
        except PageError:
            page = None
        if page is not None and (
            page.front.get("kind") == "process"
            or (record is not None and record.key.startswith("process "))
        ):
            paths = _page_paths(page)
            return process_subject(
                name,
                _page_title(page, name),
                paths,
                source_items(ws.root, paths),
                page.scenarios,
            )
    title = record.title if record is not None else name
    return process_subject(name, title, (), ())


def _is_process(ws: Workspace, name: str, kind: str | None) -> bool:
    if kind == "process":
        return True
    record = ws.records.get(name)
    if record is not None and (record.kind == "process" or record.key.startswith("process ")):
        return True
    text = read_story(ws.memdir, name)
    if not text:
        return False
    try:
        front, _ = front_matter(text)
    except PageError:
        return False
    return front.get("kind") == "process"


def _gap_name(need: Need) -> str:
    if need.kind is NeedKind.SOURCE:
        return need.name
    return short_name(need.name)


def freshness(record: Record | None, subject: Subject | None, text: str | None) -> Freshness:
    """How a saved story compares with the shape now. The gaps come from the story file as it
    is now, so an edit after the save shows."""
    if record is None:
        return NoStory()
    if text is None:
        return Missing(record)
    if subject is None:
        return Gone(record)
    try:
        tokens = read_page(text).tokens
    except PageError as exc:
        return Unreadable(record, str(exc))
    gaps = tuple(subject.gaps(tokens))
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
    inv: ProjectInventory
    stories: str  # the owner's `docs_stories` mode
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
            inv=inv,
            stories=memory.config.get("docs_stories", "auto"),
        )

    def subject_for(self, record: Record) -> Subject | None:
        """The subject of a saved story, by its key. A route whose handler was only renamed
        keeps its story when it is the one route with that method and path. A process story
        is built from its file, not from the code."""
        if record.kind == "process" or record.key.startswith("process "):
            return process_of(self, record.name)
        by_key = {subject.key: subject for subject in self.subjects.values()}
        found = by_key.get(record.key)
        if found is None and record.key.startswith("route "):
            place = record.key.rsplit(" ", 1)[0]
            same = [s for key, s in by_key.items() if key.rsplit(" ", 1)[0] == place]
            found = same[0] if len(same) == 1 else None
        return found

    def told(self) -> set[str]:
        """The keys of the subjects that a story tells now."""
        return {
            subject.key
            for name, record in self.records.items()
            if (subject := self.subject_for(record)) and read_story(self.memdir, name) is not None
        }

    def freshness(self, name: str) -> Freshness:
        record = self.records.get(name)
        subject = self.subject_for(record) if record else None
        return freshness(record, subject, read_story(self.memdir, name))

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
    if subject_flag:
        subject = ws.subjects.get(subject_flag)
        return subject, "" if subject else f"no subject {subject_flag}; `memory docs story` lists"
    if record is not None:
        subject = ws.subject_for(record)
        return subject, "" if subject else (
            f"the code no longer has the subject of {name} ({record.title}). Save it with "
            f"--subject ID to point it at another subject, or run `memory docs forget {name}` "
            "and remove the story file."
        )
    if name in ws.subjects:
        return ws.subjects[name], ""
    close = [s for s in ws.subjects if name in s or s in name][:5]
    hint = f" Close: {', '.join(close)}." if close else ""
    return None, (
        f"no subject or saved story named {name}. `memory docs story` lists the subjects; "
        f"name one with --subject ID.{hint}"
    )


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
    if isinstance(state, Missing):
        return "Missing (no story file)"
    if isinstance(state, Unreadable):
        return "Unreadable"
    return "NoStory"


def fix_line(name: str, state: Freshness) -> str | None:
    """What an agent does about a saved story whose file is gone or cannot be read."""
    if isinstance(state, Missing):
        return (
            f"The story file is gone. Write it again and run `memory docs save {name}`, or run "
            f"`memory docs forget {name}` to drop its record."
        )
    if isinstance(state, Unreadable):
        return f"The story file cannot be read: {state.problem}. Fix it, then save it again."
    return None


def _subject_line(subject: Subject) -> str:
    parts = ", ".join(_n(n, kind.value) for kind, n in _need_counts(subject.needs))
    return f"{subject.id}  {subject.kind}  {clean(subject.title)}  ({parts or 'nothing to cite'})"


def _need_counts(needs: tuple[Need, ...]) -> list[tuple[NeedKind, int]]:
    return [(kind, n) for kind in NeedKind if (n := sum(1 for need in needs if need.kind is kind))]


def _list(ws: Workspace, show_all: bool) -> int:
    if ws.index_problem:
        print(
            f"note: {ws.index_problem}. The next `memory docs save` moves it aside and keeps "
            "each record that it can read."
        )
    if ws.records:
        print(f"Stories ({len(ws.records)}) in {clean_path(ws.memdir / DOCS / STORIES)}:")
        for name in sorted(ws.records):
            record, state = ws.records[name], ws.freshness(name)
            print(
                f"  {name}  {record.kind}  {clean(record.title)}  {state_word(state)} "
                f"(saved at {_commit(record.written.commit)})"
            )
            if fix := fix_line(name, state):
                print(f"    {clean(fix)}")
    unsaved = [name for name in story_names(ws.memdir) if name not in ws.records]
    process = [name for name in unsaved if _is_process(ws, name, None)]
    other = [name for name in unsaved if name not in process]
    if other:
        print(
            f"Story files with no saved record ({len(other)}): {', '.join(other)}. Save each "
            "with `memory docs save NAME --subject ID`."
        )
    if process:
        print(
            f"Process story files with no saved record ({len(process)}): {', '.join(process)}. "
            "Save each with `memory docs save NAME`."
        )
    told = ws.told()
    rest = [s for s in ranked(list(ws.subjects.values())) if s.key not in told]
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
            "state function."
        )
        print("Write one about files: `memory docs story NAME --kind process`.")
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
    """The subject's shape with `file:line`, for the agent. It is printed, never stored.
    A process subject lists each cited file and the hash of its bytes."""
    origin = subject.origin
    lines = []
    if isinstance(origin, Process):
        for item in subject.items:
            found = split_source(item)
            if found:
                path, digest = found
                lines.append(f"File: {path} {digest}")
        return [clean_keep(line) for line in lines]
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
        elif need.kind is NeedKind.SOURCE:
            lines.append(f"  file `{need.name}`")
        else:
            lines.append(f"  write site `{short_name(need.name)}`{_at(need.source)}")
    return [clean_keep(line) for line in lines]


def change_lines(state: Freshness) -> list[str]:
    if isinstance(state, Moved):
        return [*(f"+ {line}" for line in state.added), *(f"- {line}" for line in state.removed)]
    return []


_WRITE_LINE = re.compile(r"^(\S+) writes (\S+?)\((.*)\)$")
SAID = 4  # changes that matter most to a story, said in words before the rest are counted


def _said(line: str, added: bool, old_functions: set[str]) -> str | None:
    """One shape line in plain words for a person, when it is a change that matters most to
    the story: a write site, an outcome, a state, a schedule, a field or a cited file. Code
    is in backticks."""
    found = split_source(line)
    if found:
        path, digest = found
        if digest == "missing":
            return f"the file `{path}` is gone"
        return f"the file `{path}` changed"
    if match := _WRITE_LINE.match(line):
        function, model, sets = match.groups()
        fields = [part.partition("=") for part in sets.split(", ") if part]
        clears = all(value in ("None", "False", "''", '""') for _, _, value in fields)
        names = [f"`{name}`" for name, _, _ in fields]
        if len(names) > 3:
            names = [*names[:2], f"{len(names) - 2} more fields"]
        listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
        what = f"{listed} of `{model.rsplit('.', 1)[-1]}`"
        who = f"`{short_name(function)}`"
        if not added:
            return f"{who} no longer {'clears' if clears else 'sets'} {what}"
        if function not in old_functions:
            return f"the code added {who}, which {'clears' if clears else 'sets'} {what}"
        return f"{who} now {'clears' if clears else 'sets'} {what}"
    word, _, rest = line.partition(" ")
    if word == "outcome":
        return f"it {'can now answer' if added else 'no longer answers'} HTTP {rest}"
    if word == "schedule":
        return f"it {'now runs' if added else 'no longer runs'} on the schedule `{rest}`"
    if word == "field":
        name = ".".join(rest.split(" ", 1)[0].rsplit(".", 2)[-2:])
        return f"the code {'added' if added else 'removed'} the field `{name}`"
    if rest.startswith("returns "):
        returned = short_name(rest.removeprefix("returns "))
        how = "can now return" if added else "no longer returns"
        return f"`{short_name(word)}` {how} `{returned}`"
    return None


def change_summary(state: Moved) -> tuple[list[str], int]:
    """The changes that matter most to the story in plain words, at most SAID of them, and how
    many other changes there are. `memory docs story NAME` lists each change. A process diff
    says each file once: changed, or gone."""
    words = source_changes(state.added, state.removed)
    if words is not None:
        return words[:SAID], max(0, len(words) - SAID)
    old_functions = {line.split(" ", 1)[0] for line in state.record.items}
    said, other = [], 0
    for line, added in [*((x, True) for x in state.added), *((x, False) for x in state.removed)]:
        words = _said(line, added, old_functions)
        if words is None or len(said) == SAID:
            other += 1
        else:
            said.append(words)
    return said, other


def _process_brief(ws: Workspace, name: str) -> list[str]:
    path = story_path(ws.memdir, name)
    return [
        "Write a story about files, for a person who reads no code.",
        "Front matter, these fields only (Nessa Docs):",
        f"  id: {name}",
        "  title: what a person calls it",
        "  kind: process",
        "  status: implemented (or mixed, and say which part is not built)",
        "  summary: one sentence",
        "  parent: null",
        "  sources: the repo paths of the files this story is about. Each path has a slash "
        "and names a file.",
        "  diagramLinks: {}",
        "Cite each source in a `Code:` line of that full path, as a step source, or under a "
        "`Not shown` heading with a reason.",
        "Add one or more scenario fences. Each scenario has id, title and steps. A step has "
        "id, title, source and text. actor is optional. A step source is the same string as "
        "one sources entry.",
        "Add one Mermaid block that starts with `flowchart TD`.",
        "The tool checks the bytes of the cited files. It does not check the words. A stop "
        "does not ask about this story.",
        f"Edit: {shell_word(path)}",
        f"Then run: memory docs save {name}",
    ]


def brief(ws: Workspace, subject: Subject, name: str) -> list[str]:
    if subject.kind is Kind.PROCESS:
        return _process_brief(ws, name)
    path = story_path(ws.memdir, name)
    flow = subject.kind is Kind.FLOW
    card = "map" if flow else "lifecycle"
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
        f"Open the Mermaid block with this line, so that Nessa draws it as a {card} card:",
        f"  ```mermaid card={card}",
        f"You can tag each {'step' if flow else 'state'} with one role, as "
        + ("`class Saved done`" if flow else "`class Waiting waiting`")
        + ": start, working, waiting, done, refused, uncertain or ended. Tag only what the code "
        "makes true: `done` means the outcome is final in the code you read.",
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
    state = ws.freshness(name)
    print(f"# {name}: a {subject.kind} about {clean(subject.title)} (subject {subject.id})")
    print(f"State: {state_word(state)}")
    if fix := fix_line(name, state):
        print(clean(fix))
    if record is not None:
        print(
            f"Saved at {_commit(record.written.commit)} by {record.written.by or 'an agent'} "
            f"on {record.written.at}."
        )
    heading = (
        "The cited files" if isinstance(subject.origin, Process) else "The shape, from the code"
    )
    print(f"\n## {heading}, no model, at {_commit(ws.revision)}")
    print("\n".join(shape_lines(ws, subject)))
    print("\nCite each of these, or list it under Not shown with a reason:")
    print("\n".join(_needs_lines(subject)) or "  nothing")
    if isinstance(state, (Moved, Gap)) and state.gaps:
        print("Not cited now: " + ", ".join(f"`{_gap_name(g)}`" for g in state.gaps))
    print("\n## What changed in the shape since the story was saved")
    words = source_changes(state.added, state.removed) if isinstance(state, Moved) else None
    if record is None:
        print("No story saved yet.")
    elif words is not None:
        print("\n".join(words) if words else "Nothing.")
    else:
        changes = change_lines(state)
        print("\n".join(clean_keep(line) for line in changes) if changes else "Nothing.")
    print("\n## The story now")
    print(text.rstrip() if text is not None else "No story file yet.")
    print("\n## Brief")
    print("\n".join(brief(ws, subject, name)))
    return 0


def _process_problem(ws: Workspace, name: str, subject: str | None) -> str | None:
    record = ws.records.get(name)
    if record is not None and not record.key.startswith("process "):
        return f"{name} is saved as {record.kind}. A process story needs another name."
    if name in ws.subjects:
        return f"{name} is a subject in the code. A process story needs another name."
    if subject and subject != name:
        return "--subject must be the story name for a process story"
    return None


def run_story(
    project: Project,
    path: str | None,
    name: str | None,
    subject: str | None,
    show_all: bool,
    kind: str | None = None,
) -> int:
    ws = _workspace(project, path)
    if isinstance(ws, int):
        return ws
    if name is None:
        if kind:
            return fail("--kind goes with a NAME")
        if subject:
            return fail("--subject goes with a NAME")
        return _list(ws, show_all)
    if not valid_name(name):
        return fail(f"{name!r} is not a story name; use lowercase kebab-case, such as guest-reply")
    if kind not in (None, "process"):
        return fail("--kind process is the only kind this command starts")
    record = ws.records.get(name)
    if _is_process(ws, name, kind):
        problem = _process_problem(ws, name, subject)
        if problem:
            return fail(problem)
        saved = record is not None and record.key.startswith("process ")
        if read_story(ws.memdir, name) is None and not saved:
            print(f"Story file: {shell_word(story_path(ws.memdir, name))}")
            print("\n".join(_process_brief(ws, name)))
            return 0
        return _detail(ws, name, process_of(ws, name))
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
    if _is_process(ws, name, None):
        problem = _process_problem(ws, name, subject)
        if problem:
            return fail(problem)
        found: Subject | None = process_of(ws, name)
    else:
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
        for note in role_notes(page):
            print(f"note: {clean(note)}", file=sys.stderr)
        problems = check(page, name=name, kind=found.kind.value, root=ws.root, known=ws.known)
        problems += [
            f"not cited: {need.kind.value} `{_gap_name(need)}`{_at(need.source)}. "
            + (
                "Cite it in a `Code:` line, as a step source, or list it under a `Not shown` "
                "heading with a reason"
                if need.kind is NeedKind.SOURCE
                else (
                    "Cite it in a `Code:` line, or list it under a `Not shown` "
                    "heading with a reason"
                )
            )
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
        key=found.key,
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
    try:
        note = update_index(ws.memdir, lambda records: records.__setitem__(name, record))
    except OSError as exc:
        return fail(f"{exc}\nNothing was saved.")
    if note:
        print(f"note: {clean(note)}", file=sys.stderr)
    with contextlib.suppress(Exception):
        from cairnkit.docs_stop import SAVE_BY, close_cards

        close_cards(Memory.open(project, path), {found.key}, SAVE_BY)
    print(
        f"saved {name}: a {found.kind} about {clean(found.title)}, at {_commit(ws.revision)}, "
        f"fingerprint {found.fingerprint[:19]}. `memory docs --open` shows it."
    )
    return 0


def run_forget(project: Project, path: str | None, name: str) -> int:
    """Drop one saved record. The story file, if any, stays."""
    if not valid_name(name):
        return fail(f"{name!r} is not a story name; use lowercase kebab-case, such as guest-reply")
    try:
        memdir = Memory.open(project, path).dir
    except MemoryMissing as exc:
        return fail(str(exc))
    records, _ = read_index(memdir)
    if name not in records:
        return fail(f"no saved story named {name}; `memory docs story` lists them")
    try:
        note = update_index(memdir, lambda found: found.pop(name, None))
    except OSError as exc:
        return fail(f"{exc}\nNothing was changed.")
    if note:
        print(f"note: {clean(note)}", file=sys.stderr)
    left = " The story file stays." if read_story(memdir, name) is not None else ""
    print(f"forgot the record of {name}.{left}")
    return 0
