"""`memory instructions`: a short block of rules for agents, and a writer for it."""

from __future__ import annotations

import contextlib
from pathlib import Path

from cairnkit import markers, plainfile
from cairnkit.discover import CAPTURE_GUIDE
from cairnkit.rules import DEFAULT_RULES
from cairnkit.schema import BASES, KINDS
from cairnkit.selection import clean_path
from cairnkit.store import changing

START = "<!-- cairnkit:start -->"
END = "<!-- cairnkit:end -->"
# The markers before the rename. A block found with them is replaced by a new one.
PAIRS = ((START, END), ("<!-- project-memory:start -->", "<!-- project-memory:end -->"))

TEXT = """\
## Project memory

This project has a private memory outside the repo. `memory load` names its folder and
prints the facts for this session. A connected agent tool runs it by itself. If its output
is not in your context, run it. Read it before you work.

### Write a fact

{guide}

Only the text is required. A stop blocks once to ask this when the work changed or the owner stated
something and no fact followed. Options: `--kind`, `--area NAME`, `--basis`, `--source`.
Kinds: {kinds}. Basis: {bases}.
Basis defaults to `guess`. Source defaults to `session:` and today's date. Other sources:
commit:HASH, file:PATH, pr:N, person:ROLE.

### The rest

- **Look before you add.** Run `memory search WORDS` first. If a fact already says
  it, use `--supersedes ID`. `memory add` refuses text that looks like a secret. It
  does not refuse a repeat: it supersedes the same text by itself. It writes a near
  repeat, in another case or plural too, and flags the pair; an agent task
  (`proposals/tidy-followups.md`) lists the flagged pairs most likely to repeat.
- **Long or short.** Decisions, traps and lessons are long-term (the default).
  Working notes for this branch or task are short-term: add `--short`. They end
  when the branch is merged.
- **Change a fact, do not edit it.**
  A newer fact replaces it (superseded): `memory add "..." --supersedes ID --reason "..."`.
  It stopped being true: `memory change ID --status expired --reason "..."`.
  It was never true: `memory change ID --status wrong --reason "..."`.
  A tracked file (a skill, CLAUDE.md, a lint) now holds it: `memory change ID --status promoted
  --held-by FILE --reason "..."`. Not `expired`: that says it stopped being true. Name more IDs to
  change them all. A fact that a person stated ends, moves or is replaced only on the owner's
  yes: the refusal prints the exact text to ask, with the question ("End ID?") last.
  A short-term note is still true later: `memory keep ID`.
- **Project ADRs.** When the load lists project ADR folders, read the ADRs there before you
  decide, cite the file, and do not copy an ADR into a fact. When you commit work that a lasting
  decision shaped, and other contributors must follow that decision, write a draft ADR in the
  form of the newest one, with no private context, and do not commit it. With no folder, the
  draft is `docs/decisions/0001-SLUG.md` in MADR form. Run `memory change ID --status promoted
  --held-by DRAFT --reason "..."` and ask what it prints. On a no, delete the draft.
- **Pin, link, tidy.** `memory add "..." --pinned` loads a fact in each session.
  `memory change ID --link related:OTHER` links two facts. `memory tidy` lists what to clean.
- **Look before you try.** `memory search WORDS --all` shows old facts with the
  reason they ended. Use it to answer "did we try this before?".
- **Basis.** Write `seen` only for what you observed, and `told` for what a person
  said. Leave it out, or write `guess`, for a conclusion.
  A rule that an agent writes loads as data, unless the owner stated it and you add `--basis told`.
  A rule the owner stated: `memory add "TEXT" --kind rule --basis told`, in the turn where the
  owner typed it, picked an option whose label states it, or said yes to your closing question
  that states it. Word option labels and that question as the rule. To ask several things at
  once, end your message with a numbered list, one ask per line, each opening with "Shall I"
  and ending in "?" ("1. Shall I save the rule: ...?"), or the exact ask that memory printed
  ("End ID?"). Ask a decision as "Shall I <your recommended default>?", with the other way after
  it in brackets: "Shall I narrow the sidebar? (Or I leave it at 14 px.)". A to-do for the
  owner ("rotate the token", "check on your iPhone") is no ask and saves nothing.
  The owner can answer "yes", "1-3" or "all but 2". Save each approved item's words, never the
  reply. A told fact holds the owner's words alone; save your own context in a second fact
  with --basis seen. A reply such as "3" or "both" is no told fact: save your reading of it with
  --basis seen, and quote the reply in it. The add output says if the claim is confirmed. If
  not, tell the owner, and do not say that it binds.
- **Board.** `memory board` shows the owner what you and your helpers work on, what waits and
  what is done. Keep it true with `memory card`: `add "TITLE" [--start | --backlog]`,
  `start ID`, `block ID --on owner|card ID|helper ID|check CMD|other --why "..."`,
  `done ID [--fact ID]`, `drop ID --why "..."`, `next ID`. Put the id of an open card in a
  helper's description, as `[c-a3f0b1] Build the API`, and the helper joins that card; a helper
  call with no id makes a card. The board holds the queue; `notes/status.md` stays a free note.
- **Never store a secret** (password, key, token, private link) in a fact.
- **Never edit memory files by hand**, except `notes/`. Use the `memory`
  command. Never commit the memory or a link to it.
- **If a repo doc teaches an older memory layout** (read a status file, update notes
  by hand, run an old checker), this block and `memory load` win for the memory. The
  rest of that doc still stands.
- **Subagents.** Some agent tools give a subagent no memory. Put "run `memory load`"
  in each brief.
- **Before you finish**, run `memory check --strict`. Each line says what to do. When a line says
  that it can stay, it stays.

### Rules

The rules live in memory, and `memory load` prints them first. They come from
rule presets (`memory preset list`) and from people. The `commits` preset holds
these rules:

{rules}
"""


