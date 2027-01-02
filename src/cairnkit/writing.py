"""`memory add`, `change`, `keep` and `purge`."""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import stat
import sys
from pathlib import Path, PurePosixPath

from cairnkit import deadline, followups, owner_evidence, pending_asks, plainfile
from cairnkit.autotidy import SNIPPET, outranks
from cairnkit.clock import now, parse_time, stamp
from cairnkit.landed import one_work
from cairnkit.memory import Memory
from cairnkit.paths import (
    branch_exists,
    branch_tip,
    branch_tips,
    current_branch,
    default_branch,
    disk_spelling,
    merged_checker,
    repo_path_problem,
    run_git,
    writer_name,
)
from cairnkit.ranking import PREFIX_MIN, forms, index_words, query_terms
from cairnkit.rule_notices import note_change, note_saved
from cairnkit.schema import MAX_FILES, RELS, file_problem, stated, validate_record
from cairnkit.secretscan import (
    ENV_VALUE,
    MASK,
    find_in_closed_fields,
    find_in_record,
    find_secrets,
    has_real_text,
    holds_mask,
    mask,
)
from cairnkit.selection import (
    DATA_LABEL,
    UNCONFIRMED,
    clean,
    clean_path,
    load_text,
    name,
    owner_rule,
    person_said,
)
from cairnkit.similar import analyze, possible_conflicts, repeat_key, similarity
from cairnkit.skills import running_tool
from cairnkit.state import effective_status
from cairnkit.store import append_records, drop_id, drop_line, fact_files, scan, write_lock
from cairnkit.told_match import FACT_ID, lacks, speaks_of_approval

DEFAULT_BASIS = "guess"
REASON_WIDTH = 200
# A fact that opens like an order. In a real project "Never list processes with full command
# lines" went in as a plain fact, and the session start held it back.
RULE_START = re.compile(r"(?i)\s*(?:never|always|do not|don['\u2019]t|must)(?![\w-])")
# A pull request or a branch by name, and its state in the same sentence.
_WORK = (
    r"(?:\b(?:prs?|pull requests?)\s*#?\d+|\bbranch\s+[\w.-]+/[\w.-]+"
    r"|\b(?:fix|feat|feature|chore|release|refactor)/[\w.-]+)"
)
_STATE = (
    r"\b(?:open|draft|merged|pushed|head|review|reviewed|ready|waits?|waiting|pending|accepted"
    r"|committed|passed|next step|at [0-9a-f]{7,40})\b"
)
WORK_STATE = re.compile(rf"(?i){_WORK}[^\n]{{0,120}}?{_STATE}|{_STATE}[^\n.]{{0,60}}?{_WORK}")
DATA_RULE = (
    "This rule loads as data, because an agent wrote it. "
    "If the owner stated it in this turn, the same command with --basis told lifts it."
)
# Stored as text, a mask would take the place of the true word for good.
MASK_COPY = (
    "this text came from a masked load; write the true text with no value, "
    "or leave the fact as it is."
)


class Refused(Exception):
    """The input breaks a rule. Nothing was written."""

    keep_lines = False


class RefusedLines(Refused):
    """A refusal whose lines print as they are: each next line is a command to copy."""

    keep_lines = True


def parse_link(value: str) -> dict:
    rel, sep, target = value.partition(":")
    if not sep or rel not in RELS or not target:
        raise Refused(f"link {value!r} must be <rel>:<id>, rel one of {', '.join(RELS)}")
    return {"rel": rel, "id": target}


def _new_id(memory: Memory, day: str) -> str:
    for _ in range(1000):
        candidate = f"f-{day}-{secrets.token_hex(2)}"
        if candidate not in memory.states:
            return candidate
    raise Refused(f"no free id left for {day}")


def _check_secrets(memory: Memory, *texts: str | None, names: tuple[str | None, ...] = ()) -> None:
    """Refuse a mask or a value that looks secret in each free text that a write stores. A name,
    such as a branch, is read for shapes only, as `find_in_closed_fields` reads it: a branch can
    have the name of a plain word in `.env`."""
    if any(holds_mask(text) for text in texts if text):
        raise Refused(MASK_COPY)
    found = sorted(
        {name for text in texts if text for name in find_secrets(text, memory.env)}
        | {name for text in names if text for name in find_secrets(text)}
    )
    if found:
        raise Refused(
            f"this looks like a secret ({', '.join(found)}); facts must not hold secrets. "
            "Write the fact again and name where the value is, not the value."
        )


def clean_files(root: Path, values: list[str] | None, flag: str = "--files") -> list[str]:
    """The paths of a flag (--files), repo-relative with / between parts, in order and each once.

    A relative path is taken from the repo root. An absolute path must be inside the repo.
    """
    found: list[str] = []
    for value in values or []:
        raw = str(value).strip().replace("\\", "/")
        text = os.path.normpath(raw) if raw else ""
        path = PurePosixPath(text)
        if path.is_absolute():
            for base in (root, root.resolve()):
                with contextlib.suppress(ValueError):
                    path = path.relative_to(base.as_posix())
                    break
        rel = path.as_posix()
        problem = None if text else "is empty"
        if text and (path.is_absolute() or rel == "." or rel.split("/")[0] == ".."):
            problem = "is not inside the repo"
        problem = problem or file_problem(rel)
        if problem:
            raise Refused(f"{flag} {clean(repr(value))}: {problem}. Give paths in the repo.")
        if rel not in found:
            found.append(rel)
    if len(found) > MAX_FILES:
        raise Refused(f"--files names {len(found)} paths; the limit is {MAX_FILES}")
    return found


def _need_fact(memory: Memory, fact_id: str) -> dict:
    state = memory.fact(fact_id)
    if state is None:
        raise Refused(f"no fact with id {clean(mask(fact_id, memory.env))}")
    return state


def _check_links(memory: Memory, links: list[dict]) -> None:
    for link in links:
        _need_fact(memory, link["id"])


def _validated(record: dict) -> dict:
    problems = validate_record(record)
    if problems:
        raise Refused("; ".join(problems))
    return record


def _refresh_followups(memory: Memory, records: list[dict] | None = None) -> None:
    """Keep the tidy task file true to the facts. A failure here never fails a write."""
    is_merged = merged_checker(memory.project.root)
    with contextlib.suppress(Exception):
        memory.reload()
        followups.refresh(memory, is_merged=is_merged)
    if records:
        print_dependents(memory, records, is_merged)


def _scope(args) -> str:
    """An end date or an end branch makes a note short-term, with or without --short."""
    return "short" if args.short or args.expires or args.until_merged is not None else "long"


