"""Read or write a file of a project or of the memory folder. It can be a pipe or a device.

The open of a pipe waits for the other end, and none comes, so `mkfifo CLAUDE.md` made
`memory status` wait for ever, and a pipe at `.auto-tidy-state.json` did the same to each
session start. A read of a device such as /dev/zero never ends. So each open here uses
O_NONBLOCK, and only a regular file is read or written. A caller that must not read a big
file gives a `limit`. For a regular file the result is the same as `Path.read_text`,
`Path.read_bytes`, `Path.write_text`, `Path.write_bytes` or `Path.open`. But `write_text` and
`write_bytes` never empty a file first, so a failed write leaves the old text.
"""

from __future__ import annotations

import contextlib
import errno
import io
import os
import secrets
import stat
from pathlib import Path
from typing import IO, TextIO

_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_FLAGS = os.O_RDONLY | _NONBLOCK | getattr(os, "O_BINARY", 0)
_WRITE = os.O_WRONLY | os.O_CREAT | _NONBLOCK | getattr(os, "O_BINARY", 0)
_NO_LINK = getattr(os, "O_NOFOLLOW", 0)
# The `errors` for a file that a person also writes. A read takes in each byte that is not UTF-8,
# and a write puts the same byte back.
KEEP_BYTES = "surrogateescape"


def is_utf8(text: str) -> bool:
    """False for a text that a read with KEEP_BYTES gave and that holds such a byte."""
    return not any("\udc80" <= char <= "\udcff" for char in text)


def through_link(root: Path | str, path: Path | str) -> bool:
    """True when the path, or a folder between root and it, is a link, or the path is not under
    root. A write or a delete there could land in a tracked file or outside root."""
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return True
    return any(Path(root, *parts[:end]).is_symlink() for end in range(1, len(parts) + 1))


class Linked(OSError):
    """A link stands between a folder and a path in it, or the path is not in the folder."""


def inside(root: Path | str, path: Path | str) -> Path:
    """The path, when no link stands from root down to it, the path included.

    A repo can bring a link into the memory folder, so each write, delete and walk there takes
    its path from here: then it changes nothing outside root. Else this raises Linked.
    """
    if through_link(root, path):
        raise Linked(
            f"{str(path)!r} is a link, or under a link, in {str(root)!r}. Not changed. The tool "
            "writes no file through a link in the memory folder, because a repo can bring such a "
            "link. To keep the memory on another disk, move the whole memory folder there and "
            "point `memory init --path` or MEMORY_DIR at it, or replace the link with the folder "
            "that it leads to."
        )
    return Path(path)


def files_in(root: Path | str, folder: Path | str, pattern: str = "*") -> list[Path]:
    """The regular files in folder that match pattern, for a prune to remove. A link is no
    such file. Empty when the folder is missing or a link stands from root down to it."""
    if through_link(root, folder) or not Path(folder).is_dir():
        return []
    return [p for p in sorted(Path(folder).glob(pattern)) if p.is_file() and not p.is_symlink()]


class NotPlain(OSError):
    """Not a regular file (a pipe, a device, a folder or a socket), or bigger than the limit."""


