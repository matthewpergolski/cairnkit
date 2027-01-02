"""`memory show` and `memory search`."""

from __future__ import annotations

import os
import re
from pathlib import Path

from cairnkit import plainfile, ranking, usage
from cairnkit.clock import now
from cairnkit.memory import Memory
from cairnkit.paths import merged_checker
from cairnkit.secretscan import mask, readable
from cairnkit.selection import (
    FRAME_FOOTER,
    FRAME_HEADER,
    clean,
    clean_path,
    load_text,
    owner_rule,
    render,
)
from cairnkit.state import effective_status

OWNER_WORDS = {
    "prompt": "you said",
    "pasted": "you pasted",
    "choice": "you picked",
    "approval": "you approved",
    "recs": "you approved",
}


def run_show(memory: Memory, fact_id: str) -> int:
    for line in memory.secret_lines:
        if line.ref == fact_id:
            print(FRAME_HEADER)
            print(clean(f"{line.file}:{line.line}: {readable(line.text, memory.env)}"))
            print(FRAME_FOOTER)
            print(memory.secret_line_problem(line))
            return 0
    for end in memory.lost_ends:
        if end.line.ref == fact_id:
            print(FRAME_HEADER)
            print(clean(f"{end.line.place}: {readable(end.line.text, memory.env)}"))
            print(FRAME_FOOTER)
            print(end.problem)
            return 0
    for item in memory.bad_lines:
        if item.sha and item.ref == fact_id:
            print(FRAME_HEADER)
            print(clean(f"{item.place}: {readable(item.text, memory.env)}"))
            print(FRAME_FOOTER)
            print(
                f"This line is damaged ({clean(item.why)}), so no note in it loads. `[hidden]` is "
                f"a part that could be a secret. The whole line is line {item.line} of "
                f"{clean_path(item.path)}. To remove it, write again what is true, then run "
                f"`memory purge {item.ref} --reason WHY --yes`."
            )
            return 0
    state = memory.states.get(fact_id)
    if state is None:
        print(f"error: no fact with id {clean(mask(fact_id, memory.env))}")
        return 1
    if state["status"] == "purged":
        print(FRAME_HEADER)
        print(clean(f"{fact_id}: purged on {state.get('purged_at')} ({state.get('reason')})."))
        print("The content was removed for good.")
        print(FRAME_FOOTER)
        return 0
    status, reason = effective_status(state, now(), merged_checker(memory.project.root))
    print(FRAME_HEADER)
    print(render(state))
    if state.get("summary"):
        print(f"  text: {clean(state.get('text'))}")
    fields = (
        "kind",
        "area",
        "tags",
        "files",
        "scope",
        "source",
        "author",
        "learned_at",
        "writer",
        "expires_at",
        "until_branch_merged",
        "branch_tip",
        "pinned",
        "enforced_by",
    )
    for name in fields:
        if name in state:
            value = state[name]
            if name == "files" and isinstance(value, list):
                value = ", ".join(map(str, value))
            print(f"  {name}: {clean(value)}")
    words = state.get("owner_words")
    if isinstance(words, dict) and words.get("words"):
        how = OWNER_WORDS.get(str(words.get("via")), "the owner")
        print(f"  owner's words ({how}): {clean(words['words'])}")
    for link in state.get("links", []):
        print(f"  link: {clean(link['rel'])} {clean(link['id'])}")
    print("History:")
    print(f"  {clean(state.get('learned_at'))}  created (active) by {clean(state.get('writer'))}")
    for change in state["history"]:
        parts = []
        if "status" in change:
            parts.append(change["status"])
        if "scope" in change:
            parts.append(f"scope {change['scope']}")
        if "superseded_by" in change:
            parts.append(f"by {change['superseded_by']}")
        if "held_by" in change:
            parts.append(f"held by {change['held_by']}")
        if "enforced_by" in change:
            value = change["enforced_by"]
            parts.append(f"enforced by {value}" if value else "advisory")
        if "branch_tip" in change:
            parts.append(f"branch tip {clean(change['branch_tip'])}")
        for link in change.get("add_links", []):
            parts.append(f"link {link['rel']} {link['id']}")
        for link in change.get("remove_links", []):
            parts.append(f"unlink {link['rel']} {link['id']}")
        why = f": {change['reason']}" if change.get("reason") else ""
        who = ", ".join(str(change[k]) for k in ("writer", "author") if change.get(k))
        line = f"{change.get('at')}  {', '.join(parts)}{why} ({who})"
        print("  " + clean(mask(line, memory.env)))
    computed = " (computed at read time)" if status != state["status"] else ""
    print(f"Now: {status}{computed}" + (f": {clean(reason)}" if reason else ""))
    print(FRAME_FOOTER)
    if fact_id in memory.masked:
        print(memory.secret_problem(fact_id))
    if status == "active":
        usage.record(memory, [fact_id], now())
    return 0