def _no_end_event(memory: Memory, fact: dict, cuts: int) -> str | None:
    """Why nothing will end this short note by itself, or None when something will."""
    if fact["scope"] != "short" or fact.get("expires_at"):
        return None
    if not memory.project.is_git:
        return "this folder is not in git"
    branch = fact.get("until_branch_merged")
    if not branch:
        no_answer = deadline.git_cuts() > cuts
        return (
            "git did not answer, so no branch is known" if no_answer else "this is a detached HEAD"
        )
    base = default_branch(memory.project.root)
    if not base:
        return None if deadline.git_cuts() > cuts else "this repo has no default branch"
    return f"{branch} is the default branch" if branch == base else None


def _is_peer(state: dict, args, moment, is_merged) -> bool:
    """An active fact of the same kind and scope as the new one."""
    return (
        state.get("status") != "purged"
        and state.get("kind", "fact") == args.kind
        and state["scope"] == _scope(args)
        and effective_status(state, moment, is_merged)[0] == "active"
    )


def _find_repeat(memory: Memory, args, moment, is_merged) -> dict | None:
    """The newest active fact of the same kind and scope that has the same text."""
    key = repeat_key(args.text)
    same = [
        state
        for state in memory.states.values()
        if repeat_key(state.get("text", "")) == key and _is_peer(state, args, moment, is_merged)
    ]
    return max(same, key=lambda state: state.get("learned_at", ""), default=None)


def _find_similar(memory: Memory, args, moment, is_merged) -> tuple[dict, float] | None:
    """The best active fact of the same kind and scope with similar words, not the same text."""
    key = repeat_key(args.text)
    words = analyze(args.text)
    best: tuple[tuple, dict] | None = None  # (score, learned_at), state
    for state in memory.states.values():
        text = state.get("text", "")
        score = None if repeat_key(text) == key else similarity(words, analyze(text))
        if score is None or not _is_peer(state, args, moment, is_merged):
            continue
        rank = (score, state.get("learned_at", ""))
        if best is None or rank > best[0]:
            best = (rank, state)
    return None if best is None else (best[1], best[0][0])


def _retired_match(memory: Memory, args, moment, is_merged) -> tuple[dict, str, str | None] | None:
    """The newest retired fact of the same kind with the new words: (state, status, reason)."""
    key = repeat_key(args.text)
    best = None
    for state in memory.states.values():
        if state.get("status") == "purged" or state.get("kind", "fact") != args.kind:
            continue
        if key != repeat_key(state["text"]):
            continue
        status, reason = effective_status(state, moment, is_merged)
        if status not in ("expired", "wrong", "superseded"):
            continue
        if best is None or (state.get("learned_at", ""), state["id"]) > best[0]:
            best = ((state.get("learned_at", ""), state["id"]), state, status, reason)
    return None if best is None else best[1:]


_WORD = re.compile(r"[\w'-]+")
_LABEL_AT_END = re.compile(r"\S+\s*[=:]\s*$")
_ENV_MASK = re.compile(rf"\[secret: (?:[A-Z][A-Z0-9_]{{0,39}}|{ENV_VALUE})\]")


def _items(text: str) -> list[tuple[str, bool]]:
    """The case-folded words and masks of a masked text, in order, each with whether a clean
    copy may drop it: only a mask of a built-in shape may go, with its label just before it. A
    `.env` mask is a word like any other."""
    items, start = [], 0
    for found in MASK.finditer(text):
        part, shape = text[start : found.start()], not _ENV_MASK.fullmatch(found[0])
        label = _LABEL_AT_END.search(part) if shape else None
        cut = label.start() if label else len(part)
        items += [(word.casefold(), False) for word in _WORD.findall(part[:cut])]
        items += [(word.casefold(), True) for word in _WORD.findall(part[cut:])]
        items.append((found[0], shape))
        start = found.end()
    return items + [(word.casefold(), False) for word in _WORD.findall(text[start:])]


def _clean_copy(memory: Memory, old: str, new: str) -> bool:
    """The new text is the old masked text with only secret shapes (and their labels) taken out:
    no word added, dropped or changed."""
    words = [word for word, _ in _items(mask(new, memory.env))]
    at = 0
    for word, may_go in _items(old):
        if at < len(words) and words[at] == word:
            at += 1
        elif not may_go:
            return False
    return at == len(words)


def _inherit(args, old: dict, clean_copy: bool) -> None:
    """A copy of a masked fact keeps what the fact was. Only a clean copy keeps its basis, an
    owner rule's force, and its end: the agent's flags do not make it lasting or end it."""
    args.kind = old.get("kind", args.kind)
    args.pinned = args.pinned or bool(old.get("pinned"))
    args.area = args.area or old.get("area")
    if clean_copy:
        rule = old.get("kind") == "rule" and owner_rule(old)
        args.basis = "told" if rule else old.get("basis", args.basis)
    if clean_copy and running_tool():
        args.short = old.get("scope") == "short"
        args.expires = old.get("expires_at")
        args.until_merged = old.get("until_branch_merged")
        args.enforced_by = old.get("enforced_by")


def _why_kept(kept: dict, bare: bool) -> str:
    if not bare:
        return "the owner did not approve its replacement in this session"
    return (
        f"the owner's \"replace {kept['id']}\" approves only the owner's own words, not these "
        "(an add with --basis told and the owner's exact sentence replaces it in one step)"
    )


CONFIRM = (
    "If the owner said the new fact, add it with --basis told in the turn where the owner said it."
)


def _told_check(memory: Memory, args) -> owner_evidence.Verdict | None:
    """The check of a `told` claim that an agent makes, or None for no such claim.

    A person at a terminal sets no agent marker, and their word binds as before. A summary loads in
    place of the text, so it must be the owner's words too.
    """
    if args.basis != "told" or not running_tool() or getattr(args, "author", None):
        return None
    verdict = owner_evidence.check_claim(memory, args.text, args.kind)
    summary = getattr(args, "summary", None)
    shown = isinstance(summary, str) and summary.strip() and args.kind != "rule"
    lack = None if verdict.refusal or _asked(verdict) else lacks(args.text)
    if lack and (verdict.bound or lack == "question"):
        refusal = _says_too_little(memory, args, lack, summary if shown else None)
        return owner_evidence.Verdict(False, lack, refusal=refusal) if refusal else verdict
    if verdict.bound and shown and not owner_evidence.check_claim(memory, summary, args.kind).bound:
        return owner_evidence.Verdict(False, "its --summary is no copy of the owner's words")
    return verdict


def _asked(verdict: owner_evidence.Verdict) -> bool:
    """The claim holds the question of a dialog with its pick, so it says what it is about."""
    return verdict.match is not None and verdict.match.asked