def open_fd(path: Path | str, follow: bool = True) -> int:
    """An open file descriptor of a regular file. With follow=False, a link is refused."""
    fd = os.open(path, _FLAGS | (0 if follow else _NO_LINK))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotPlain(f"not a regular file: {path}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_fd(fd: int, limit: int | None = None) -> bytes:
    """The bytes of an open regular file, at most `limit` (None: all). It closes fd."""
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise NotPlain("not a regular file")
        data = fh.read(None if limit is None else limit + 1)
    if limit is not None and len(data) > limit:
        raise NotPlain(f"bigger than {limit} bytes")
    return data


def read_bytes(path: Path | str, limit: int | None = None, follow: bool = True) -> bytes:
    return read_fd(open_fd(path, follow), limit)


def read_text(
    path: Path | str,
    encoding: str | None = None,
    errors: str | None = None,
    limit: int | None = None,
    follow: bool = True,
) -> str:
    """As `Path.read_text`, with its line ends: each \\r\\n and \\r reads as \\n."""
    data = read_bytes(path, limit, follow)
    with io.TextIOWrapper(io.BytesIO(data), encoding=encoding, errors=errors) as text:
        return text.read()


def open_text(path: Path | str, encoding: str | None = None, errors: str | None = None) -> TextIO:
    """As `Path.open` for reading text."""
    return open(open_fd(path), encoding=encoding, errors=errors)


def free_copy(path: Path, data: bytes) -> Path:
    """Write data to the first free name of `NAME.bad`, `NAME.bad.2` and so on, and return it. The
    system refuses a name that is taken, so two programs at once never write over a copy. A copy
    that already holds the same bytes is enough."""
    number = 1
    while True:
        kept = path.with_name(f"{path.name}.bad" + (f".{number}" if number > 1 else ""))
        number += 1
        try:
            fd = os.open(kept, _WRITE | os.O_EXCL | _NO_LINK, 0o600)
        except FileExistsError:
            with contextlib.suppress(OSError):
                if not kept.is_symlink() and read_bytes(kept) == data:
                    return kept
            continue
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        return kept


def set_aside(path: Path, shown: str) -> str | None:
    """Move a file that is not UTF-8 to a free name beside it, and return a line that says so.
    So a generated file can be written again, and no byte of the damaged one is lost.

    `shown` is how the line names the file."""
    try:
        data = read_bytes(path)
        data.decode("utf-8")
        return None
    except OSError:
        return None
    except UnicodeDecodeError:
        pass
    kept = free_copy(path, data)
    with contextlib.suppress(FileNotFoundError):  # another program can have moved it
        if read_bytes(path) == data:
            path.unlink()
    return (
        f"note: {shown} had a byte that is not UTF-8. It is now {kept.name} in the same folder, "
        "unchanged. Read it if you wrote in it, then delete it."
    )


def open_write_fd(
    path: Path | str,
    append: bool = False,
    follow: bool = True,
    new: bool = False,
    perms: int = 0o666,
) -> int:
    """An open file descriptor to write a regular file, made when it is missing.

    The open does not wait: a pipe with no reader fails with ENXIO, and a pipe with a reader, a
    device or a folder is refused before a byte is written. Without append the file is emptied,
    after that check. With new=True a file that exists is refused (FileExistsError).
    """
    flags = (
        _WRITE
        | (os.O_APPEND if append else 0)
        | (0 if follow else _NO_LINK)
        | (os.O_EXCL if new else 0)
    )
    fd = os.open(path, flags, perms)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotPlain(f"not a regular file: {path}")
        if not append:
            os.ftruncate(fd, 0)
        if _NONBLOCK:
            os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_write(
    path: Path | str,
    mode: str = "w",
    encoding: str | None = None,
    errors: str | None = None,
    follow: bool = True,
    new: bool = False,
    perms: int = 0o666,
) -> IO:
    """As `Path.open` with mode "w", "a", "wb" or "ab"."""
    fd = open_write_fd(path, "a" in mode, follow, new, perms)
    return open(fd, mode, encoding=encoding, errors=errors)


def write_text(
    path: Path | str,
    data: str,
    encoding: str | None = None,
    errors: str | None = None,
    *,
    follow: bool = True,
    perms: int | None = None,
) -> int:
    """As `Path.write_text`, but the old text stays when the write fails. See `write_bytes`."""
    raw = io.BytesIO()
    text = io.TextIOWrapper(raw, encoding=encoding, errors=errors)
    text.write(data)
    text.flush()
    write_bytes(path, raw.getvalue(), follow=follow, perms=perms)
    return len(data)


def write_bytes(
    path: Path | str, data: bytes, *, follow: bool = True, perms: int | None = None
) -> int:
    """As `Path.write_bytes`, but the old bytes stay when the write fails.

    The new bytes go to a file beside the old one, which then takes its place. So no reader sees an
    empty file or half of one. A link stays a link, and the file that it leads to changes. The
    file keeps its rights, or gets `perms`. An error names the file.

    A file with a second name (a hard link), one whose owner this user cannot set, and one in a
    folder that takes no new file are written in place, or the other name would keep the old
    text. There an error puts the old bytes back, but a kill can leave a mix of both.
    """
    target = Path(os.path.realpath(path)) if follow else Path(path)
    try:
        info = _writable(target, follow)
        shared = info is not None and info.st_nlink > 1
        if shared or not _swap(target, data, info, perms):
            _overwrite(target, data, follow, perms)
    except NotPlain:
        raise
    except OSError as exc:
        exc.filename, exc.filename2 = str(path), None
        if exc.errno is None:
            raise
        raise OSError(exc.errno, exc.strerror, str(path)) from exc
    return len(data)


def _writable(target: Path, follow: bool) -> os.stat_result | None:
    """The state of a regular file that this user can write. None when there is no file."""
    flags = os.O_WRONLY | _NONBLOCK | getattr(os, "O_BINARY", 0) | (0 if follow else _NO_LINK)
    try:
        fd = os.open(target, flags)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(info.st_mode):
        raise NotPlain(f"not a regular file: {target}")
    return info


def _swap(target: Path, data: bytes, info: os.stat_result | None, perms: int | None) -> bool:
    """Put a new file in the place of target. False when only a write in place can work."""
    temp = target.with_name(f".cairnkit-{secrets.token_hex(8)}.tmp")
    wanted = stat.S_IMODE(info.st_mode) if perms is None and info is not None else perms
    # Only this user can read it until it has the owner and the group of the old file.
    start = 0o666 if wanted is None else wanted & 0o600
    try:
        fd = os.open(temp, _WRITE | os.O_EXCL | _NO_LINK, start)
    except PermissionError:
        if info is None:
            raise
        return False
    try:
        with open(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if info is not None and not _same_rights(target, temp, info):
            os.unlink(temp)
            return False
        if wanted is not None:
            os.chmod(temp, wanted)
        try:
            os.replace(temp, target)
        except OSError as exc:
            if info is None or exc.errno not in (errno.EBUSY, errno.EACCES, errno.EPERM):
                raise
            os.unlink(temp)
            return False
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise
    return True


def _same_rights(old: Path, new: Path, info: os.stat_result) -> bool:
    """Give new the owner and, on Linux, the attributes and the access list of old. On a Mac,
    Finder tags and access lists are lost, because Python cannot copy them."""
    made = os.stat(new)
    try:
        if (made.st_uid, made.st_gid) != (info.st_uid, info.st_gid):
            os.chown(new, info.st_uid, info.st_gid)
    except OSError:
        return False
    if hasattr(os, "listxattr"):
        with contextlib.suppress(OSError):
            for name in os.listxattr(old):
                with contextlib.suppress(OSError):
                    os.setxattr(new, name, os.getxattr(old, name))
    return True


def _overwrite(target: Path, data: bytes, follow: bool, perms: int | None) -> None:
    """Write in place. The file is not emptied first, and an error puts the old bytes back."""
    old = read_bytes(target, follow=follow)
    flags = os.O_WRONLY | _NONBLOCK | getattr(os, "O_BINARY", 0) | (0 if follow else _NO_LINK)
    with open(os.open(target, flags), "wb", buffering=0) as fh:
        try:
            _put(fh, data)
        except BaseException:
            _put(fh, old)
            raise
        if perms is not None:
            os.chmod(target, perms)


def _put(fh: IO[bytes], data: bytes) -> None:
    fh.seek(0)
    rest = memoryview(data)
    while rest:
        rest = rest[fh.write(rest) :]
    fh.truncate(len(data))
    os.fsync(fh.fileno())
