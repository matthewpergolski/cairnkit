"""Before a shell command of an agent: a command that would forge the owner's evidence.

A process of the same user can write any file of the memory, so code inside `memory` cannot stop
it. The agent tool's shell is the boundary that cairnkit can see: its before-shell hook refuses a
command that would

- run a cairnkit hook by hand (`memory hook prompt`, `python -m cairnkit hook`), which is how a
  fake owner prompt or a fake answer to an agent question gets in;
- change or remove an agent marker of the environment (see MARKERS) and run `memory`, which is how
  an agent's `told` claim would bind as the owner's own words at a terminal;
- write into the memory folder's `facts/` or `.sessions/` (a redirect, `tee`, `cp`, `mv`,
  `sed -i`, a script that writes a file).

The data shape. A command line splits into steps (beforeshell._parts). The words of a step lose
their settings (`NAME=value`) and wrappers (`env`, `sudo`, `uv run`, ...); what is left is the
program and its arguments. `bash -c` and `python -c` scripts are read as well. A heredoc body is
not a step, so a script fed by a heredoc is caught only by the plain-text checks at the end.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from pathlib import PurePath

from cairnkit.beforeshell import RUN_AS, SETTING, _parts
from cairnkit.owner_evidence import SESSION_ENV
from cairnkit.skills import AGENT_SHELL_MARKERS, MARKERS

# Each variable that tells cairnkit an agent runs it, or which session it is in.
AGENT_ENV = frozenset(
    {*AGENT_SHELL_MARKERS, *SESSION_ENV, *(name for names in MARKERS.values() for name in names)}
)
PROGRAMS = frozenset({"memory", "cairnkit"})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
# The options that take a value, in the form of RUN_AS: the short ones, and the long ones.
_NONE: tuple[str, frozenset[str]] = ("", frozenset())
PLAIN_WRAPPERS = {
    **RUN_AS,
    "nice": ("n", frozenset({"--adjustment"})),
    "time": ("fo", frozenset({"--format", "--output"})),
    "exec": ("a", frozenset()),
    "command": _NONE,
    "nohup": _NONE,
    "builtin": _NONE,
}
UV_OPTIONS = ("p", frozenset({"--with", "--with-editable", "--with-requirements", "--from",
                              "--python", "--project", "--directory", "--package", "--group",
                              "--extra", "--env-file"}))  # fmt: skip
SHELL_OPTIONS = ("oO", frozenset({"--rcfile", "--init-file"}))
PYTHON_OPTIONS = ("mcWX", frozenset({"--check-hash-based-pycs"}))
# `cp -t DIR FILE`: the folder comes first. `rsync -t` keeps times, and has no folder.
COPY_OPTIONS = ("tSmog", frozenset({"--target-directory", "--suffix", "--mode", "--owner",
                                    "--group"}))  # fmt: skip
_PLUS_OPTION = re.compile(r"\+[A-Za-z]+")
_TAKES_FOLDER = frozenset({"cp", "mv", "install", "ln"})
_PYTHON = re.compile(r"python[\d.]*")
_MODULE = re.compile(r"cairnkit(?:\.cli|\.__main__)?")
_INTERNALS = re.compile(r"\b(?:owner_evidence|note_prompt|note_answer|hookrun)\b")
_ENVIRON = re.compile(r"\benviron\b|\bputenv\b|\bunsetenv\b")
# Words of a script that write a file. A shell step is read for its real write targets instead.
_SCRIPT_WRITES = re.compile(
    r"\b(?:write|write_text|write_bytes|open|dump|rename|replace|copy|copyfile|copytree|move"
    r"|symlink|unlink|remove|touch)\b"
)
_REDIRECT = re.compile(r"^(?:\d+|&)?>>?(?P<target>.*)$")
# A repo seldom holds a `.sessions/` folder, so a bare one is the memory folder's.
_BARE_SESSIONS = re.compile(r"^(?:\./)?\.sessions/")
# Programs whose last argument is where they write, and programs that change each file
# argument: `mv` takes a file out of its folder too.
_TO_LAST = frozenset({"cp", "install", "ln", "rsync"})
_TO_EACH = frozenset({"tee", "touch", "truncate", "rm", "unlink", "mv"})
REFUSED = (
    "memory: this call did not run. It would {what}. Only the owner at a terminal and the agent "
    "tool's hooks may do that, because it decides what counts as the owner's words. Run `memory` "
    "as it is, in this shell, with no change to its environment. If the owner wants a rule to "
    "bind, ask the owner in the chat, and save it after the owner's yes."
)


# An output redirect outside quotes, with the file number or the `&` in front of it.
_REDIRECT_OR_QUOTED = re.compile(
    r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?P<redirect>(?:(?<!\S)\d+|&)?(?<!<)>>?)""", re.DOTALL
)