def _says_too_little(memory: Memory, args, lack: str, summary: str | None) -> str:
    """Why an agent cannot save the owner's sentence as it is, or "" when its `--summary` says what
    the sentence is about. The load marks that summary as the agent's words."""
    head = f'the told claim "{clean(mask(args.text, memory.env))}"'
    if lack == "question" or lack == "wish":
        what = "only asks" if lack == "question" else "is only a wish for this moment"
        return (
            f"{head} {what}, so it is no note. Nothing was written. If the owner decided "
            "something, save the sentence that says it."
        )
    if lack == "yes":
        return (
            f"{head} says yes to something that it does not name. Nothing was written. Save your "
            "reading with --basis seen, and quote the owner in it."
        )
    if args.kind == "rule":
        return (
            f"{head} does not say alone what the rule is. Nothing was written. Ask the owner: end "
            'your message with "Shall I save the rule: RULE IN ONE FULL SENTENCE?"'
        )
    if summary is None:
        return (
            f"{head} does not say alone what it is about. Nothing was written. Run the same add "
            'with --summary "ONE PLAIN SENTENCE OF WHAT WAS DECIDED". It loads as your words, '
            "with the owner's beside it."
        )
    if speaks_of_approval(summary):
        return (
            "the --summary speaks of an approval, and only the owner's words can. Nothing was "
            "written. Say only what the sentence is about."
        )
    return ""


UNASKED = (
    "memory: the owner's reply picked from a numbered list that held no asks, so it approved "
    "nothing. Save your reading with --basis seen --supersedes {id}, or end your next list with "
    '"Shall I ...?" asks.'
)


def _told_note(verdict: owner_evidence.Verdict, fact: dict) -> str:
    """What the agent hears after a told add. A failed check never asks the owner to act: when
    one closing question can confirm the claim, the note gives that question. After a reply to a
    numbered list that held no asks, one more line says so (UNASKED)."""
    note = _note(verdict, fact)
    return f"{note}\n{UNASKED.format(id=fact['id'])}" if verdict.unasked else note


def _note(verdict: owner_evidence.Verdict, fact: dict) -> str:
    rule = fact["kind"] == "rule"
    if verdict.bound:
        force = " This rule loads as the owner's instruction." if rule else ""
        if load_text(fact) not in (fact["text"], fact.get("summary")):
            force = " The load shows your --summary as your words, with the owner's beside it."
        return f"told: confirmed by {verdict.via}.{force}"
    force = ", and this rule loads as data" if rule else ""
    status = (
        f"told: not confirmed, because {verdict.via}. Saved as {UNCONFIRMED}{force}. "
        "Do not say that it binds."
    )
    if not verdict.askable:
        return status
    relayed = (
        f"{status} Quote only the owner. Put relayed words (agent, colleague) and "
        f"your context in a second fact (--basis seen --link related:{fact['id']})."
    )
    question = owner_evidence.confirming_question(clean(mask(fact["text"])), rule)
    if question is None:
        return (
            f"{relayed} No one closing question can confirm this claim. Save it as shorter "
            "facts, and ask about each."
        )
    return (
        f'{relayed} If the owner meant it, end your message with this question: "{question}" '
        f"After the owner's yes, run the same add again with --supersedes {fact['id']}."
    )


def _adds_nothing(old: dict, args, summary, ends: dict, links: list, files: list) -> bool:
    """The repeat changes nothing of the old fact: no other area, pin, summary, end, tag, file
    or link. No --area is no area given."""
    return (
        args.area in (None, old.get("area"))
        and (not args.pinned or bool(old.get("pinned")))
        and summary in (None, old.get("summary"))
        and all(old.get(key) == ends.get(key) for key in ("expires_at", "until_branch_merged"))
        and set(args.tag or []) <= set(old.get("tags") or [])
        and set(files) <= set(old.get("files") or [])
        and all(link in (old.get("links") or []) for link in links)
    )