NOTE_SUFFIXES = {".md", ".markdown", ".txt"}
NOTE_LINES = 5  # note lines shown per search
NOTE_WIDTH = 120  # characters shown of one note line
USE_SHARE = 0.8  # a hit counts as use when its score is this share of the best score
SEARCH_HITS = 20  # facts shown without --limit
# The next four numbers come from a comparison of forms on two made-up sets of notes, one with
# long notes and one with short ones. They are no law: measure again when real notes say otherwise.
WHOLE_HITS = 4  # the best facts of a search print whole: with 3, more needed notes were cut
WHOLE_SHARE = 0.6  # so does each fact with at least this share of the best score; 0.7 cut more
SHORT_WORDS = 30  # a text up to this many words stays whole: a cut there saved nothing
NEAR_WORDS = 8  # a sentence up to this long stays with its neighbour ("That is no longer true.")
# Where a sentence can end: after `!` or `?`, or after a dot that follows a word of 3 letters or
# more. "e.g.", "z. B.", "1.", "..." and "file.json." give no sure end.
SENTENCE_END = re.compile(r"(?:[!?]|(?<![\w.])(?P<word>[^\W\d_]{3,})\.)\s+")
KNOWN_SHORT = (
    "abb abs allg approx apr art aug bspw bzgl bzw capt corp dec dept dez etc evtl excl exkl feb "
    "fig ggf inc incl inkl jan jul jun kap ltd max min mio mrd mrs nos nov oct okt prof ref resp "
    "sec sep sept sog std str tel ungef usw ver vgl vol zzgl"
)
ABBREVIATIONS = frozenset(KNOWN_SHORT.split())