def text() -> str:
    return TEXT.format(
        guide=CAPTURE_GUIDE,
        rules="\n".join(f"- {rule}" for rule in DEFAULT_RULES),
        kinds=", ".join(KINDS),
        bases=", ".join(BASES),
    )


def block() -> str:
    return f"{START}\n{text()}{END}\n"


def _read(path: Path) -> str:
    return plainfile.read_text(path, encoding="utf-8", errors=plainfile.KEEP_BYTES)


def _write(path: Path, text: str) -> None:
    plainfile.write_text(path, text, encoding="utf-8", errors=plainfile.KEEP_BYTES)


def other_encoding(text: str) -> bool:
    """True for UTF-16 and the like: UTF-8 rules beside such text make both unreadable. `text` is
    from `_read`, so the mark of UTF-16 at its start is two kept bytes."""
    return "\0" in text or text.startswith(("\udcff\udcfe", "\udcfe\udcff"))


def other_encoding_message(path: Path) -> str:
    return (
        f"{clean_path(path)}: it is not a UTF-8 text (UTF-16 or a NUL byte), so the rules block "
        "cannot go in it. The tool did not change it. Save it as UTF-8, then run "
        "`memory instructions --write-instructions`."
    )


def write_block(path: Path, *, prefix: str = "") -> str:
    """Add or replace the marked block in path. Return what happened."""
    with changing(path):
        return _write_block(path, prefix=prefix)


def _write_block(path: Path, *, prefix: str = "") -> str:
    new = block()
    if not path.exists():
        path.resolve().parent.mkdir(parents=True, exist_ok=True)  # a dangling link: its target
        plainfile.write_text(path, prefix + new, encoding="utf-8")
        return "created"
    old = _read(path)
    if other_encoding(old):
        return "other encoding"
    found, (start_mark, end_mark) = markers.find(old, PAIRS)
    if found == "broken":
        return "broken"
    start, end = old.find(start_mark), old.find(end_mark)
    if found == "ok":
        updated = old[:start] + new + old[end + len(end_mark) :].removeprefix("\n")
        if updated == old:
            return "unchanged"
        _write(path, updated)
        return "updated"
    sep = "" if old.endswith("\n\n") else ("\n" if old.endswith("\n") else "\n\n")
    _write(path, old + sep + new)
    return "appended"


def remove_block(path: Path, dry_run: bool = False) -> str:
    """Remove the one marked block. Hand-written text outside it stays.

    Return missing, broken, unchanged or removed.
    """
    with changing(path):
        return _remove_block(path, dry_run)


def _remove_block(path: Path, dry_run: bool = False) -> str:
    try:
        old = _read(path)
    except OSError:
        return "missing"
    found, (start_mark, end_mark) = markers.find(old, PAIRS)
    if found != "ok" or other_encoding(old):
        return "other encoding" if found == "ok" else found
    start, end = old.find(start_mark), old.find(end_mark)
    updated = old[:start] + old[end + len(end_mark) :].removeprefix("\n")
    if updated == old:
        return "unchanged"
    if not dry_run:
        _write(path, updated)
    return "removed"