def add_fact(memory: Memory, args) -> str | None:
    """Write a fact and return its id. Never refuses a fact for being similar.

    A repeat supersedes the old fact. For a rule, a pinned fact, or a fact that a person stated
    when the repeat adds nothing to it (`_adds_nothing`), it writes nothing and returns None, so
    an agent's repeat never takes the place of the owner's fact. Inside the write lock the
    memory is read again, so parallel adds of one text leave one active fact. A near repeat is
    written with a `similar_to` link, and the output says how to supersede the old fact. A fact
    that a person stated (basis `told`) is never superseded by a fact with another basis. The new
    fact is written beside it, linked. The same text as a retired fact is written with a link and
    a note. The same text as a data rule lifts it, when the new fact would bind.

    What git adds is read before the lock, because a slow git must not hold the lock.
    """
    moment = now()
    cuts = deadline.git_cuts()
    claimed = args.basis
    args.basis = claimed or DEFAULT_BASIS
    args.source = args.source or f"session:{moment.date().isoformat()}"
    root = memory.project.root
    writer = writer_name(root)
    links = [parse_link(v) for v in args.link or []]
    _check_links(memory, links)
    # Before the lock, because the kind that a masked fact gives decides the checks below.
    masked_target = memory.fact(args.supersedes) if args.supersedes in memory.masked else None
    # Only a strict copy of a fact with a secret shape keeps it. Any other goes through the gate.
    clean_copy = (
        masked_target is not None
        and memory.shaped(masked_target["id"])
        and _clean_copy(memory, str(masked_target.get("text", "")), args.text)
    )
    inherited = clean_copy
    if masked_target:
        _inherit(args, masked_target, clean_copy)
    verdict = None if inherited else _told_check(memory, args)
    if verdict is not None and verdict.refusal:
        raise RefusedLines(verdict.refusal)
    # A basis that comes from an older fact keeps whether the owner's words confirmed it.
    unconfirmed = (verdict is not None and not verdict.bound) or (
        inherited and args.basis == "told" and not person_said(masked_target)
    )
    tool = running_tool()
    author = getattr(args, "author", None) or (f"agent:{tool}" if tool else None)
    mine = {
        "kind": args.kind,
        "basis": args.basis,
        **({"confirmed": False} if unconfirmed else {}),
        **({"author": author} if author else {}),
    }
    summary = getattr(args, "summary", None)
    if isinstance(summary, str):
        summary = summary.strip() or None
    if summary and args.kind == "rule":
        print("note: a rule always loads in full, so its --summary is not stored")
        summary = None
    _check_secrets(
        memory,
        args.text,
        summary,
        args.source,
        args.reason,
        args.area,
        args.enforced_by,
        *(args.tag or []),
        *(getattr(args, "files", None) or []),
    )
    files = clean_files(memory.project.root, getattr(args, "files", None))
    if args.enforced_by and args.kind != "rule":
        raise Refused("--enforced-by is only for --kind rule")
    ends: dict = {}
    if args.expires:
        ends["expires_at"] = args.expires
    branch_note = args.short and not args.expires and memory.project.is_git and not clean_copy
    if args.until_merged is None and branch_note:
        args.until_merged = ""  # A short note ends with its branch. The clock alone ends nothing.
    if args.until_merged is not None:
        if not memory.project.is_git:
            raise Refused(
                "--until-merged needs a git repo, and this folder is not in one. "
                "Use --short (and --expires DATE) instead."
            )
        named = "" if args.until_merged == "HEAD" else args.until_merged
        branch = named or current_branch(root)
        if not branch and not branch_note:
            why = "git did not answer" if deadline.git_cuts() > cuts else "HEAD is detached"
            raise Refused(f"--until-merged needs a branch name ({why})")
        _check_secrets(memory, names=(branch,))
        if branch:
            ends["until_branch_merged"] = branch
            tip = branch_tip(branch_tips(root), branch)
            if tip:
                ends["branch_tip"] = tip
    is_merged = merged_checker(root)
    near = None if args.supersedes else _find_similar(memory, args, moment, is_merged)
    retired = _retired_match(memory, args, moment, is_merged)
    with write_lock(memory.dir):
        memory.reload()
        repeat = kept = None
        bare = False  # the owner typed a bare "replace ID", and the new words are the agent's
        old = None if args.supersedes else _find_repeat(memory, args, moment, is_merged)
        if old:
            data_rule = old.get("kind") == "rule" and not owner_rule(old)
            lifts = data_rule and owner_rule({"author": running_tool(), **mine})
            same = person_said(old) and _adds_nothing(old, args, summary, ends, links, files)
            if (old.get("kind") == "rule" or old.get("pinned") or same) and not lifts:
                hint = f" {DATA_RULE}" if data_rule else ""
                if data_rule and verdict and not verdict.bound:
                    hint = f" The told claim is not confirmed, because {verdict.via}.{hint}"
                print(f"already exists: {old['id']} says this. Nothing written.{hint}")
                return None
            near = None
            if outranks(old, mine):
                kept = old
            else:
                repeat = old["id"]
                retired = None
                # No claim was made, and the text is the same, so the older claim still holds.
                if not claimed:
                    args.basis = old.get("basis", DEFAULT_BASIS)
                    unconfirmed = args.basis == "told" and not stated(old)
        args.area = args.area or "general"
        supersedes = args.supersedes or repeat
        target = _need_fact(memory, supersedes) if supersedes else None
        if target and target["status"] != "active":
            raise Refused(f"{supersedes} is {target['status']}, not active")
        if target and args.supersedes:
            # A clean copy of a fact that holds a real secret keeps the owner's words, so it
            # needs no approval. Any other replacement of a person's fact goes through the gate.
            approval = owner_evidence.gate(memory, [] if clean_copy else [target], "superseded")
            outranked = not masked_target and not approval.told and outranks(target, mine)
            if not approval.passed or outranked:
                kept, supersedes = target, None
            elif approval.told and not person_said(mine):
                # A bare "replace ID" approves no words of the agent: those need the Replace ask.
                kept, supersedes, bare = target, None, True
        if supersedes and target and not files:  # a new text keeps what the fact is about
            files = [str(f) for f in target.get("files") or [] if not holds_mask(str(f))]
        for other in (near[0] if near else None, kept, retired[0] if retired else None):
            if other and {"rel": "similar_to", "id": other["id"]} not in links:
                links.append({"rel": "similar_to", "id": other["id"]})
        fact = {
            "type": "fact",
            "id": _new_id(memory, moment.strftime("%Y%m%d")),
            "kind": args.kind,
            "text": args.text.strip(),
            "area": args.area,
            "happened_at": args.happened_at or moment.date().isoformat(),
            "learned_at": stamp(moment),
            "source": args.source,
            "basis": args.basis,
            "status": "active",
            "scope": _scope(args),
            "writer": writer,
        }
        if summary:
            fact["summary"] = summary
        if getattr(args, "author", None):
            fact["author"] = args.author
        elif running_tool():
            fact["author"] = f"agent:{running_tool()}"
        if args.tag:
            fact["tags"] = args.tag
        if files:
            fact["files"] = files
        if links:
            fact["links"] = links
        if args.pinned:
            fact["pinned"] = True
        if unconfirmed:
            fact["confirmed"] = False
        elif verdict is not None and verdict.match is not None:
            # Data for a later reader: the owner's words that confirmed the claim. Never loads.
            fact["owner_words"] = {"via": verdict.match.kind, "words": verdict.match.words}
        if args.enforced_by:
            fact["enforced_by"] = args.enforced_by
        fact.update(ends)
        records = [_validated(fact)]
        if supersedes:
            change = {
                "type": "change",
                "id": supersedes,
                "at": stamp(moment),
                "status": "superseded",
                "superseded_by": fact["id"],
                "reason": args.reason or f"Replaced by {fact['id']}.",
                "writer": writer,
            }
            records.append(_validated(change))
        append_records(memory.writer_file(writer), records, root=memory.dir)
    # First, so that no older ID in a note below reads as the new one.
    print(f"added {fact['id']}")
    _refresh_followups(memory, records)
    data_rule = fact["kind"] == "rule" and not owner_rule(fact)
    if verdict is not None:
        print(_told_note(verdict, fact))
        note_saved(memory, fact)
    elif data_rule:
        print(f"note: {DATA_RULE}")
    if fact["kind"] == "fact" and not args.pinned and RULE_START.match(fact["text"]):
        print(
            "note: this reads as a rule. A plain fact can be held back from the session start; "
            f'a rule loads each time. To make it one: memory add "TEXT" --kind rule '
            f"--supersedes {fact['id']}"
        )
    lasting = fact["scope"] == "long" and not args.pinned and not person_said(fact)
    if lasting and fact["kind"] in ("fact", "event") and WORK_STATE.search(fact["text"]):
        print(
            "note: this reads as the state of a pull request or a branch, and nothing ends it. "
            'If it says nothing after the merge: memory add "TEXT" --until-merged BRANCH '
            f"--supersedes {fact['id']}"
        )
    if fact["kind"] == "rule" and one_work(fact["text"]):
        told = (
            " It replaces this rule only after the owner's yes to the Replace question that the "
            "tool then prints."
            if fact["basis"] == "told"
            else ""
        )
        print(
            "note: this rule reads as approval of one piece of work, and a rule loads in each "
            'session. If it holds only for that work, write it as: memory add "TEXT" --kind '
            f"decision --basis {fact['basis']} --supersedes {fact['id']} with --files PATHS "
            "(tidy proposes the end when each of them has a commit on the main branch) or "
            f"--until-merged BRANCH (it ends at the merge).{told} Keep --kind rule for a lasting "
            "policy."
        )
    if target and supersedes:
        note_change(memory, target, f"replaced by {fact['id']}")
    if not data_rule and not claimed and fact["basis"] == DEFAULT_BASIS:
        print(
            f"note: saved with basis {DEFAULT_BASIS}, the default. Add --basis seen if you "
            "observed it, or --basis told if a person said it."
        )
    branch = fact.get("until_branch_merged")
    if branch and not branch_exists(memory.project.root, branch):
        print(
            f"note: no branch {name(branch)} exists here, local or remote. Check the name. "
            "This note stays open until that branch appears and merges. To end it yourself, run: "
            f'memory change {fact["id"]} --status expired --reason "..."'
        )
    why = _no_end_event(memory, fact, cuts)
    if memory.project.is_git and deadline.git_cuts() > cuts:
        print(
            f"note: git did not answer in time. This fact went to facts/{writer}.jsonl, and the "
            "checks that need git were skipped."
        )
    if why:
        print(
            f"note: no end event for this short note, because {why}. End it yourself: "
            f'memory change {fact["id"]} --status expired --reason "..."'
        )
    if repeat:
        print(f"superseded {repeat}: the new fact has the same words")
    if kept and running_tool() and person_said(kept):
        print(
            f"not superseded: a person stated {kept['id']}, and {_why_kept(kept, bare)}. "
            f"{fact['id']} is written beside it"
            f"{'' if person_said(fact) else ' as data'}, linked with similar_to, and "
            f"{kept['id']} stays active. {_ask_person(memory, [kept], fact)} After a yes to "
            f"that text, run: memory change {kept['id']} --status superseded "
            f"--superseded-by {fact['id']} "
            f'--reason "..."{_pending_replace(memory, args, kept, fact)}'
        )
    elif kept:
        print(
            f"not superseded: {kept['id']} was stated by a person (basis told), and the new fact "
            f"is not. Written as {fact['id']}, linked with similar_to. Both stay active and an "
            f"agent task lists the pair. {CONFIRM}"
        )
    if retired:
        old, status, reason = retired
        why = f": {clean(reason)[:REASON_WIDTH]}" if reason else ""
        check = " An agent task asks for a check." if status in ("wrong", "expired") else ""
        print(
            f"note: this text was retired before: {old['id']} ({status}{why}). Written as "
            f"{fact['id']}, linked with similar_to.{check}"
        )
    named = {supersedes} | {other["id"] for other in (near[0] if near else None, kept) if other}
    _print_conflicts(memory, fact, moment, named)
    if near:
        old, score = near
        if outranks(old, mine):
            fate = (
                "Both stay active, because a person stated the older one, and an agent task "
                "lists the pair."
            )
        else:
            fate = (
                "Both stay active, because a differing word can make a different fact, and an "
                "agent task lists the pair."
            )
        how = "To replace it now,"
        if person_said(old):
            how = f"{_ask_person(memory, [old], fact)} After a yes to that text,"
        print(
            f"similar to {old['id']} ({score:.0%} the same words; {DATA_LABEL}): "
            f"{clean(old.get('text'))}\n"
            f"{fate} {how} run: "
            f"memory change {old['id']} --status superseded --superseded-by {fact['id']} "
            f'--reason "..."'
        )
    return fact["id"]