def note_files(folder: Path) -> list[Path]:
    """The text files under notes/. Links are not followed, so nothing outside is read."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    found = []
    for dirpath, _, filenames in os.walk(folder):  # does not descend into a linked folder
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in NOTE_SUFFIXES and not path.is_symlink() and path.is_file():
                found.append(path)
    return sorted(found)


def note_hits(
    memory: Memory, terms: list[str], strict: bool = False, prefix: bool = False
) -> list[str]:
    """Lines of notes/ as `<memory>/notes/PATH:LINE: text`, best first.

    A line counts when it holds any term (BM25 over the lines). With `strict`, it must
    hold every term, as a substring, and the lines come in file order. With `prefix`, a term
    may start a longer word.
    """
    folder = memory.dir / "notes"
    lines = []  # (path, number, cleaned line)
    for path in note_files(folder):
        text = plainfile.read_text(path, encoding="utf-8", errors="replace")
        for number, raw in enumerate(text.splitlines(), start=1):
            line = clean(mask(raw, memory.env))
            if line.strip():
                lines.append((path.relative_to(folder).as_posix(), number, line))
    if strict:
        picked = [
            (rel, n, line, 0.0) for rel, n, line in lines if all(t in line.lower() for t in terms)
        ]
    else:
        scores = ranking.bm25([line for _, _, line in lines], terms, prefix)
        picked = [
            (rel, n, line, round(s, 9))
            for (rel, n, line), s in zip(lines, scores, strict=True)
            if s > 0
        ]
        picked.sort(key=lambda p: (-p[3], p[0], p[1]))
    shown = []
    for rel, n, line, _ in picked:
        text = _snippet(line, terms, strict, prefix)
        shown.append(clean(f"- {memory.where}/notes/{rel}:{n}: {text}"))
    return shown


def _snippet(line: str, terms: list[str], strict: bool, prefix: bool = False) -> str:
    """The line, cut to NOTE_WIDTH characters around the first query word it holds."""
    if len(line) <= NOTE_WIDTH:
        return line
    low = line.lower()
    if strict:
        at = low.find(terms[0])
    else:
        at = next(
            (
                m.start()
                for m in ranking.WORD.finditer(low)
                if _holds(ranking.index_forms(m.group()), terms, prefix)
            ),
            0,
        )
    start = max(0, min(at - NOTE_WIDTH // 3, len(line) - NOTE_WIDTH))
    end = start + NOTE_WIDTH
    more = "..." if end < len(line) else ""
    return ("..." if start else "") + line[start:end] + more


def _holds(forms: list[str], terms: list[str], prefix: bool) -> bool:
    if prefix:
        return any(ranking.starts(t, f) for t in terms for f in forms)
    return any(f in ranking.forms(t) for t in terms for f in forms)


def _used(
    hits: list, ranked: list, limit: int, terms: list[str], strict: bool, prefix: bool
) -> list[str]:
    """The ids of the shown active facts that count as use.

    A loose hit is not use. A shown fact counts when its score is near the best active score
    and it shares a query word with the best active fact. Ended facts that --all shows
    never set the bar.
    """
    rows = [(s, status, score) for (s, status, _), (_, score) in zip(hits, ranked, strict=True)]
    active = [row for row in rows if row[1] == "active"]
    if not active:
        return []
    shown = [row for row in rows[:limit] if row[1] == "active"]
    if strict:
        return [s["id"] for s, _, _ in shown]
    best_state, _, best = active[0]
    top_terms = ranking.matched(best_state, terms, prefix)
    return [
        s["id"]
        for s, _, score in shown
        if score >= USE_SHARE * best and ranking.matched(s, terms, prefix) & top_terms
    ]


def _owners(state: dict) -> bool:
    """The owner's rule, or words that an agent says are the owner's, also not confirmed."""
    return state.get("basis") == "told" or (state.get("kind") == "rule" and owner_rule(state))


def _sentences(text: str) -> list[str]:
    """The text in parts that end where a sentence surely ends. A doubtful end is no end, so a
    part can hold more than one sentence and never starts or stops inside one."""
    parts, start = [], 0
    for end in SENTENCE_END.finditer(text):
        known = (end["word"] or "").lower() in ABBREVIATIONS
        if text[end.end() : end.end() + 1].isupper() and not known:
            parts.append(text[start : end.end()].rstrip())
            start = end.end()
    return [*parts, text[start:]]


def _excerpt(state: dict, terms: list[str], prefix: bool) -> str | None:
    """The sentence of a long text that fits the query best, with a short one beside it, which can
    turn its meaning. `...` stands where text is missing. When only an area, a tag, a file or a
    reason matches, it is the first sentence. None when a cut saves nothing."""
    text = clean(load_text(state))
    if len(text.split()) <= SHORT_WORDS:
        return None
    parts = _sentences(text)
    scores = ranking.bm25(parts, terms, prefix)
    first = last = scores.index(max(scores))
    if first and len(parts[first - 1].split()) <= NEAR_WORDS:
        first -= 1
    if last + 1 < len(parts) and len(parts[last + 1].split()) <= NEAR_WORDS:
        last += 1
    after = " ..." if last + 1 < len(parts) else ""
    shown = ("..." if first else "") + " ".join(parts[first : last + 1]) + after
    return shown if len(shown.split()) + 1 < len(text.split()) else None


def _cut_line(state: dict, excerpt: str) -> str:
    """The line of a fact with a part of its text, and `cut` as the last label."""
    line = render({**state, "text": excerpt, "summary": None, "about": None})
    return f"{line.removesuffix(')')}; cut)"


def run_search(
    memory: Memory, query: str, include_all: bool, limit: int | None = None, strict: bool = False
) -> int:
    """Print the facts that match, best first. Without a `limit` and without `strict`, a long
    fact far below the best score shows an excerpt. A `limit` asks for that many whole facts."""
    may_cut = limit is None and not strict
    limit = SEARCH_HITS if limit is None else limit
    if strict:
        terms = [t for t in query.lower().split() if t]
    else:
        terms = ranking.query_terms(query)
        if not terms:
            print(f"error: no searchable words in {query!r}")
            return 1
    moment = now()
    is_merged = merged_checker(memory.project.root)
    shown = []  # (state, status, reason) of every fact that may match
    for state in memory.states.values():
        if state["status"] == "purged":
            continue
        status, reason = effective_status(state, moment, is_merged)
        if status != "active" and not include_all:
            continue
        shown.append((state, status, reason))
    by_id = {s["id"]: (status, reason) for s, status, reason in shown}
    states = [s for s, _, _ in shown]
    ranked = ranking.rank_strict(states, query) if strict else ranking.rank_facts(states, terms)
    notes = note_hits(memory, terms, strict) if terms else []
    prefix = False
    if not strict and not ranked and not notes and ranking.prefix_terms(query):
        # No whole word matched anywhere: try the words as the start of longer words.
        terms = ranking.prefix_terms(query)
        ranked = ranking.rank_facts(states, terms, prefix=True)
        notes = note_hits(memory, terms, prefix=True)
        prefix = bool(ranked or notes)
    hits = [(state, *by_id[state["id"]]) for state, _ in ranked]
    if not hits and not notes:
        scope = "any fact or note" if include_all else "active facts or notes (try --all)"
        tried = ""
        if not strict:
            starts = " and word starts" if ranking.prefix_terms(query) else ""
            tried = f"; whole words{starts} were tried"
        print(f"no match for {query!r} in {scope}{tried}")
        return 0
    if prefix:
        print(f"no whole-word match for {query!r}; showing words that start with yours instead")
    used = _used(hits, ranked, limit, terms, strict, prefix)
    usage.record(memory, used, moment)
    lines, cut = [], 0
    for place, (state, status, reason) in enumerate(hits[:limit]):
        near = place < WHOLE_HITS or ranked[place][1] >= WHOLE_SHARE * ranked[0][1]
        whole = not may_cut or near or _owners(state)
        excerpt = None if whole else _excerpt(state, terms, prefix)
        line = _cut_line(state, excerpt) if excerpt else render(state)
        cut += bool(excerpt)
        if status != "active":
            line += f" [{status}" + (f": {clean(reason)}" if reason else "") + "]"
        lines.append(line)
    if cut:
        print(
            f"{cut} note{'s are' if cut > 1 else ' is'} cut at `...` and marked `cut`. "
            "Before you use one, read it whole: `memory show ID`."
        )
    print(FRAME_HEADER)
    for line in [*lines, *notes[:NOTE_LINES]]:
        print(line)
    print(FRAME_FOOTER)
    if len(hits) > limit:
        print(f"{len(hits) - limit} more; use --limit")
    if len(notes) > NOTE_LINES:
        print(f"{len(notes) - NOTE_LINES} more line(s) in notes")
    return 0