def _words(text: str) -> list[str]:
    """The words of a step. As in the shell, a redirect starts a word: `a>b` is `a >b`."""
    text = _REDIRECT_OR_QUOTED.sub(lambda m: f" {m[0]}" if m["redirect"] else m[0], text)
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _options(
    words: list[str], valued: tuple[str, frozenset[str]], leading: bool = True
) -> tuple[list[tuple[str, str]], list[str]]:
    """Each option with its value ("" for none), and the words that are left.

    `valued` names the options that take a value: `-u X`, `-uX`, `--user X` or `--user=X`. With
    `leading`, the options end at the first other word, as for a program that runs another one.
    """
    short, long = valued
    words, found, rest = list(words), [], []
    while words:
        word = words.pop(0)
        if word == "--":
            return found, rest + words
        if word == "-" or not word.startswith("-"):
            rest.append(word)
            if leading:
                return found, rest + words
        elif word.startswith("--"):
            name, joined, value = word.partition("=")
            if name in long and not joined and words:
                value = words.pop(0)
            found.append((name, value))
        else:
            for at, letter in enumerate(word[1:], start=2):
                if letter in short:
                    value = word[at:] or (words.pop(0) if words else "")
                    found.append((f"-{letter}", value))
                    break
                found.append((f"-{letter}", ""))
    return found, rest


def _unwrapped(words: list[str]) -> tuple[list[str], set[str]]:
    """The program and its arguments, and the variables that the settings and wrappers change.

    `*` stands for all of them (`env -i`).
    """
    changed: set[str] = set()
    words = list(words)
    while words:
        head = PurePath(words[0]).name
        if SETTING.fullmatch(words[0]):
            changed.add(words.pop(0).split("=", 1)[0])
        elif head in PLAIN_WRAPPERS:
            options, rest = _options(words[1:], PLAIN_WRAPPERS[head])
            if head == "command" and {"-v", "-V"} & {name for name, _ in options}:
                break  # it looks a program up and runs none
            words = rest
            if head == "env":
                changed |= {value for name, value in options if name in ("-u", "--unset")}
                split = [value for name, value in options if name in ("-S", "--split-string")]
                words = [word for value in split for word in _words(value)] + words
                if words[:1] == ["-"]:
                    words.pop(0)
                    changed.add("*")
                if {"-i", "--ignore-environment"} & {name for name, _ in options}:
                    changed.add("*")
        elif head in ("uv", "uvx", "pipx"):
            _, rest = _options(words[1:], UV_OPTIONS)
            if head != "uvx":
                if rest[:1] != ["run"]:
                    break
                _, rest = _options(rest[1:], UV_OPTIONS)
            words = rest
        else:
            break
    return words, changed


def _runs_memory(words: list[str]) -> str | None:
    """The cairnkit subcommand that the words run, `""` for none named, or None for no cairnkit."""
    if not words:
        return None
    head = PurePath(words[0]).name
    if head in PROGRAMS:
        return words[1] if len(words) > 1 else ""
    if _PYTHON.fullmatch(head):
        kind, module, args = _python_runs(words)
        if kind == "-m" and _MODULE.fullmatch(module):
            return args[0] if args else ""
    return None


def _python_runs(words: list[str]) -> tuple[str, str, list[str]]:
    """("-m", module, its arguments) or ("-c", script, its arguments), or empty for neither."""
    options, args = _options(words[1:], PYTHON_OPTIONS)
    kind, value = next((o for o in options if o[0] in ("-m", "-c")), ("", ""))
    return kind, value, args


def _script(words: list[str]) -> tuple[str, str] | None:
    """("shell" or "python", the script) for `bash -c SCRIPT` and `python -c SCRIPT`."""
    if not words:
        return None
    head = PurePath(words[0]).name
    if head in SHELLS:
        # `bash +x` switches an option off, so it reads as `-x`.
        plain = [f"-{w[1:]}" if _PLUS_OPTION.fullmatch(w) else w for w in words[1:]]
        options, args = _options(plain, SHELL_OPTIONS)
        return ("shell", args[0]) if ("-c", "") in options and args else None
    if _PYTHON.fullmatch(head):
        kind, script, _ = _python_runs(words)
        return ("python", script) if kind == "-c" else None
    return None


def _steps(command: str, depth: int = 0) -> Iterable[tuple[list[str], set[str], str]]:
    """(program words, changed variables, kind) for each step, `bash -c` scripts too."""
    for part, _ in _parts(command):
        words, changed = _unwrapped(_words(part.strip()))
        script = _script(words)
        if script and script[0] == "shell" and depth < 3:
            for inner, more, kind in _steps(script[1], depth + 1):
                yield inner, changed | more, kind
        elif script:
            yield words, changed, "python"
        elif words:
            yield words, changed, "plain"