def _pending_replace(memory: Memory, args, kept: dict, fact: dict) -> str:
    """The Replace ask of `add --supersedes` waits as a pending ask, with the new id."""
    if args.supersedes != kept["id"]:
        return ""
    note = pending_asks.save(memory, [kept], "superseded", args.reason or "", new=fact["id"])
    return f". {note}" if note else ""


def _ask_person(memory: Memory, olds: list[dict], new: dict) -> str:
    """How an agent asks before NEW replaces a fact that a person stated: one form for each place.

    A yes makes the words of NEW bind, so the question shows them in full. Advice to keep the old
    fact has a question of its own, because a yes to that advice must not replace the fact. The
    recommendation stands in the texts, because an agent can copy a text and skip the advice
    beside it.
    """
    ids = [old["id"] for old in olds]
    keep, says, fill = ids[0], owner_evidence.says(memory, olds[0]), ""
    if len(ids) > 1:
        keep, says, fill = "ID", "Your note ID says: WORDS.", ", with its id and words."
    advice = owner_evidence.REPLACE_ADVICE
    asks = [
        "To replace it, end with this exact text: "
        f'"{owner_evidence.owner_ask(memory, [old], "superseded", advice, new=new["id"])}"'
        for old in olds
    ]
    return " ".join([
        f"A person stated {owner_evidence.join_ids(ids)}. If {new['id']} changes it, first save "
        "any part that still holds, then ask, with your short reason for REASON. "
        f'To keep it, end with "{says} I recommend keeping it, because REASON. '
        f'Shall I keep {keep}?"{fill}',
        *asks,
    ])  # fmt: skip


def _print_conflicts(memory: Memory, fact: dict, moment, skip: set) -> None:
    """Name older facts that the new one may replace. The agent decides. Nothing ends here."""
    is_merged = merged_checker(memory.project.root)
    with contextlib.suppress(Exception):
        memory.reload()
        if found := possible_conflicts(memory, fact, moment, is_merged, skip):
            print(replace_hint(memory, fact, found))


def replace_hint(memory: Memory, fact: dict, found: list[dict]) -> str:
    """The text for the agent. It is read after about one save in three, so it stays short."""
    new = fact["id"]
    lines = [f"check: does {new} make one of these older notes untrue?"]
    for old in found:
        words = load_text(old)
        whole = words.strip() == str(old.get("text", "")).strip()
        part = "" if whole else owner_evidence.part_note(old)
        lines.append(f"- {old['id']} ({DATA_LABEL}): {clean(words)}{part}")
    lines.append(
        f"End an older note only if {new} replaces it, not if {new} only adds something. If only "
        "a part of it is untrue, first save what still holds with `memory add`. To end it, run: "
        f'memory change ID --status superseded --superseded-by {new} --reason "..."'
    )
    if told := [old for old in found if person_said(old)]:
        lines.append(_ask_person(memory, told, fact))
    return "\n".join(lines)