def take_back_block(path: Path, checkout: Path, dry_run: bool = False) -> str:
    """Remove the block, and the file when only what the tool wrote around the block is left."""
    from cairnkit import harness_local, rules_target
    from cairnkit.ignore import remove_file, tracked_where_it_is

    if plainfile.through_link(checkout, path) and tracked_where_it_is(path) is not False:
        return "missing"  # a repo tracks that file, so the block in it is not ours to change
    with changing(path):
        result = remove_block(path, dry_run)
        if result != "removed" or dry_run:
            return result
        left = _read(path).strip()
        if left in ("", rules_target.IMPORT, *(t.prefix.strip() for t in harness_local.TARGETS)):
            remove_file(path, checkout)
    return result


def replace_block(path: Path, dry_run: bool = False) -> str:
    """Replace the one marked block in place. Never append.

    Return missing (no file or no markers), broken (a lost marker or two
    blocks), unchanged or updated.
    """
    with changing(path):
        return _replace_block(path, dry_run)


def _replace_block(path: Path, dry_run: bool = False) -> str:
    try:
        old = _read(path)
    except OSError:
        return "missing"
    found, (start_mark, end_mark) = markers.find(old, PAIRS)
    if found != "ok" or other_encoding(old):
        return "other encoding" if found == "ok" else found
    start, end = old.find(start_mark), old.find(end_mark)
    updated = old[:start] + block() + old[end + len(end_mark) :].removeprefix("\n")
    if updated == old:
        return "unchanged"
    if not dry_run:
        _write(path, updated)
    return "updated"


def planned(path: Path) -> str:
    if not path.exists():
        return "create"
    old = _read(path)
    if other_encoding(old):
        return "other encoding"
    found, _ = markers.find(old, PAIRS)
    if found == "ok":
        return "unchanged" if block() in old else "update"
    return "broken" if found == "broken" else "append"


def migrate_shared_blocks(
    project, dry_run: bool = False, checkouts: list[Path] | None = None
) -> tuple[list[str], list[Path]]:
    """Remove a cairnkit block from an untracked CLAUDE.md / AGENTS.md. Leave hand-written text.

    A tracked file is never changed. It gets a note, and the block goes to the local file.
    Return (step messages, broken paths).
    """
    from cairnkit import rules_target
    from cairnkit.ignore import NO_ANSWER, git_tracks, tracked_where_it_is

    steps: list[str] = []
    broken: list[Path] = []
    current = f" {rules_target.LOCAL} holds the current rules."
    with contextlib.suppress(OSError):
        if other_encoding(_read(project.root / rules_target.LOCAL)):
            current = ""  # no command writes the rules there
    for checkout in checkouts if checkouts is not None else [project.root]:
        for name in rules_target.SHARED:
            path = checkout / name
            if not path.is_file() or rules_target.is_loop(path):
                continue
            if not rules_target.holds_block(path):
                continue
            linked = path.is_symlink() and tracked_where_it_is(path)
            here = git_tracks(project, name, checkout)
            if None in (linked, here) and True not in (linked, here):
                steps.append(f"skip {path}: {NO_ANSWER}. It stays as it is.")
                continue
            if linked or here:
                shown = f"{name} (a link to {path.resolve()})" if linked else name
                steps.append(
                    f"note: tracked {shown} holds an old cairnkit block. The tool does not "
                    f"change a tracked file.{current}"
                    if checkout == project.root
                    else f"note: {path} is tracked by git and holds an old cairnkit block. The "
                    "tool does not change a tracked file. Take the block out by hand."
                )
                continue
            result = remove_block(path, dry_run=dry_run)
            if result == "broken":
                broken.append(path)
            elif result == "removed":
                steps.append(f"remove the rules block from {path}")
            elif result == "other encoding":
                steps.append(f"skip {other_encoding_message(path)}")
    return steps, broken


def _tracked_link(project, rel: str) -> str | None:
    """The first folder or file in rel that is a link that git tracks. The repo brought that
    link, so a write through it can land in a tracked file or out of the repo. A link that the
    owner made is not tracked, and it stays usable."""
    from cairnkit.ignore import is_tracked

    parts = Path(rel).parts
    for end in range(1, len(parts) + 1):
        sub = "/".join(parts[:end])
        if (project.root / sub).is_symlink() and is_tracked(project, sub):
            return sub
    return None


