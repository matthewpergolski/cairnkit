"""`memory load`: print the facts a session needs, within a word budget.

This command never blocks a session: it always exits 0 and says plainly
when it read nothing.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
from pathlib import Path

from cairnkit import (
    deadline,
    enforcement,
    followups,
    hygiene,
    install_source,
    landed,
    plainfile,
    project_adrs,
    rule_notices,
    usage,
)
from cairnkit.check import read_health, untold_owner_notes
from cairnkit.clock import now, parse_time
from cairnkit.discover import DISCOVER
from cairnkit.envsecrets import EnvValues
from cairnkit.init import real_folder_warning
from cairnkit.memory import Memory, MemoryMissing, listed
from cairnkit.paths import (
    INTEGRATION_BRANCHES,
    UNREAD_WRITER,
    Project,
    beside_line,
    current_branch,
    default_branch,
    earlier_names,
    git_names,
    load_owner_line,
    merged_checker,
    run_git,
    shared_branches,
    writer_name,
)
from cairnkit.secretscan import mask
from cairnkit.selection import (
    AGENT_RULES,
    APPROVAL_RULES,
    FRAME_FOOTER,
    FRAME_HEADER,
    RESERVED,
    RULE_WORD_LIMIT,
    areas_for_paths,
    bound_rules,
    branch_topic,
    branch_words,
    clean,
    clean_path,
    name,
    owner_ref,
    owner_rule,
    pick,
    render,
    score_parts,
    words_in,
)
from cairnkit.state import effective_status
from cairnkit.told_match import bare_answer

GIT_TIMEOUT = 1.0
NOTE_LINES = 8
# A note in the load uses no budget, so a cap keeps room for facts: a third of the session budget.
NOTE_WORDS = 200
TITLE = re.compile(r"# +\S")
# A promoted decision loads while no landing branch holds its project ADR, at most this long.
WATCH_DAYS = 90
WATCH_MAX = 50
WATCH_RESERVE = 1.0  # the seconds of the load budget that the watch leaves to the rest of the load


# The newest commits of a branch whose files count, so that a long branch costs no time limit.
OWN_COMMITS = 200


def changed_paths(root: Path, branch: str | None, base: str | None = None) -> list[str]:
    """The files of the work in progress: uncommitted changes, and the branch's own commits.

    A commit is the branch's own when no main line holds it: the default branch (`base`, when the
    caller knows it) or an integration branch, here or on `origin`. So the work starts where the
    branch started, also when nobody pulls the local `main`.
    """
    paths = git_names(run_git(root, "diff", "--name-only", "-z", "HEAD", timeout=GIT_TIMEOUT))
    base = default_branch(root) if base is None else base
    if base and branch and branch not in (base, *INTEGRATION_BRANCHES):
        # Git ignores a pattern that no ref matches, and it takes a name for a pattern only with a
        # wildcard in it: `mai[n]` is `main`.
        lines = [f"{name[:-1]}[{name[-1]}]" for name in (base, *INTEGRATION_BRANCHES)]
        known = [f"--glob=refs/{at}/{line}" for line in lines for at in ("heads", "remotes/origin")]
        # In a shallow clone the oldest commit has no parent, and `showRoot` would name each file.
        args = ("-c", "log.showRoot=false", "log", "--no-merges", "--no-show-signature")
        args += ("--name-only", "--format=", "-z")
        out = run_git(root, *args, f"-{OWN_COMMITS}", "HEAD", "--not", *known, timeout=GIT_TIMEOUT)
        paths += git_names(out)
    return list(dict.fromkeys(paths))


def note_lines(path: Path) -> list[str] | None:
    """The lines of a note that say something, or None when the file could not be read."""
    try:
        text = plainfile.read_bytes(path).decode("utf-8", errors="replace")
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        return None
    body = [
        line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("<!--")
    ]
    # A first-line title names the file. `#96 is open` is no title, and a section heading gives a
    # list its meaning, so both stay.
    if body and TITLE.match(body[0]):
        body = body[1:]
    return body


def note_head(path: Path, env: EnvValues | None = None, words: int | None = None) -> list[str]:
    """The first NOTE_LINES lines, and at most `words` words, then where the rest is."""
    body = note_lines(path)
    if body is None:
        return [f"(This file could not be read: {clean_path(path)}.)"]
    # Masked before the cut, so that a cut cannot split a secret.
    head = [mask(line, env) for line in body[:NOTE_LINES]]
    rest = f"The rest is in {clean_path(path)}."
    if words is not None and sum(len(line.split()) for line in head) > words:
        total = sum(len(line.split()) for line in body)
        return [*_first_words(head, words), f"({words} of {total} words shown. {rest})"]
    if len(body) > NOTE_LINES:
        return [*head, f"({NOTE_LINES} of {len(body)} lines shown. {rest})"]
    return head


def _first_words(lines: list[str], limit: int) -> list[str]:
    kept = []
    for line in lines:
        words = line.split()
        if len(words) >= limit:
            return [*kept, " ".join(words[:limit]) + (" ..." if len(words) > limit else "")]
        kept.append(line)
        limit -= len(words)
    return kept


def active_states(memory: Memory, include: Callable[[dict], bool] | None = None) -> list[dict]:
    moment = now()
    is_merged = merged_checker(memory.project.root)
    active = []
    for state in memory.states.values():
        if include and not include(state):
            continue
        if effective_status(state, moment, is_merged)[0] == "active":
            active.append(state)
    return active


def build_output(memory: Memory, area: str | None, budget: int, explain: bool = False) -> list[str]:
    root = memory.project.root
    cuts = deadline.git_cuts()
    branch = current_branch(root)
    writer = writer_name(root)
    moment = now()
    names = {branch} | earlier_names(root, branch)

    def mine(state: dict) -> bool:
        owner = state.get("until_branch_merged")
        return owner in names if owner else state.get("writer") in (writer, UNREAD_WRITER)

    def is_bare(s: dict) -> bool:
        return s.get("basis") == "told" and bare_answer(str(s.get("text", "")))

    def include(s: dict) -> bool:
        if area and s.get("area") != area and not s.get("pinned"):
            return False
        # The footer counts bare answers and notes held back when the branch is unknown.
        return (
            not branch
            or s.get("scope") != "short"
            or s.get("kind") == "rule"
            or mine(s)
            or is_bare(s)
        )

    states = active_states(memory, include)
    bare = [s for s in states if is_bare(s)]
    states = [s for s in states if s not in bare]
    rules = [s for s in states if s.get("kind") == "rule"]
    states = [s for s in states if s.get("kind") != "rule"]
    # A rule that may approve one piece of work binds under the same limit, but it is held back
    # first, and the note on the budget counts only the lasting rules.
    one_time = {s["id"] for s in rules if landed.one_time(s)}
    short = [s for s in states if s.get("scope") == "short" and mine(s)]
    other_short = [s for s in states if s.get("scope") == "short" and not mine(s)]
    long = [s for s in states if s.get("scope", "long") == "long"]
    base = default_branch(root) or ""
    paths = changed_paths(root, branch, base)
    long += [s for s in unlanded(memory, moment) if not area or s.get("area") == area]
    areas = areas_for_paths(paths, memory.config["areas"])
    words = branch_words(branch)
    topic = [] if branch in (base, *INTEGRATION_BRANCHES) else branch_topic(branch)
    why: dict[str, str] = {}

    used_at = usage.last_used(memory)
    short_budget = max(budget // 4, 1) if budget else 0
    short_shown = pick(short, short_budget, moment, areas, words, used_at, why=why)
    if short and not short_shown:
        short_shown = short[:1]
        why[short[0]["id"]] = "one note of this branch always shows"
    used = sum(words_in(render(s)) for s in short_shown)
    long_budget = max(budget - used, 1) if budget else 0
    long_shown = pick(long, long_budget, moment, areas, words, used_at, topic, why)

    out = [f"# Project memory ({clean_path(memory.dir)})"]
    if memory.errors:
        out.append(f"warning: {len(memory.errors)} bad line(s) skipped; run `memory repair`")
    if memory.lost_ends:
        named = [
            f"{end.line.place} ({', '.join(i or 'id not readable' for i in end.ids)})"
            for end in memory.lost_ends
        ]
        out.append(
            f"warning: {len(named)} bad line(s) skipped that may have ended a note, so a note "
            f"below can be out of date: {listed(named)}. `memory check` says what to do."
        )
    stale = hygiene.hygiene_line(memory)
    if stale:
        out.append(stale)
    tidy_line = followups.pending_line(memory)
    if tidy_line:
        out.append(tidy_line)
    out += [clean(note) for note in memory.secret_notes()]
    lasting = [s for s in rules if s["id"] not in one_time]
    all_words = sum(words_in(render(s)) for s in rules)
    rule_words = sum(words_in(render(s)) for s in lasting)
    rules, held_rules = bound_rules(rules, one_time) if budget else (rules, [])
    if held_rules:
        out.append(
            f"warning: {len(held_rules)} rule(s) held back, past the limit of {RULE_WORD_LIMIT} "
            f"words of rules: {listed([name(s['id']) for s in held_rules])}. Read them all: "
            "`memory load --budget 0`. Merge rules or end the ones that do not apply."
        )
    if budget and rule_words > budget:
        out.append(
            f"note: {len(lasting)} rule(s) hold {rule_words} words, outside the "
            f"word budget of {budget}, because a rule binds in each session."
        )
    if held_rules or (budget and all_words > budget):
        stale = landed.stale_line(memory, rules + held_rules)
        if stale:
            out.append(stale)
    rules.sort(key=lambda s: (s.get("learned_at") or "", s["id"]))
    instructions = [s for s in rules if owner_rule(s) and s["id"] not in one_time]
    # An agent's check makes no rule enforced (`owner_ref`): its text moves no owner line.
    false_claims = [
        s for s in instructions if owner_ref(s) and enforcement.is_false(memory.project, s)
    ]
    unsure = [s for s in instructions if owner_ref(s) and enforcement.is_unsure(memory.project, s)]
    enforced = [s for s in instructions if owner_ref(s) and s not in false_claims + unsure]
    advisory = [s for s in instructions if not owner_ref(s)]
    if enforced:
        out.append("## Enforced rules (a check fails if broken)")
        out += [render(s, with_files=False) for s in enforced]
    if advisory or false_claims or unsure:
        out.append("## Advisory rules")
        out += [render(s, with_files=False) for s in advisory]
        out += [
            f"{render({**s, 'enforced_by': None}, with_files=False)} "
            f"({said} {name(s['enforced_by'])})"
            for said, found in (("no check found for", false_claims), ("could not confirm", unsure))
            for s in found
        ]
    owner_approvals = [s for s in rules if owner_rule(s) and s["id"] in one_time]
    if owner_approvals:
        out.append(APPROVAL_RULES)
        out += [render(s, with_files=False) for s in owner_approvals]
    out.append(FRAME_HEADER)
    agent_rules = [s for s in rules if not owner_rule(s)]
    if agent_rules:
        out.append(AGENT_RULES)
        out += [render(s) for s in agent_rules]
    pinned = [s for s in long_shown if s.get("pinned")]
    if pinned:
        out.append("## Pinned")
        out += [render(s) for s in sorted(pinned, key=lambda s: s.get("learned_at", ""))]
    if short_shown:
        cut = memory.project.is_git and deadline.git_cuts() > cuts
        out.append(f"## Short-term (branch {name(branch or ('unknown' if cut else writer))})")
        out += [render(s) for s in sorted(short_shown, key=lambda s: s.get("learned_at", ""))]
    long_bullets = [s for s in long_shown if not s.get("pinned")]
    out.append("## Long-term")
    if not long_bullets:
        out.append("(no active long-term facts)")
    current = None
    for state in sorted(long_bullets, key=lambda s: (s.get("area", ""), s.get("happened_at", ""))):
        if state.get("area") != current:
            current = state.get("area")
            out.append(f"### {name(current)}")
        out.append(render(state))
    status = note_head(memory.dir / "notes" / "status.md", memory.env, NOTE_WORDS)
    if status:
        age = hygiene.commits_past_status(root, memory.dir / "notes" / "status.md")
        out.append(f"## Status (notes/status.md{age})")
        out += [f"- [status] {clean(x)}" for x in status]
    if branch:
        branch_note = note_head(memory.dir / "branches" / f"{branch}.md", memory.env, NOTE_WORDS)
        if branch_note:
            out.append(f"## Branch notes (branches/{branch}.md)")
            out += [f"- [branch] {clean(x)}" for x in branch_note]
    out += adr_lines(memory)
    out.append(FRAME_FOOTER)
    cut = memory.project.is_git and deadline.git_cuts() > cuts
    held = len(other_short) if cut and not branch else 0
    if cut:
        timed_out = deadline.left() <= 0
        why = "the load reached its time limit" if timed_out else "git did not answer"
        retry = "" if timed_out else " Run `memory load` again when git answers."
        unread = "the branch, the changed files" if not branch else "the changed files"
        out.insert(
            1,
            f"warning: this load is partial: {why}. Checks may be incomplete for {unread}, "
            f"which branches merged and work in other checkouts. {held} fact(s) held back.{retry}",
        )
    hidden = len(bare) + held + len(held_rules)
    hidden += len(short) + len(long) - len(short_shown) - len(long_shown)
    shown = len(rules) + len(short_shown) + len(long_shown)
    parts = [f"{shown} fact(s) shown"]
    if hidden > 0:
        parts.append(f"{hidden} active fact(s) not shown")
    out.append("; ".join(parts) + f". {DISCOVER}")
    if explain:
        out += _explain(short + long, why, moment, areas, words, used_at)
    return out


def unlanded(memory: Memory, moment) -> list[dict]:
    """The promoted decisions whose project ADR no landing branch holds yet, so that each
    checkout still loads them: the ADR may sit on a feature branch. None load when git cannot
    say, or when less than WATCH_RESERVE of the load budget is left. Each copy has `unlanded`,
    for its marker."""
    if deadline.left() < WATCH_RESERVE:
        return []
    found = []
    for state in memory.states.values():
        if state.get("status") != "promoted" or state.get("kind") != "decision":
            continue
        # The watch runs from the change that promoted it: a later --link starts no new watch.
        promotions = [c for c in state.get("history") or [] if c.get("status") == "promoted"]
        with contextlib.suppress(TypeError, ValueError, KeyError):
            at = parse_time(str(promotions[-1]["at"])) if promotions else None
            if state.get("held_by") and at and (moment - at).days < WATCH_DAYS:
                found.append((at, state))
    found.sort(key=lambda pair: pair[0], reverse=True)
    watched = [state for _, state in found[:WATCH_MAX]]
    if not watched:
        return []
    with deadline.within(deadline.left() - WATCH_RESERVE):
        held = landed.held_on_landing(memory.project.root, [s["held_by"] for s in watched])
    if held is None:
        return []
    return [{**s, "unlanded": True} for s in watched if s["held_by"] not in held]


def adr_lines(memory: Memory) -> list[str]:
    """The project ADR folders, read from the disk at each load, never copied. A config file in
    the repo names a folder, so the lines go inside the frame, as data. A read that fails gives
    no lines: the load never fails on it."""
    places: tuple[project_adrs.AdrPlace, ...] = ()
    with contextlib.suppress(Exception):
        places = project_adrs.find(memory.project.root, memory.dir)
    if not places:
        return []
    lines = [f"- {clean(place.path)}: {len(place.files)} file(s)" for place in places]
    return ["## Project ADRs (folders in the repo)", *lines]


def _explain(
    states: list[dict], why: dict[str, str], moment, areas: set[str], words: set[str], used_at: dict
) -> list[str]:
    out = [
        "## Ranking (--explain)",
        f"Pinned facts always show, and rules up to {RULE_WORD_LIMIT} words. {RESERVED} places "
        "then go to the facts that best match the words of the branch name, and to the newest "
        "statements of a person. With no match on the files of the work, one fact of each area "
        "has a place too. Other facts rank by total = recency + kind + area + mention + trap + "
        "branch + use, until the word budget is used. A fact that does not fit stays active and "
        "searchable.",
    ]
    rows = []
    for state in states:
        if state.get("pinned"):
            continue
        parts = score_parts(state, moment, areas, words, used_at.get(state["id"]))
        rows.append((sum(parts.values()), state, parts))
    for total, state, parts in sorted(rows, key=lambda r: (-r[0], r[1]["id"])):
        detail = ", ".join(f"{name} {value:.2f}" for name, value in parts.items())
        verdict = f"shown, {why[state['id']]}" if state["id"] in why else "not shown"
        out.append(f"- [{state['id']}] total {total:.2f} ({detail}): {verdict}")
    return out


def take_notices(project: Project, flag: str | None) -> list[str]:
    """The one-time notices of a load. Once taken they are gone, so take them once. Never raises."""
    lines: list[str] = []
    with contextlib.suppress(Exception):
        lines += rule_notices.take_lines(Memory.open(project, flag))
    with contextlib.suppress(Exception):
        notice = install_source.notice_once()
        lines += [notice] if notice else []
    return lines


def run_load(project: Project, flag: str | None, area: str | None, *args, **options) -> int:
    """Print the load (`_run_load`). Its steps read the open cards once between them."""
    from cairnkit import cards

    with cards.shared(), shared_branches():
        return _run_load(project, flag, area, *args, **options)


def _run_load(
    project: Project,
    flag: str | None,
    area: str | None,
    budget: int,
    explain: bool = False,
    update_notice: bool = True,
    session: str | None = None,
    hide_helpers_of: str | None = None,
    own_helpers_of: str | None = None,
    notices: list[str] | None = None,
    board_helper: str | None = None,
) -> int:
    """Print the load. `notices` stands in for the one-time notices, which a caller took once.
    `board_helper` is the id of the helper whose own load this is: `## Board` shows its card."""
    # They read session state, and session.py imports this module.
    from cairnkit import board, live

    try:
        health = read_health(project, flag, compare="local")
        if health.missing:
            print(health.answer())
            return 0
        memory = health.memory or Memory.open(project, flag)
        lines = build_output(memory, area, budget, explain)
        cards_of: dict[str, str] = {}
        with contextlib.suppress(Exception):
            cards_of = board.card_of(memory)
        with contextlib.suppress(Exception):  # after the build, so that a slow git cuts only this
            lines = live.add_lines(
                memory, lines, session, hide_helpers_of, own_helpers_of, card_of=cards_of
            )
        # After the live work, which moves the cards of helpers that left no work to done, and
        # which names the title of each card that a helper line names.
        with contextlib.suppress(Exception):
            named = board.named_in(lines)
            lines = board.insert(lines, board.section(memory, session, board_helper, named)[0])
        # Right under the header, so the agent sees them first. No detail from a stored record
        # goes here: this text is outside the frame that marks stored text as data.
        notice = install_source.notice_once() if update_notice and notices is None else None
        warning = real_folder_warning(project, memory.dir)
        owner = load_owner_line(project, memory.dir)
        beside = beside_line(project, memory.dir)
        answer = [] if health.is_ok else [health.answer()]
        if health.errors or health.warnings:
            answer.append("`memory check` lists each one with its fix.")
        todo = health.todo_lines()
        takes = update_notice or notices is not None
        once = untold_owner_notes(memory.dir, health.owner_only, session) if takes else []
        lines[1:1] = [
            line for line in (owner, beside, warning, notice, *once, *answer, *todo) if line
        ]
        if notices is not None:
            lines[1:1] = notices
        elif update_notice:
            lines[1:1] = rule_notices.take_lines(memory)
    except MemoryMissing as exc:
        print(f"memory: not loaded: {exc}")
        return 0
    except Exception as exc:
        print(f"memory: not loaded: unexpected error: {exc}")
        return 0
    print("\n".join([*health.linked, *lines]))
    return 0