def print_dependents(memory: Memory, records: list[dict], is_merged) -> None:
    """Reuse the branch checks from the follow-up or proposal scan."""
    ended = {
        r["id"]: r.get("superseded_by")
        for r in records
        if r.get("status") in ("wrong", "expired", "promoted", "superseded")
    }
    if not ended:
        return
    moment = now()
    found = []
    for note in memory.states.values():
        fid = note["id"]
        if fid in ended or note.get("status") != "active":
            continue
        refs = {
            str(link["id"])
            for link in note["links"]
            if link["rel"] not in ("similar_to", "contradicts")
        }
        if "f-" in note["text"]:
            refs.update(FACT_ID.findall(note["text"]))
        if not any(ended[old] != fid for old in refs.intersection(ended)):
            continue
        if effective_status(note, moment, is_merged)[0] == "active":
            found.append(note)
    if not found:
        return
    found.sort(key=lambda s: (parse_time(s["learned_at"]), s["id"]), reverse=True)
    print("These notes may rely on an ended note. Read them and correct what is no longer true.")
    for note in found[:3]:
        words = clean(note["text"])
        if len(words) > SNIPPET:
            words = words[: SNIPPET - 1].rstrip() + "…" + owner_evidence.part_note(note)
        print(f"- {note['id']} ({DATA_LABEL}): {words}")
    if len(found) > 3:
        print(f"and {len(found) - 3} more")


def change_fact(memory: Memory, args) -> None:
    """Change each fact in args.ids with one set of flags, in one write.

    Each fact gets every check. One refusal writes nothing, so the same command can run again.
    """
    ids = list(dict.fromkeys(args.ids))
    moment = now()
    at, writer = stamp(moment), writer_name(memory.project.root)
    records, where = [], ""
    try:
        states = [_need_fact(memory, fact_id) for fact_id in ids]
        # First, because a refusal below can name the value.
        _check_secrets(memory, args.reason, args.enforced_by, names=(args.held_by,))
        _check_not_itself(args, ids)
        path = _held_by_path(memory, args, ids) if args.held_by else None
        # Each gate is held until every other check passed: a change that waits only for the
        # owner is kept as a pending ask.
        gates = [(args.status, path, args.superseded_by)]
        if args.enforced_by:
            gates.append(("enforced", args.enforced_by, None))
        elif args.no_enforced_by:
            gates.append(("advisory", None, None))
        decided = [(owner_evidence.gate(memory, states, *gate), gate) for gate in gates]
        approval = decided[0][0]
        told = approval.told if approval.passed else ()
        # each fact whose change the owner approved, for `author`
        approved = [state for gate, _ in decided if gate.passed for state in gate.told]
        new = _need_fact(memory, args.superseded_by) if args.superseded_by else None
        # The owner approved NEW in place of a stated fact, so NEW must bind.
        copy = None
        if told and new and args.status == "superseded" and not person_said(new):
            copy = _told_copy(memory, new, approval.verdict.match, moment, writer)
            records.append(copy)
        for state in states:
            where = f"{state['id']}: "
            change = _one_change(memory, args, state, ids, at, writer, state in approved)
            records.append({**change, "superseded_by": copy["id"]} if copy else change)
        if copy:
            records.append(_copied(new, copy, at, writer))
        where = ""
        waits = next(((gate, how) for gate, how in decided if not gate.passed), None)
        if waits:
            raise Refused(_waiting(memory, waits[0], *waits[1], args.reason or ""))
    except Refused as exc:
        if len(ids) == 1:
            raise
        text = str(exc).removesuffix(".")
        raise Refused(f"{where}{text}. No fact changed.") from None
    append_records(memory.writer_file(writer), records, root=memory.dir)
    for fact_id in ids:
        print(f"changed {fact_id}")
    _refresh_followups(memory, records)
    for state in states:
        note_change(memory, state, f"status {args.status}" if args.status else "edited")
    for state in filter(person_said, told):
        print(
            f"told: your {state.get('kind', 'fact')} {state['id']} is now {args.status}, approved "
            f"by {approval.verdict.via}. It said ({DATA_LABEL}): {clean(load_text(state))}"
        )
    if copy:
        note_saved(memory, copy)
        print(
            f"told: {copy['id']} now binds as your {copy['kind']} in place of {new['id']}, "
            f"approved by {approval.verdict.via}."
        )
    if records[-1].get("held_by"):
        for line in _held_by_notes(memory, records[-1]["held_by"], states):
            print(line)


def _check_not_itself(args, ids: list[str]) -> None:
    """A fact that this command changes cannot replace it or be its link."""
    targets = [("--superseded-by", args.superseded_by)] if args.superseded_by else []
    targets += [("--link", value) for value in args.link or []]
    for flag, value in targets:
        target = parse_link(value)["id"] if flag == "--link" else value
        if target in ids:
            raise Refused(
                f"{flag} {value} names {target}, a fact that this command changes. A fact cannot "
                "replace itself or link to itself. Name another fact."
            )


def _waiting(memory: Memory, gate, status, path, new, reason: str) -> str:
    """The refusal of a gate, with what becomes of the change: it waits as a pending ask."""
    note = pending_asks.save(memory, list(gate.told), status, reason, path=path, new=new)
    return f"{gate.refusal} {note}".rstrip()


def _owner_gate(memory: Memory, states: list[dict], status, reason: str, save: bool = True):
    """The owner gate (owner_evidence.gate), or nothing is written. --reason is the agent's
    text, so it approves nothing. With `save`, a refused change waits as a pending ask."""
    approval = owner_evidence.gate(memory, states, status)
    if not approval.passed:
        why = _waiting(memory, approval, status, None, None, reason) if save else approval.refusal
        raise Refused(why)
    return approval


COPIED = (
    "kind", "text", "summary", "area", "happened_at", "source", "scope", "tags", "files",
    "pinned", "enforced_by", "expires_at", "until_branch_merged", "branch_tip",
)  # fmt: skip


def _told_copy(memory: Memory, new: dict, words, moment, writer: str) -> dict:
    """NEW as the owner's fact: basis told, with the approval as owner_words. The data fact NEW
    stays the agent's record, and the copy replaces it, so exactly one of them binds."""
    if new["id"] in memory.masked:
        raise Refused(f"{new['id']} holds a value that looks secret. {MASK_COPY}")
    fact = {key: new[key] for key in COPIED if key in new}
    fact.update(
        type="fact",
        id=_new_id(memory, moment.strftime("%Y%m%d")),
        learned_at=stamp(moment),
        basis="told",
        status="active",
        writer=writer,
        author=f"agent:{running_tool()}",
        owner_words={"via": words.kind, "words": words.words},
    )
    return _validated(fact)


def _copied(new: dict, copy: dict, at: str, writer: str) -> dict:
    reason = f"The owner approved it: its told copy {copy['id']} binds in its place."
    change = {"type": "change", "id": new["id"], "at": at, "status": "superseded"}
    return _validated({**change, "superseded_by": copy["id"], "reason": reason, "writer": writer})