def _memory_paths(memory_dir: str, link: str) -> re.Pattern:
    """Paths in the memory folder's facts/ or .sessions/, named through the folder or its link."""
    names = sorted({re.escape(memory_dir), re.escape(PurePath(memory_dir).name), re.escape(link)})
    return re.compile(rf"(?:{'|'.join(names)})/+(?:facts|\.sessions)(?:/|$)")


def _write_targets(words: list[str]) -> list[str]:
    """The files a plain shell step writes: redirect targets, the destination of cp/tee and the
    like, both ends of `mv`, `dd of=`, and the files of `sed -i` or `perl -i`. `2>/dev/null` and
    `2>&1` write none."""
    targets: list[str] = []
    rest: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        redirect = _REDIRECT.match(word)
        if redirect and not word.startswith("<"):
            target = redirect["target"] or (words[index + 1] if index + 1 < len(words) else "")
            index += 1 if redirect["target"] else 2
            if target and not target.startswith("&") and target != "/dev/null":
                targets.append(target)
            continue
        rest.append(word)
        index += 1
    if not rest:
        return targets
    head, args = PurePath(rest[0]).name, [w for w in rest[1:] if not w.startswith("-")]
    options = _options(rest[1:], COPY_OPTIONS, leading=False)[0] if head in _TAKES_FOLDER else []
    folders = [value for name, value in options if name in ("-t", "--target-directory")]
    targets += folders
    if head in _TO_EACH:
        targets += args
    elif head in _TO_LAST and args and not folders:
        targets.append(args[-1])
    elif head == "dd":
        targets += [w[3:] for w in rest[1:] if w.startswith("of=")]
    elif head in ("sed", "perl") and any(w.startswith("-i") for w in rest[1:]):
        targets += args[1:]
    return targets


def refusal(command: str, memory_dirs: Iterable[str], link: str = "memory-bank") -> str | None:
    """Why the agent may not run this command, or None. See the module text."""
    steps = list(_steps(command))
    changed = set().union(*(step[1] for step in steps)) if steps else set()
    for words, _, _kind in steps:
        if words[0] in ("unset", "export", "declare", "typeset"):
            changed |= {word.split("=", 1)[0] for word in words[1:] if not word.startswith("-")}
    runs = [_runs_memory(words) for words, _, kind in steps if kind == "plain"]
    if "hook" in runs:
        return REFUSED.format(what="run a cairnkit hook by hand")
    marker_change = "*" in changed or bool(changed & AGENT_ENV)
    scripts = " ".join(_python_runs(words)[1] for words, _, kind in steps if kind == "python")
    if any(run is not None for run in runs) and marker_change:
        return REFUSED.format(what="run `memory` with an agent marker changed or removed")
    if "cairnkit" in scripts and (
        _INTERNALS.search(scripts) or _ENVIRON.search(scripts) or "hook" in scripts
    ):
        return REFUSED.format(what="call cairnkit from a script in a way that skips its checks")
    # A script fed to python another way (`python - <<EOF`, a file) that imports the internals.
    runs_python = any(_PYTHON.fullmatch(PurePath(words[0]).name) for words, _, _ in steps)
    if runs_python and "import" in command and _INTERNALS.search(command):
        return REFUSED.format(what="call cairnkit in a way that skips its checks")
    paths = [_memory_paths(str(folder), link) for folder in memory_dirs]
    names = {link, *(PurePath(str(f)).name for f in memory_dirs), *(str(f) for f in memory_dirs)}
    targets: list[str] = []
    inside = False  # after `cd` into the memory folder, a relative target is in it
    for words, _, kind in steps:
        if kind != "plain":
            continue
        if words[0] == "cd" and len(words) > 1:
            inside = any(words[1].rstrip("/").endswith(name) for name in names)
            continue
        for target in _write_targets(words):
            relative = "" if target.startswith("/") else re.sub(r"^(?:\./)+", "", target)
            if _BARE_SESSIONS.match(target) or (
                inside and relative.startswith(("facts/", "facts"))
            ):
                target = f"{link}/{relative}"
            targets.append(target)
    if any(path.search(target) for path in paths for target in targets):
        return REFUSED.format(what="write into the memory folder's facts/ or .sessions/")
    script_text = scripts + (command if runs_python else "")
    if any(path.search(script_text) for path in paths) and _SCRIPT_WRITES.search(script_text):
        return REFUSED.format(what="write into the memory folder's facts/ or .sessions/")
    return None