def write_instructions(project, mode: str, file: str | None, dry_run: bool) -> int:
    """Write the block to an untracked local file. Never write a tracked rules file."""
    from cairnkit import harness_local, rules_target
    from cairnkit.ignore import NO_ANSWER, exclude, is_tracked, tracked_where_it_is

    said = "would " if dry_run else ""
    root = project.root
    if mode == "shared":
        print(
            "error: shared rules blocks are no longer written into tracked CLAUDE.md or "
            "AGENTS.md. Use --write-instructions (local). It writes CLAUDE.local.md and "
            "changes no tracked file."
        )
        return 1
    looped = rules_target.loops(root, file)
    for name in looped:
        print(f"error: {name} is a symlink loop. Remove or fix the link. Nothing was written.")
    if looped:
        return 1
    here = rules_target.present(root)
    found = ", ".join(here) if here else "none of " + ", ".join(rules_target.LOOKED_AT)
    if rules_target.same_file(root):
        found += " (CLAUDE.md and AGENTS.md are the same file)"
    print("found: " + found)

    migrate_steps, broken = migrate_shared_blocks(project, dry_run)
    for step in migrate_steps:
        print(said + clean_path(step))
    for path in broken:
        print(markers.broken_message(path, "memory instructions --write-instructions"))
    if broken:
        return 1

    if file:
        rel, why = file, f"--instructions-file: the block goes to {clean_path(file)}."
    else:
        rel, why = (
            rules_target.LOCAL,
            f"Local mode: the block goes to {rules_target.LOCAL}, kept out of git.",
        )
    print(why)
    target = root / rel
    if is_tracked(project, rel):
        print(
            f"error: {clean_path(rel)} is tracked by git; pick an untracked file with "
            "--instructions-file"
        )
        return 1
    linked = _tracked_link(project, rel)
    if linked:
        print(
            f"error: {clean_path(linked)} is a link that git tracks. Nothing was written. "
            "Pick an untracked file with --instructions-file."
        )
        return 1
    tracked = plainfile.through_link(root, target) and tracked_where_it_is(target)
    if tracked is None:
        print(f"error: {clean_path(target)}: {NO_ANSWER}. Nothing was written. Run it again.")
        return 1
    if tracked:
        print(
            f"error: {clean_path(rel)} is a link to {clean_path(target.resolve())}, which is "
            "tracked by git. "
            "Nothing was written. Remove the link, or pick another untracked file."
        )
        return 1
    result = planned(target) if dry_run else write_block(target)
    if result == "broken":
        print(markers.broken_message(target, "memory instructions --write-instructions"))
        return 1
    if result == "other encoding":
        print(f"error: {other_encoding_message(target)}")
        return 1
    print(f"{said}{result} the rules block in {clean_path(target)}")
    if rules_target.needs_import(root, rel):
        if not dry_run:
            rules_target.add_import(target)
        print(
            f"{said}add {rules_target.IMPORT} at the top of {clean_path(rel)}. Claude Code skips "
            f"AGENTS.md when {clean_path(rel)} exists, so the import makes it load both."
        )
    written = [rel]
    if not file:
        for harness in harness_local.TARGETS:
            path = root / harness.rel
            if is_tracked(project, harness.rel):
                print(f"note: {harness.rel} is tracked; skipped the {harness.harness} local copy")
                continue
            linked = _tracked_link(project, harness.rel)
            if linked:
                print(
                    f"note: {clean_path(linked)} is a link that git tracks; "
                    f"skipped the {harness.harness} local copy"
                )
                continue
            tracked = plainfile.through_link(root, path) and tracked_where_it_is(path)
            if tracked is None:
                print(f"note: skipped the {harness.harness} local copy: {NO_ANSWER}")
                continue
            if tracked:
                print(
                    f"note: {harness.rel} links to tracked {clean_path(path.resolve())}; "
                    f"skipped the {harness.harness} local copy"
                )
                continue
            if planned(path) == "other encoding":
                print(f"note: skipped the {harness.harness} copy. {other_encoding_message(path)}")
                continue
            prefix = "" if path.exists() else harness.prefix
            action = planned(path) if dry_run else write_block(path, prefix=prefix)
            if action == "broken":
                print(markers.broken_message(path, "memory instructions --write-instructions"))
                return 1
            print(f"{said}{action} the rules block in {clean_path(path)} ({harness.harness})")
            written.append(harness.rel)
    if not dry_run:
        from cairnkit.refresh import record

        for name in written:
            record(project, None, name)
    exclude_lines = list(dict.fromkeys(written))
    for step in exclude(project, exclude_lines, dry_run):
        print(said + clean_path(step))
    old = root / rules_target.OLD_LOCAL
    if rel != rules_target.OLD_LOCAL and rules_target.holds_block(old):
        print(
            f"note: {rules_target.OLD_LOCAL} holds an old rules block. The local block now goes to "
            f"{rules_target.LOCAL}. You can remove {rules_target.OLD_LOCAL} by hand. "
            "`memory init --refresh` still updates it until then."
        )
    return 0