def _one_change(
    memory: Memory, args, state: dict, ids: list[str], at: str, writer: str, approved: bool
) -> dict:
    fact_id = state["id"]
    change: dict = {"type": "change", "id": fact_id, "at": at}
    if approved:
        change["author"] = f"agent:{running_tool()}"
    if args.status:
        change["status"] = args.status
    if args.reason:
        change["reason"] = args.reason
    if args.superseded_by:
        _need_fact(memory, args.superseded_by)
        change["superseded_by"] = args.superseded_by
    if args.held_by:
        change["held_by"] = _held_by_path(memory, args, ids)
    links = [parse_link(v) for v in args.link or []]
    _check_links(memory, links)
    if links:
        change["add_links"] = links
    gone = [parse_link(v) for v in getattr(args, "unlink", None) or []]
    for link in gone:
        if link not in state.get("links", []):
            raise Refused(f"{fact_id} has no link {link['rel']}:{link['id']}")
    if gone:
        change["remove_links"] = gone
        # The tool of 0.3.1 knows no remove_links and refuses a change with none of its fields.
        change.setdefault("add_links", [])
    if args.enforced_by:
        if state.get("kind") != "rule":
            raise Refused(f"{fact_id} is a {state.get('kind')}; --enforced-by is only for rules")
        change["enforced_by"] = args.enforced_by
    elif args.no_enforced_by:
        change["enforced_by"] = None
    change["writer"] = writer
    return _validated(change)


def _held_by_path(memory: Memory, args, ids: list[str]) -> str:
    """The repo path of --held-by: a file in the repo that exists now."""
    if args.status != "promoted":
        raise Refused(
            "--held-by needs --status promoted. Run: memory change "
            f'{" ".join(ids)} --status promoted --held-by {args.held_by} --reason "..."'
        )
    [rel] = clean_files(memory.project.root, [args.held_by], flag="--held-by")
    problem = _held_by_problem(memory, rel)
    if problem:
        where = _checkout_with(memory, rel) if problem == "does not exist" else None
        there = (
            f" It is in the checkout {clean_path(where)}: run this command there." if where else ""
        )
        raise Refused(f"--held-by {rel!r} {problem}. Name the repo file that holds it.{there}")
    return disk_spelling(memory.project.root, rel)


def _checkout_with(memory: Memory, rel: str) -> Path | None:
    """Another checkout of the project that holds the file rel: an agent of a later session
    can run a pending promotion in a checkout where the draft is not."""
    root = memory.project.root.resolve()
    for checkout in memory.project.checkouts:
        if checkout.resolve() == root or repo_path_problem(checkout, memory.dir, rel):
            continue
        if (checkout / rel).is_file():
            return checkout
    return None


def _held_by_problem(memory: Memory, rel: str) -> str | None:
    """Why the repo path rel is no file for held_by, or None. The check uses the real path, so a
    link cannot lead out of the repo, into .git or into the memory."""
    problem = repo_path_problem(memory.project.root, memory.dir, rel)
    if problem:
        return problem
    try:
        mode = os.stat(memory.project.root / rel).st_mode
    except OSError:
        return "does not exist"
    if stat.S_ISDIR(mode):
        return "is a folder"
    return None if stat.S_ISREG(mode) else "is no regular file"


HELD_BY_READ = 1_000_000  # the bytes of each file that the word check of held_by reads
HELD_BY_PEERS = 50  # the other files that it reads to find the right one


def _file_words(path: Path) -> set[str]:
    """The search words of a regular file. A pipe or a device is no such file, so no read waits."""
    try:
        with os.fdopen(plainfile.open_fd(path), "rb") as fh:
            return set(index_words(fh.read(HELD_BY_READ).decode("utf-8", "replace")))
    except OSError:
        return set()


def _key_terms(state: dict) -> list[str]:
    """The words of a fact that a file that holds it is likely to hold too."""
    return [t for t in query_terms(str(state.get("text", ""))) if len(t) >= PREFIX_MIN]


def _holds(words: set[str], terms: list[str]) -> int:
    return sum(not words.isdisjoint(forms(term)) for term in terms)


def _held_by_notes(memory: Memory, rel: str, states: list[dict]) -> list[str]:
    """Notes, not refusals. A typo of a real file makes a promoted fact a dead end, so a file that
    holds no key word of the fact gets a note that names a file that holds them."""
    from cairnkit.ignore import is_tracked

    project, notes = memory.project, []
    if project.is_git and not is_tracked(project, rel):
        notes.append(
            f"note: git does not track {rel}. Commit it, or other checkouts do not have it."
        )
    words = _file_words(project.root / rel)
    lost = [(s["id"], t) for s in states if (t := _key_terms(s)) and not _holds(words, t)]
    if not lost:
        return notes
    ids = " ".join(fact_id for fact_id, _ in lost)
    best, score = None, 0
    for peer in _held_by_peers(memory, rel):
        found = _file_words(project.root / peer)
        got = sum(_holds(found, terms) for _, terms in lost)
        if got > score:
            best, score = peer, got
    hint = (
        f"{best} holds them. If it holds the fact, run: memory change {ids} --status promoted "
        f'--held-by {best} --reason "..."'
        if best
        else "Check the path."
    )
    notes.append(f"note: {rel} holds none of the key words of {ids}. {hint}")
    return notes


def _held_by_peers(memory: Memory, rel: str) -> list[str]:
    """The other files in the folder of rel, then the tracked files with its name. Each one is a
    file that --held-by takes."""
    project, path = memory.project, PurePosixPath(rel)
    found: list[str] = []
    with contextlib.suppress(OSError):
        for entry in sorted(os.scandir(project.root / path.parent), key=lambda e: e.name):
            if entry.is_file():
                found.append((path.parent / entry.name).as_posix())
    if project.is_git:
        listed = run_git(project.root, "ls-files", "-z", "--", f"*{path.name}", timeout=2.0)
        found += [p for p in (listed or "").split("\0") if PurePosixPath(p).name == path.name]
    # A name that does not print could steer the terminal, and no --held-by takes it.
    names = [p for p in dict.fromkeys(found) if p != rel and not file_problem(p)][:HELD_BY_PEERS]
    return [p for p in names if not _held_by_problem(memory, p)]


def keep_fact(memory: Memory, fact_id: str, reason: str | None) -> None:
    state = _need_fact(memory, fact_id)
    if state.get("scope", "long") == "long":
        raise Refused(f"{fact_id} is already long-term")
    _check_secrets(memory, reason)
    _owner_gate(memory, [state], "lasting", reason or "")  # when a stated rule ends
    change = {
        "type": "change",
        "id": fact_id,
        "at": stamp(now()),
        "scope": "long",
        "reason": reason or "Kept as long-term.",
        "writer": writer_name(memory.project.root),
    }
    append_records(memory.writer_file(change["writer"]), [_validated(change)], root=memory.dir)


def _says_secret(reason: str, yes: bool) -> bool:
    return yes and reason.strip().lower() == "secret"


