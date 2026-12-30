"""Read and append fact files. The only rewrite is `purge`."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from cairnkit import deadline, plainfile
from cairnkit.clock import parse_time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None


# Only a writer that hangs holds a lock this long: a write takes milliseconds.
LOCK_WAIT = 5.0
# One lock for each write of a fact file. A purge replaces a file, so a lock on the file itself
# would leave a writer that holds the old file writing to nothing.
WRITE_LOCK = ".write.lock"
# A write still waits this long after git used the whole budget: the fact comes first.
WRITE_LOCK_FLOOR = 1.0
REPAIRS = "repairs.jsonl"
# The two names that a purge gave its copy: `mkstemp` up to 0.6.0, and `plainfile.write_bytes`.
PURGE_COPY = re.compile(r"\.purge-[a-z0-9_]{8}|\.cairnkit-[0-9a-f]{16}\.tmp")


class LockBusy(Exception):
    """Another process held a lock past the limit. The write did not happen."""


def _lock(fh, path: Path, floor: float = 0) -> None:
    """Take the lock, or raise LockBusy at the limit. A session must not wait forever."""
    if fcntl is None:
        return
    wait = max(min(LOCK_WAIT, deadline.left()), floor)
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if time.monotonic() >= end:
                raise LockBusy(
                    f"{path.name} is locked by another process, and the wait ended after "
                    f"{wait:.0f} s. Nothing was written. Run the same command again."
                ) from exc
        time.sleep(0.02)


@dataclass
class Located:
    record: dict
    path: Path
    line: int
    sha: str = ""
    mended: str = ""


@dataclass
class BadLine:
    """A line that the code cannot use. A file that cannot be read has no sha, and no repair."""

    path: Path
    line: int
    why: str
    text: str = ""
    sha: str = ""
    id: str | None = None  # of the record of this line, when it can be read
    effects: list[dict] = field(default_factory=list)  # the ends of notes that can still be read
    # The notes that it can have ended: ids, or "" for an id that cannot be read.
    ended: list[str] = field(default_factory=list)

    @property
    def place(self) -> str:
        return f"{self.path.name}:{self.line}"

    @property
    def ref(self) -> str:
        return f"line-{self.sha}"

    @property
    def message(self) -> str:
        return f"{self.place}: {self.why}" if self.sha else self.why


def fact_files(memdir: Path) -> list[Path]:
    return sorted((memdir / "facts").glob("*.jsonl"))


# The field types that the code after the read relies on. Null counts as absent.
_TEXT_FIELDS = (
    "id", "text", "kind", "area", "status", "scope", "basis", "source", "summary", "writer",
    "happened_at", "learned_at", "expires_at", "until_branch_merged", "branch_tip", "at",
    "superseded_by", "held_by", "file", "sha",
)  # fmt: skip
_NEEDS = {
    "fact": ("id", "text"),
    "change": ("id",),
    "tombstone": ("id",),
    "repair": ("file", "sha"),
}


def _links_ok(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(link, dict) and isinstance(link.get("id"), str) for link in value
    )


def unusable(record: dict) -> str | None:
    """Why the code cannot use this record, or None. Schema problems are for `memory check`.

    A record that is odd but usable must still load: a true fact stays in the load.
    """
    kind = record.get("type")
    if not isinstance(kind, str) or kind not in _NEEDS:
        return f"type {kind!r} is not known"
    for name in _NEEDS[kind]:
        if name not in record:
            return f"a {kind} needs {name}"
    for name in _TEXT_FIELDS:
        if record.get(name) is not None and not isinstance(record[name], str):
            return f"{name} must be a string"
    if any(record[name] is None for name in _NEEDS[kind]):
        return f"a {kind} needs {' and '.join(_NEEDS[kind])}"
    for name in ("links", "add_links", "remove_links"):
        if record.get(name) is not None and not _links_ok(record[name]):
            return f"{name} must be a list of links"
    if record.get("tags") is not None and not isinstance(record["tags"], list):
        return "tags must be a list"
    if record.get("files") is not None and not isinstance(record["files"], list):
        return "files must be a list"
    return None


# The escape of half of a character, such as half of an emoji. Two of them make a good one.
_HALF = re.compile(r"\\u[dD][89a-fA-F]")


def _line_sha(raw: bytes) -> str:
    return hashlib.sha1(raw.strip()).hexdigest()[:16]


@dataclass
class Line:
    """What one line of a fact file holds. `record` is None when `why` says what is wrong."""

    record: dict | None
    why: str = ""
    mended: str = ""  # what reads in another way than it is written
    fields: dict = field(default_factory=dict)  # the top fields of a line that is no record
    whole: bool = True  # False when the line is cut or garbled, so a field can be missing


def _short_int(digits: str) -> int:
    """0 for a number that Python refuses to read. No field of a record needs such a number."""
    try:
        return int(digits)
    except ValueError:
        return 0


def _loads(text: str, line: Line) -> object:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise
    except ValueError:
        value = json.loads(text, parse_int=_short_int)
        line.mended = "a number in it is too long, so it reads as 0"
    if _HALF.search(text):
        plain = encode(value).encode("utf-8", "replace")
        if plain != encode(value).encode("utf-8", "surrogatepass"):
            value = json.loads(plain)
            line.mended = "it holds half of a character, which reads as `?`"
    return value


# A whole string, the start of a string that never ends, or a mark between values.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|["{}\[\]:,]', re.DOTALL)


def _top_fields(text: str) -> dict:
    """The top fields of a line that is no JSON, up to where it breaks. None for a value that is
    no whole string."""
    fields: dict = {}
    depth, key, value = 0, None, False
    for match in _TOKEN.finditer(text):
        token = match[0]
        if token == '"':
            break
        if token in "{[":
            depth += 1
        elif token in "}]":
            depth -= 1
        elif depth != 1:
            continue
        elif token == ":":
            value = key is not None
            if value:
                fields[key] = None
        elif token == ",":
            key, value = None, False
        else:
            try:
                word = json.loads(token, strict=False)
            except ValueError:
                word = None
            if value:
                fields[key] = word
            else:
                key = word
    return fields


def _read_line(raw: bytes) -> Line:
    text = raw.decode("utf-8", errors="replace")
    line = Line(None)
    try:
        value = _loads(text, line)
    except json.JSONDecodeError as exc:
        line.why = f"not valid JSON: {exc.msg}"
    except RecursionError:
        line.why = "not valid JSON: it is nested too deep"
    if line.why:
        line.fields, line.whole = _top_fields(text), False
    elif not isinstance(value, dict):
        line.why = "a record must be a JSON object"
    else:
        line.why, line.fields = unusable(value) or "", value
        if line.mended and not line.why and value.get("id") and not _readable(value["id"]):
            line.why = "its id cannot be read"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        line.why = "not valid UTF-8"
    if not line.why:
        line.record = line.fields
    return line


# An id or a type with no replaced character in it.
_READABLE = re.compile(r"[\w.-]+")
_ID_IN_LINE = re.compile(r'"id"\s*:\s*"([^"]+)"')
# The start of a record. In a text that quotes one, JSON puts a backslash before each quote, so only
# a write that was cut can have a record after it on the same line.
_STARTS = re.compile(r'\{\s*"type"\s*:')
# `memory change` writes the status before these, so a line that is cut after one had no status.
_AFTER_STATUS = ("reason", "scope", "held_by", "add_links", "remove_links", "enforced_by", "writer")


# A line that is cut in the word of its type.
_CUT_TYPE = re.compile(r'\{\s*"type"\s*:\s*"(\w+)$')
_ENDING = ("change", "tombstone")


def _readable(value: object) -> str:
    return value if isinstance(value, str) and _READABLE.fullmatch(value) else ""


def _one_letter_off(word: str, name: str) -> bool:
    """`word` is `name` with one letter that is wrong, lost or too many."""
    pairs = ((word[at:], name[at:]) for at in range(len(name) + 1) if word[:at] == name[:at])
    return any(a[1:] == b[1:] or a == b[1:] or a[1:] == b for a, b in pairs)


def _time_or(value: object, before: str) -> str:
    """The time of a record. For one that cannot be read, the time of the line before."""
    try:
        parse_time(str(value))
        return str(value)
    except ValueError:
        return before


def _own_id(line: Line, text: str) -> str | None:
    """The id of the record of this line. None when another record runs into it: a purge of the
    one must not take the other."""
    value = line.fields.get("id")
    if not isinstance(value, str) or (not line.whole and len(_STARTS.findall(text)) > 1):
        return None
    return value


def _ends(line: Line, text: str, at: str) -> tuple[list[dict], list[str]]:
    """What a damaged line ended. A record can run into the rest of a cut one, on one line."""
    starts = [match.start() for match in _STARTS.finditer(text)]
    if line.whole or len(starts) < 2:
        found = [_what_it_ended(line, text, at)]
    else:
        pieces = [text[a:b] for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]
        found = [_what_it_ended(_read_line(p.encode()), p, at) for p in pieces]
    return [effect for effect, _ in found if effect], [
        note for _, note in found if note is not None
    ]


def _what_it_ended(line: Line, text: str, at: str) -> tuple[dict | None, str | None]:
    """For a line that is no record: (the end of a note that can still be read, None), or (None,
    the id of the note that it can have ended). The id is "" when it cannot be read, and None when
    the line ended nothing."""
    fields = line.fields
    kind, known = _readable(fields.get("type")), _readable(fields.get("id"))
    cut = None if line.whole else _CUT_TYPE.match(text.rstrip())
    if cut and any(name.startswith(cut[1]) for name in _ENDING):
        return None, ""
    meant = next((name for name in _ENDING if kind != name and _one_letter_off(kind, name)), None)
    status = fields.get("status")
    if status is None and isinstance(fields.get("superseded_by"), str):
        status = "superseded"
    if kind not in _ENDING and not meant:
        if kind:
            return None, None
        # With no readable type, only an id or a status says that this line is about a note.
        found = known or next(iter(_ID_IN_LINE.findall(text)), "")
        about = status is not None if line.whole else (found or '"status"' in text)
        return None, found if about else None
    if status == "active":
        return None, None
    # One wrong letter is no proof of an end: the note stays, and the line is named.
    if not meant and known and (kind == "tombstone" or isinstance(status, str)):
        names = ("reason", "superseded_by", "held_by", "writer")
        kept = {name: fields[name] for name in names if isinstance(fields.get(name), str)}
        if kind == "change":
            kept["status"] = status
        return {"type": kind, "id": known, "at": _time_or(fields.get("at"), at), **kept}, None
    if "change" in (kind, meant) and "status" not in fields and status is None:
        garbled = any("\ufffd" in str(name) for name in fields)
        if not garbled and (line.whole or any(name in fields for name in _AFTER_STATUS)):
            return None, None
    return None, known


def scan(files: list[Path]) -> tuple[list[Located], list[BadLine]]:
    """Parse every line. Return the records and the bad lines, repaired ones too.

    This reads bytes, because a crash can cut a file inside a character. A bad byte loses its own
    line. Only a newline ends a line, because a text can hold U+2028 and JSON keeps it as it is.
    """
    found: list[Located] = []
    bad: list[BadLine] = []
    for path in files:
        try:
            lines = plainfile.read_bytes(path).split(b"\n")
        except OSError as exc:
            bad.append(BadLine(path, 0, f"{path}: cannot read: {exc}"))
            continue
        at = ""  # of the line before, for a damaged line whose own time cannot be read
        for number, raw in enumerate(lines, start=1):
            if not raw.strip():
                continue
            sha, line = _line_sha(raw), _read_line(raw)
            if line.record is not None:
                if line.mended and line.record["type"] != "fact":
                    line.record["at"] = _time_or(line.record.get("at"), at)
                found.append(Located(line.record, path, number, sha, line.mended))
                at = _time_or(line.record.get("at") or line.record.get("learned_at"), at)
                continue
            text = raw.decode("utf-8", errors="replace")
            own, (effects, ended) = _own_id(line, text), _ends(line, text, at)
            bad.append(BadLine(path, number, line.why, text, sha, own, effects, ended))
    return found, bad


def repaired_lines(memdir: Path, located: list[Located]) -> dict[tuple[str, str], set[str]]:
    """(file name, line hash) of each line that `memory repair` settled, with the notes that the
    repair named as ended by it. The tool of 0.6.0 named none, because there no such note ended.

    The tool of 0.3.1 refuses each commit when a fact file holds a record type it does not know, so
    the settlements live beside the fact files. A dev build before that wrote `repair` records.
    """
    done: dict[tuple[str, str], set[str]] = {
        (item.record["file"], item.record["sha"]): set()
        for item in located
        if item.record.get("type") == "repair"
    }
    with contextlib.suppress(OSError):
        for raw in plainfile.read_bytes(memdir / REPAIRS).split(b"\n"):
            with contextlib.suppress(ValueError, TypeError, KeyError, RecursionError):
                row = json.loads(raw)
                done.setdefault((row["file"], row["sha"]), set()).update(row.get("ended") or [])
    return done


def read_located(files: list[Path]) -> tuple[list[Located], list[str]]:
    """Return the records, and one message per bad line that no repair settled."""
    found, bad = scan(files)
    done = repaired_lines(files[0].parent.parent, found) if files else set()
    return found, [b.message for b in bad if (b.path.name, b.sha) not in done]


def read_records(files: list[Path]) -> tuple[list[dict], list[str]]:
    located, errors = read_located(files)
    return [item.record for item in located], errors


def encode(record: object) -> str:
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


def append_records(path: Path, records: list[dict], *, root: Path) -> None:
    """Append records as JSON lines in one write. Earlier bytes never change.

    `root` is the memory folder: no link may stand between it and the file."""
    payload = "".join(encode(r) + "\n" for r in records).encode("utf-8")
    path = plainfile.inside(root, path)
    with (
        locked(path.parent / WRITE_LOCK, WRITE_LOCK_FLOOR, root=root),
        plainfile.open_write(path, "ab", follow=False) as fh,
    ):
        size = fh.seek(0, os.SEEK_END)
        if size:
            with os.fdopen(plainfile.open_fd(path), "rb") as check:
                check.seek(size - 1)
                if check.read(1) != b"\n":
                    payload = b"\n" + payload
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())


_held: set[Path] = set()


@contextlib.contextmanager
def locked(path: Path, floor: float = 0, *, root: Path) -> Iterator[None]:
    """Hold an exclusive lock on a lock file while the block runs (no lock on Windows).

    A block inside a block of the same lock does not lock again, because flock would wait on itself.
    `root` is the memory folder: no link may stand between it and the lock file.
    """
    if path in _held:
        yield
        return
    plainfile.inside(root, path.parent).mkdir(parents=True, exist_ok=True)
    with plainfile.open_write(plainfile.inside(root, path), "ab", follow=False) as fh:
        _lock(fh, path, floor)
        _held.add(path)
        try:
            yield
        finally:
            _held.discard(path)
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_UN)


@contextlib.contextmanager
def changing(path: Path) -> Iterator[None]:
    """Hold a lock from the read of a file outside the memory folder to its write.

    The lock is on the folder of the file, so it leaves no file behind. Only this tool takes it:
    an app or a person that writes the file at the same moment does not wait. A folder that
    cannot be locked, such as one on some network disks, gets no lock (and none on Windows).
    """
    folder = Path(os.path.realpath(path)).parent  # `resolve` raises for a loop on Python 3.12
    if fcntl is None or folder in _held:
        yield
        return
    fd = _lock_folder(folder, path)
    _held.add(folder)
    try:
        yield
    finally:
        _held.discard(folder)
        if fd is not None:
            os.close(fd)


def _lock_folder(folder: Path, path: Path) -> int | None:
    # O_NONBLOCK: a pipe in the place of the folder must not wait.
    wait = max(min(LOCK_WAIT, deadline.left()), 0)
    end = time.monotonic() + wait
    while True:
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NONBLOCK)
        except OSError:
            return None  # the read or the write names the problem
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # An uninstall can have removed the folder, and an install can have made a new one.
            if os.path.exists(folder) and os.path.samestat(os.fstat(fd), os.stat(folder)):
                return fd
            os.close(fd)
            if not folder.exists():
                return None
        except BlockingIOError:
            os.close(fd)
            if time.monotonic() >= end:
                raise TimeoutError(
                    f"{path} is in use by another memory command, and the wait ended after "
                    f"{wait:.0f} s. The file did not change. Run the same command again."
                ) from None
            time.sleep(0.02)
        except OSError:
            os.close(fd)
            return None


def write_lock(memdir: Path):
    """The lock of every write to the fact files of one memory."""
    return locked(memdir / "facts" / WRITE_LOCK, WRITE_LOCK_FLOOR, root=memdir)


def drop_id(memdir: Path, fact_id: str) -> int:
    """Rewrite each fact file without the lines for fact_id. Return how many lines went.

    The files are read inside the lock, so a fact that an add wrote a moment ago stays.
    """

    def is_gone(raw: bytes) -> bool:
        """A line goes by its own id. A link to fact_id does not make it a line of fact_id."""
        if fact_id.encode() not in raw and b"\\" not in raw:
            return False
        return _own_id(_read_line(raw), raw.decode("utf-8", errors="replace")) == fact_id

    return _drop_lines(memdir, is_gone)


def drop_line(memdir: Path, sha: str, instead: dict[str, list[dict]]) -> int:
    """Rewrite each fact file without the lines with this hash, the hash that `scan` gives.

    `instead` holds, by file name, the records that take the place of the last such line. In that
    place they count before and after the same records as the line did, also in one second."""
    return _drop_lines(memdir, lambda raw: _line_sha(raw) == sha, instead)


def _drop_lines(
    memdir: Path, is_gone: Callable[[bytes], bool], instead: dict[str, list[dict]] | None = None
) -> int:
    with write_lock(memdir):
        # The copy that a stopped purge left can hold a text that is purged now. Only a purge makes
        # such a file, and only under this lock.
        for left in plainfile.files_in(memdir, memdir / "facts", ".*"):
            if PURGE_COPY.fullmatch(left.name):
                left.unlink()
        return sum(
            _rewrite(plainfile.inside(memdir, path), is_gone, (instead or {}).get(path.name, []))
            for path in fact_files(memdir)
        )


def _rewrite(path: Path, is_gone: Callable[[bytes], bool], instead: list[dict]) -> int:
    lines = list(io.BytesIO(plainfile.read_bytes(path)))
    gone = {at for at, raw in enumerate(lines) if is_gone(raw)}
    if not gone:
        return 0
    whole = "".join(encode(record) + "\n" for record in instead).encode("utf-8")
    last = max(gone)
    kept = [whole if at == last else raw for at, raw in enumerate(lines) if at not in gone - {last}]
    plainfile.write_bytes(path, b"".join(kept), follow=False)
    return len(gone)