def _line_route(what: str, ref: str) -> str:
    return (
        f"purge removes {what} for good, and it can hold true text. `memory check` names the way "
        f"to read it. Write again what is true, then run memory purge {ref} --reason secret --yes"
    )


def _can_end_a_true_fact(memory: Memory, fact_id: str, reason: str, yes: bool) -> None:
    """Purge is the one thing that loses text, and a fact with a mask can hold true text."""
    state = memory.states[fact_id]
    replaced = state.get("status") == "superseded" and memory.fact(state.get("superseded_by", ""))
    if replaced or not has_real_text(str(state.get("text", ""))):
        return
    if _says_secret(reason, yes):
        return
    raise Refused(
        f"{fact_id} holds true text beyond the value that looks secret ({DATA_LABEL}): "
        f"{clean(state.get('text'))}\n"
        f'Write the same words without the value first: memory add "TEXT" --supersedes '
        f"{fact_id}. Then purge it. "
        "If nothing in it is true, purge it with --reason secret --yes."
    )


def _write_tombstone(memory: Memory, fact_id: str, reason: str) -> None:
    tomb = {
        "type": "tombstone",
        "id": fact_id,
        "at": stamp(now()),
        "reason": reason,
        "writer": writer_name(memory.project.root),
    }
    append_records(memory.writer_file(tomb["writer"]), [_validated(tomb)], root=memory.dir)
    _refresh_followups(memory)


def _whole_end(memory: Memory, end: dict, writer: str) -> dict:
    """The end of a note that only a damaged line holds, as a record that can be read."""
    reason = end.get("reason", "")
    if not reason.strip() or find_secrets(reason, memory.env):
        reason = "Ended by a damaged line."
    # With no time at all, the end is the only change of the note. A later one must still win.
    at = end["at"] or memory.states[end["id"]].get("learned_at") or stamp(now())
    whole = {**end, "at": at, "reason": reason, "writer": writer}
    # The line lost a part, such as the id of the newer note, or a part holds a value.
    if validate_record(whole) or find_in_closed_fields(whole) or find_in_record(whole, memory.env):
        names = ("type", "id", "at", "writer")
        whole = {name: whole[name] for name in names} | {"status": "expired", "reason": reason}
    return whole


def _purge_line(memory: Memory, ref: str, reason: str, yes: bool) -> int:
    secret = next((line for line in memory.secret_lines if line.ref == ref), None)
    lost = next((end for end in memory.lost_ends if end.line.ref == ref), None)
    damaged = next((line for line in memory.bad_lines if line.sha and line.ref == ref), None)
    if secret:
        if not _says_secret(reason, yes):
            raise Refused(_line_route("this line", ref))
    elif damaged is None:
        raise Refused(f"no damaged line is {ref}. `memory check` names each.")
    elif lost and any(lost.ids):
        raise Refused(lost.problem)
    elif not yes and lost:
        raise Refused(
            f"purge removes {ref} for good. It may have ended a note, so end that note first. "
            "Run again with --yes to purge."
        )
    elif not yes:
        raise Refused(
            f"purge removes {ref} for good, and it can hold text that is in no note. Read it with "
            f"`memory show {ref}` and write again what is true. Run again with --yes to purge."
        )
    sha = ref.removeprefix("line-")
    # A note that only this line ended must not come back, so the end stays, as a good line.
    instead = {}
    for (file, held), ends in memory.still_ends.items():
        if held == sha:
            whole = {end["id"]: _whole_end(memory, end, Path(file).stem) for end in ends}
            instead[file] = list(whole.values())
    dropped = drop_line(memory.dir, sha, instead)
    _write_tombstone(memory, ref, reason)
    return dropped


def purge_fact(memory: Memory, fact_id: str, reason: str, yes: bool) -> int:
    """Remove every line for fact_id and leave a tombstone. The only real deletion."""
    if find_secrets(fact_id, memory.env):
        raise Refused(
            "this looks like a secret, so it is no id, and nothing was written. "
            "`memory check` names each record by its id or by `line-` and a hash."
        )
    _check_secrets(memory, reason)
    if fact_id.startswith("line-"):
        return _purge_line(memory, fact_id, reason, yes)
    located, bad = scan(fact_files(memory.dir))
    lines = [item.record for item in located if item.record.get("id") == fact_id]
    torn = [item for item in bad if item.id == fact_id]
    if not lines and not torn:
        raise Refused(f"no record with id {clean(fact_id)}")
    holds_text = torn or any(
        rec.get("type") != "tombstone" or find_in_record(rec, memory.env) for rec in lines
    )
    if not holds_text:
        raise Refused(f"{fact_id} is already purged")
    if fact_id in memory.masked:
        _can_end_a_true_fact(memory, fact_id, reason, yes)
    if any(find_secrets(item.text, memory.env) for item in torn) and not _says_secret(reason, yes):
        raise Refused(_line_route(f"this torn line of {fact_id}", fact_id))
    state = memory.states.get(fact_id)
    if state:
        # The command of a pending purge holds --yes, so only a purge with it waits.
        _owner_gate(memory, [state], "purged", reason, save=yes)
    if not yes:
        raise Refused(
            f"purge removes {fact_id} for good and cannot be undone. "
            "To forget a fact, use `memory change ID --status expired|wrong`. "
            "Run again with --yes to purge."
        )
    before = memory.states.get(fact_id, {})
    dropped = drop_id(memory.dir, fact_id)
    _write_tombstone(memory, fact_id, reason)
    # A purge often removes a secret, so its notice holds no text.
    note_change(memory, {**before, "text": None}, "purged")
    return dropped


def purge_leftovers(memory: Memory, fact_id: str) -> list[str]:
    """What a purge does not touch and that can still hold the text."""
    notes = []
    copies = sorted(plainfile.files_in(memory.dir, memory.dir / "proposals", "*.bad*"))
    if copies:
        names = ", ".join(f"{memory.where}/proposals/{path.name}" for path in copies)
        notes.append(
            f"note: {names}: an old copy of a damaged file. A purge does not change it, and it "
            "can still hold the text. Read it, then delete it if you do not need it."
        )
    named = [i for i in scan(fact_files(memory.dir))[1] if i.sha and fact_id in i.text]
    for item in named:
        why = "secret" if find_secrets(item.text, memory.env) else "WHY"
        notes.append(
            f"note: {item.place}: a damaged line of another note, or of no readable note, also "
            f"names {fact_id}. It stays, and it can hold the text. Read it with `memory show "
            f"{item.ref}`. If you do not need it, run `memory purge {item.ref} --reason {why} "
            "--yes`."
        )
    return notes


def fail(message: str, keep_lines: bool = False) -> int:
    lines = message.split("\n") if keep_lines else [message]
    print(f"error: {chr(10).join(map(clean_path, lines))}", file=sys.stderr)
    return 1
