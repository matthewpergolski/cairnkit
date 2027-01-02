"""Does a `told` claim of an agent match what the owner said? Pure functions, no files.

An agent that writes `memory add --basis told` claims that a person said the text. The claim binds
only when it is a near-verbatim copy of the owner's own evidence of this session (see
owner_evidence.py): a sentence the owner typed, the label of the option the owner picked in an
agent question, or the agent's closing question that the owner answered with a short "yes" (for
"go with your recs", the agent's sentences that recommend).

The data shape. A text splits into units at `.`, `!`, `?`, `;`, `:` and line breaks. A unit is an
ordered list of tokens. A token is a word with its ending cut (`commits` and `committing` are one
token), or a literal kept whole and exact: a number, a path, a flag, a name with a dot, a slash, an
underscore or a capital inside it. Each negation (`not`, `no`, `never`, `don't`) is the token
`not`. Frame words go: articles, `please`, pronouns, punctuation and case. A rule frame at the
start or the end of a unit goes too (`from now on`, `always`, `remember to`, `as a rule`).

The match. The claim's units split into runs of units in a row, and each run must match one unit
of one piece of evidence, so that no claim joins words from two of the owner's sentences into one
statement. In the claim, an ellipsis (`\u2026`, or `...` beside a space) also ends a unit: it marks
the words that a quote leaves out, so each part on its side must be a copy too. A run can join the
parts again, so a quote of one sentence with a gap still matches under the rules below. A run
matches a unit when:

- each token of the run is in the unit, in the same order (so `dev, never main` is not
  `main, never dev`);
- the unit's tokens that the run leaves out are no polarity or scope word and no literal, so
  `until CI is green`, `except main and dev`, `stop` and `yet` cannot be dropped;
- the run holds at least PRECISION of the unit's tokens, so a qualifier cannot be dropped.

A unit of a typed prompt that asks (it ends in `?`, or it opens with `can you`, `what`, ...) or
that opens with `if` states no rule, and no claim matches it. One exception: a claim with a rule
and a question binds when it is the owner's whole prompt, with only case, spaces and the marks at
its end changed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache

# The share of the owner's unit that a run of the claim must hold. One word in five may go, for
# a word such as `so` or `then`; a polarity word, a scope word or a literal may never go.
PRECISION = 0.8
NOT = "not"
NEGATIONS = frozenset({"not", "no", "never", "nor", "neither", "none"})
# Words that turn or limit a rule. They must be the same in the claim and the owner's unit.
_STRICT_TEXT = (
    "not stop skip quit refuse disallow forbid avoid except unless until without "
    "only all always every any must may can before after yet if against"
)
_FRAME_TEXT = (
    "a an the please i we you me us my our your yours it its they them their he she him his her "
    "this that these those"
)
FRAME_WORDS = frozenset(_FRAME_TEXT.split())
_TOKEN = re.compile(r"(?<![\w.])\.\w[\w./-]*|(?<![\w-])--?\w[\w-]*|\w[\w./@+-]*")
_CONTRACTIONS = (
    (re.compile(r"(?i)\b(?:do|does|did)\s+not\b|\b(?:don|doesn|didn)['\u2019]t\b"), "not"),
    (re.compile(r"(?i)\bcan['\u2019]t\b|\bcannot\b"), "can not"),
    (re.compile(r"(?i)\bwon['\u2019]t\b"), "will not"),
    (re.compile(r"(?i)n['\u2019]t\b"), " not"),
)
# The marks that close bold, italics, a quote or a bracket can stand between the end mark and the
# space: `- **Keep the order.** It is safe.` is two sentences. A bracket after `:` or `;` is a
# smiley (`:)`), so it ends no unit: "Never push to main :) unless CI is red." keeps its `unless`.
_CLOSE = "[*_\"'\u2019\u201d)]*"
_CLOSE_NO_BRACKET = "[*_\"'\u2019\u201d]*"
_UNIT_END = re.compile(rf"(?<=[.!?]){_CLOSE}\s+|(?<=[;:]){_CLOSE_NO_BRACKET}\s+|\n+")
# Only in a claim. `main...dev` is a range of commits, not a gap in a quote.
_GAP = re.compile(r"\s*\u2026\s*|\s+\.{3}\s*|\.{3}(?:\s+|$)")
_SENTENCE_END = re.compile(rf"(?<=[.!?]){_CLOSE}\s+|\n+")
_DOUBLE_END = re.compile(r"([b-df-hj-np-tv-z])\1$")
_RULE_FRAME = (
    r"from now on|going forward|in (?:the )?future|for the future|as a rule|"
    r"remember(?: to| that)?|keep in mind(?: that)?|note(?: that)?|"
    r"make sure(?: to| that| you)?|be sure to|please|always|"
    r"we should|you should|let['\u2019]s|we need to|i want you to"
)
_LEAD = re.compile(rf"(?i)^(?:[\W_]*(?:{_RULE_FRAME})\b)+[\W_]*")
# Who said it and when, ahead of the owner's words in a claim: `The owner said:`, `User
# decided 2026-11-08:`. Only a name, one word in brackets, a verb and a date: no room for a rule.
_ATTRIBUTION = re.compile(
    r"(?i)(?:on\s+\d{4}-\d{2}-\d{2},?\s+)?(?:the\s+)?(?P<who>[A-Za-z][\w.'-]*)"
    r"(?:\s*\([A-Za-z][\w.'-]*\))?(?P<verb>\s+(?:said|says|decided|wrote|stated|confirmed"
    r"|approved|asked|replied|answered|told(?:\s+(?:me|us))?))?"
    r"(?:\s+(?:on\s+)?\d{4}-\d{2}-\d{2})?\s*:"
)
_PERSON = frozenset({"owner", "user"})
_TRAIL = re.compile(r"(?i)(?:[\s,]*\b(?:from now on|going forward|as a rule|please))+[\W_]*$")
# How an agent asks to save a rule, before the rule itself: `Shall I add a rule that ...`.
_ASK = re.compile(
    r"(?i)^\W*(?:shall|should|can|may) i|^\W*(?:do you want|would you like|want) me to"
    r"|^\W*(?:ok|okay) to"
)
_ASK_REST = re.compile(
    r"(?i)^\s*(?:go ahead and\s+)?(?:(?:save|store|add|record|keep|write|remember|make)\b"
    r"(?:\s+(?:it|this|that|a|the|one)){0,2}(?:\s+(?:rule|note|memory|fact))?"
    r"(?:\s+as a rule)?(?:\s+(?:that|saying|to say))?)?[\s,:]*"
)
# A save ask names what it saves: a memory noun, or the words to save after `:` or `that`.
# "Shall I add a test?" and "Shall I keep the old branch?" are acts, not save asks.
_SAVE_REST = re.compile(
    r"(?i)^\s*(?:go ahead and\s+)?(?:save|store|add|record|keep|write|remember|make)\b"
    r"(?:\s+(?:it|this|that|a|the|one)){0,2}"
    r"(?:\s+(?:rule|note|memory|fact)\b|\s*:|\s+(?:that|saying|to say|as a rule)\b)"
)
_CLOSING_MARKS = "*_\"')\u2019\u201d"
# How an agent recommends, before the recommendation: `I recommend keeping that order`. In "I
# recommend against X" the words after the lead are no recommendation of X, so the lead stays.
_RECOMMEND_LEAD = re.compile(
    r"(?i)^\W*i(?:['\u2019]d| would)? (?:recommend|suggest)(?: that| we| you)?\s+"
    r"(?!(?:against|not|never|no)\b)"
)
_QUESTION = re.compile(
    r"(?i)^(?:(?:can|could|would|will|should|shall|do|does|did|is|are|was|were|may|might|have"
    r"|has|had|am)\s+(?:you|we|i|it|they|this|that|there|someone|anyone|he|she)\b"
    r"|(?:what|why|how|where|which|who|whom|whose)\b)"
)
# A hypothetical states no rule. A plain condition does: "If you touch the schema, update
# FORMAT.md" is a rule, and `if` is a strict word, so a claim that drops the condition fails.
_CONDITION = re.compile(r"(?i)^(?:what if|suppose|imagine)\b")
# How owners say yes, in two tiers. A strict yes is an explicit approval: it approves any closing
# question, also a bare one that only states a rule ("Never merge on a Friday?").
STRICT_APPROVALS = frozenset(
    {"yes", "y", "yep", "yup", "do it", "do that", "approved", "go with that", "go with it",
     "go for it", "ship it", "proceed", "agreed"}
)  # fmt: skip
# A loose yes is an everyday word that can also mean "I read it". It approves only a real ask: an
# ask form ("Shall I ...?"), an ask of the tool ("End ID?"), a save ask, or a block of them. So an
# "ok" to a report that ends in a bare question saves no rule as the owner's.
LOOSE_APPROVALS = frozenset(
    {"yeah", "ok", "okay", "sure", "go ahead", "sounds good", "please do", "fine"}
)  # fmt: skip
APPROVALS = STRICT_APPROVALS | LOOSE_APPROVALS
# These approve the agent's recommendation, not its closing question: that question is often not
# the recommendation. So they bind only the sentences that recommend (`recommended`), never the
# closing question.
REC_APPROVALS = frozenset(
    {f"go with {whose} {what}"
     for whose in ("your", "the")
     for what in ("rec", "recs", "recommendation", "recommendations")}
    | {"whatever is recommended", "whatever you recommend", "whatever you recommended"}
)  # fmt: skip


def _run_of(phrases: frozenset[str], lead: str) -> re.Pattern[str]:
    """One or more phrases in a row, each with `lead` or not: `yes, go ahead`, `let's do it`."""
    choices = "|".join(re.escape(phrase) for phrase in sorted(phrases, key=len, reverse=True))
    part = rf"(?:{lead})?(?:{choices})(?: please)?"
    return re.compile(rf"(?:please )?{part}(?: {part})*")


# A reply to a numbered block of asks that approves each of them, in the same two tiers. Never
# REC_APPROVALS: "go with your recs" approves only the sentences that recommend.
STRICT_ALL = STRICT_APPROVALS | {"i approve", "approve", "approve all", "yes to all"}
LOOSE_ALL = LOOSE_APPROVALS | frozenset(
    {"all", "all of them", "ok to all", "all good", "all ok", "lgtm", "looks good"}
    | {f"{who} look {how}"
       for who in ("they", "these", "all")
       for how in ("good", "ok", "okay", "fine")}
)  # fmt: skip
ALL_APPROVALS = STRICT_ALL | LOOSE_ALL
# A claim of only these words tells a later reader nothing, so it confirms nothing. The list is
# wider than ALL_APPROVALS: a word here that is no yes costs one refused empty claim, but a word
# in ALL_APPROVALS makes the closing question of the agent bind.
SAYS_NOTHING = ALL_APPROVALS | REC_APPROVALS | {
    "k", "do", "correct", "right", "great", "perfect", "cool", "done", "thanks", "thank you", "ty",
}  # fmt: skip
NONE_REPLIES = frozenset(
    {"no", "nope", "none", "no to all", "none of them", "skip all", "skip them"}
)
# With numbers and single letters, the words of a bare answer: it points at an item or an option
# of the agent's and says nothing alone.
ANSWER_WORDS = frozenset(
    {word for phrase in SAYS_NOTHING | NONE_REPLIES for word in re.findall(r"[a-z]+", phrase)}
    | {"every", "each", "one", "ones", "both", "all", "either", "neither", "them", "these",
       "those", "that", "this", "it", "of", "the", "a", "first", "second", "third", "last",
       "option", "options", "item", "items", "number", "please", "with", "to", "and", "i", "agree"}
)  # fmt: skip
_WORD_OR_NUMBER = re.compile(r"#?\d+(?:-\d+)?|[^\W\d_]+")
_ITEM_NUMBER = re.compile(r"[1-9]\d*(?:-\d+)?")
# `I'll do it` is the owner who takes the task, so it approves no question.
_APPROVAL_RUN = _run_of(APPROVALS, r"let s |lets ")
_ALL_RUN = _run_of(ALL_APPROVALS, r"let s |lets ")
_LOOSE_RUN = _run_of(LOOSE_ALL, r"let s |lets ")
_NOTHING_RUN = _run_of(SAYS_NOTHING, r"i ll |i will |let s |lets ")
# `I'll go with your recs` is no task that the owner takes.
_REC_RUN = re.compile(
    rf"(?:{_APPROVAL_RUN.pattern} )?"
    rf"{_run_of(REC_APPROVALS, r'i ll |i will |let s |lets ').pattern}"
)
# An approval after a question of the owner: "What is X? Otherwise, go ahead." `If not, go
# ahead` approves only on one answer to the question, so it gives no approval.
_APPROVAL_LEAD = re.compile(r"^(?:otherwise|else) ")
# The only question that may stand beside an approval asks for information. "Can you leave out
# the stash rule?" or "What about the docs?" changes what the yes approves. One stray letter
# before a wh word is a typo ("dwhat does this mean?").
_INFO_QUESTION = re.compile(
    r"(?i)^[^\w\"\u201c\u2018]*(?:[a-z]?wh(?:at|y|ich|o|ere|en)|how)\b(?!\W+(?:about|not|if)\b)"
)
# A word that is no a-z word: a digit or a letter of another script. `yes 2` picks something.
_OTHER_WORD = re.compile(r"[^\Wa-zA-Z]")
# Past the a-z words and the marks of a sentence, a claim with anything else (`#42`, `0018`) says
# which work the yes is for.
_OTHER_MARK = re.compile(r"[^a-zA-Z\s.,!?;:'\"()\u2018\u2019\u201c\u201d\u2013\u2014-]")
_LETTER_OR_DIGIT = re.compile(r"[^\W_]")


def _letters(text: str) -> str:
    return " ".join(re.findall(r"[a-z]+", text.lower()))


@dataclass(frozen=True)
class Evidence:
    """One piece of the owner's evidence."""

    kind: str  # "prompt", "choice", "approval", or "recs" for a yes to the recommendations
    text: str
    question: str = ""  # for a choice: the question of the dialog that the owner answered


@dataclass(frozen=True)
class Match:
    kind: str
    words: str  # the owner's units that the claim copies
    source: Evidence | None = field(default=None, compare=False, repr=False)
    asked: bool = False  # the claim holds the dialog's question before the label


def stem(word: str) -> str:
    """One key for the forms of a word. It is a key, so it need not be a real word.

    No word but a negation gives `not`: `noted` is `noted`.
    """
    if len(word) < 4 or not word.isalpha():
        return word
    base = word
    if base.endswith("ies"):
        base = base[:-3] + "y"
    elif base.endswith(("sses", "shes", "ches", "xes", "zes")):
        base = base[:-2]
    elif base.endswith("s") and not base.endswith(("ss", "us", "is")):
        base = base[:-1]
    for end in ("ing", "ed"):
        if base.endswith(end) and len(base) - len(end) >= 3:
            base = base[: -len(end)]
            base = base[:-1] if _DOUBLE_END.search(base) and not base.endswith("ll") else base
            break
    base = base[:-1] if base.endswith("e") and len(base) > 3 else base
    return word if base == NOT else base


STRICT = frozenset(stem(word) for word in _STRICT_TEXT.split())


def _literal(raw: str) -> bool:
    """A number, a path, a flag or a name: kept whole, never cut, never left out."""
    return bool(re.search(r"[\d/._@+]", raw)) or raw[0] in "-." or raw[1:] != raw[1:].lower()


Token = tuple[str, bool]  # (the key, True for a token that may never be left out)


def tokens(unit: str) -> tuple[Token, ...]:
    """The tokens of one unit, in order. See the module text."""
    for pattern, plain in _CONTRACTIONS:
        unit = pattern.sub(plain, unit)
    found: list[Token] = []
    for raw in _TOKEN.findall(unit):
        raw = raw.rstrip(".-/")
        if not raw:
            continue
        if _literal(raw):
            found.append((raw.lower(), True))
            continue
        for part in raw.lower().split("-"):
            key = NOT if part in NEGATIONS else stem(part)
            if part and part not in FRAME_WORDS:
                found.append((key, key in STRICT))
    return tuple(found)


def _unframed(unit: str) -> str:
    return _TRAIL.sub("", _LEAD.sub("", unit.strip()))


def states_a_rule(unit: str) -> bool:
    text = unit.strip()
    return not (text.endswith("?") or _QUESTION.match(text) or _CONDITION.match(text))


def _asked(unit: str) -> str:
    """The rule in a unit of the agent's proposal, with the asking or recommending words gone."""
    text = unit.strip().rstrip("?")
    asking = _ASK.match(text)
    if asking:
        return _ASK_REST.sub("", text[asking.end() :], count=1)
    return _RECOMMEND_LEAD.sub("", text, count=1)


# "Let's" proposes one piece of work: "let's force push, the remote is broken." states no rule.
# It states one only with a word that makes it hold each time.
_ONE_OFF = re.compile(r"(?i)^[\W_]*let['\u2019]?s\b")
_STANDING = re.compile(
    r"(?i)\b(?:always|never|every|each|whenever|from now on|going forward|in (?:the )?future"
    r"|as a rule)\b"
)
# In a reason, an acronym ("since CI is slow") is a word, not a literal of the rule.
_ACRONYM = re.compile(r"\b[A-Z]{2,6}s?\b")
_SECOND_ACTION = re.compile(r"(?i)^(?:then|and|also|plus)\b")


def _droppable(tail: str) -> bool:
    """The last comma clause of a unit is a reason that can go: no second action ("commit to
    main, then push"), and no token that may never go."""
    if _SECOND_ACTION.match(tail):
        return False
    return not any(keep for _, keep in tokens(_ACRONYM.sub(lambda m: m[0].lower(), tail)))


def units(evidence: Evidence) -> list[tuple[str, tuple[Token, ...]]]:
    """The units of the evidence that state something: (the unit's text, its tokens).

    A unit also counts without its last comma clause when that clause holds no token that may
    never go: "run the linter before every commit, it saves review time" gives "run the linter
    before every commit" too, but "push to main, but never on Fridays" keeps its clause."""
    found = []
    for raw in _UNIT_END.split(evidence.text):
        part = _asked(raw) if evidence.kind in ("approval", "recs", "choice") else raw
        if evidence.kind == "prompt" and not states_a_rule(_unframed(part)):
            continue
        if evidence.kind == "prompt" and _ONE_OFF.match(part) and not _STANDING.search(part):
            continue
        text = _unframed(part)
        head, comma, tail = text.rpartition(", ")
        cut = tokens(head) if comma and _droppable(tail) else ()
        found += [(raw.strip(), words) for words in (tokens(text), cut) if words]
    return found


def _is_attribution(unit: str) -> bool:
    """`The owner said:` or `User:`, never `Never:` or `Optional:`. A verb or a person word
    must name who spoke, and no word that turns or limits the rule may stand in it."""
    found = _ATTRIBUTION.fullmatch(unit)
    if not found or not (found["verb"] or found["who"].lower() in _PERSON):
        return False
    return not any(token in STRICT or token == NOT for token, _ in tokens(unit.rstrip(":")))


def _claim_parts(text: str) -> list[str]:
    # An ellipsis marks words left out of ONE sentence of the owner: the parts must match that
    # sentence in order, so the gap is only a space here. Joining two sentences of the owner
    # could turn "No. Commit to main." into "Never commit to main".
    parts = _UNIT_END.split(_GAP.sub(" ", text))
    if parts and _is_attribution(parts[0].strip()):
        parts = parts[1:]  # who said it and when, not part of the rule
    return [_unframed(part) for part in parts if tokens(_unframed(part))]


def _plain(text: str) -> str:
    """Text with only case, spaces and the marks at its end made the same."""
    return re.sub(r"\s+", " ", text).strip().rstrip(".!?;:, ").lower()


def _whole_prompt(text: str, evidence: list[Evidence]) -> Match | None:
    """The prompt that the claim copies whole, word for word, or None."""
    head, *rest = _UNIT_END.split(text.strip(), maxsplit=1)
    words = _plain(rest[0] if rest and _is_attribution(head.strip()) else text)
    found = next((e for e in evidence if e.kind == "prompt" and _plain(e.text) == words), None)
    return Match("prompt", found.text.strip()) if words and found else None


def run_matches(run: tuple[Token, ...], unit: tuple[Token, ...]) -> bool:
    """True when a run of the claim is a near-verbatim copy of one unit. See the module text."""
    if not run or len(run) < PRECISION * len(unit):
        return False

    @cache
    def fits(i: int, j: int) -> bool:
        if i == len(run):
            return not any(keep for _, keep in unit[j:])
        if len(unit) - j < len(run) - i:
            return False
        if unit[j][0] == run[i][0] and fits(i + 1, j + 1):
            return True
        return not unit[j][1] and fits(i, j + 1)

    return fits(0, 0)


def _matches(
    claim: list[tuple[Token, ...]], owner: list[tuple[str, tuple[Token, ...]]]
) -> list[str] | None:
    """The owner units, in order, when the claim's units split into runs in a row that each
    match one of them; else None."""
    done: list[list[str] | None] = [[]] + [None] * len(claim)
    for end in range(1, len(claim) + 1):
        for start in (start for start in range(end) if done[start] is not None):
            run = sum(claim[start:end], ())
            hit = next((text for text, unit in owner if run_matches(run, unit)), None)
            if hit is not None:
                done[end] = [*done[start], hit]
                break
    return done[-1] if claim else None


# How a claim joins the dialog's question to the label: `Q? LABEL.`, `Q: LABEL`, `Q - LABEL`.
_QUESTION_THEN_LABEL = re.compile(r"(?:[?.!]\s+|:\s+|\s+-\s+|\s*\u2014\s*)(?P<label>\S.*)")


def asked_sentence(question: str) -> str | None:
    """The sentence of a dialog's question that the owner answered: its last one, when it ends
    in `?`. The sentences before it are the agent's context, which the owner did not answer."""
    lines = [line for line in question.splitlines() if line.strip()]
    found = sentences(lines[-1]) if lines else []
    return found[-1] if found and ends_in_question(found[-1]) else None


def _with_question(text: str, item: Evidence) -> Match | None:
    """A claim of the dialog's question, then the label that the owner picked. The question part
    is the question's last sentence (`asked_sentence`) with only case, spaces and end marks
    changed; the label part matches the label by the rules of `_matches`. The agent's context
    before that sentence is never part of a claim."""
    asked = asked_sentence(item.question)
    question = _plain(asked or "")
    flat = " ".join(text.split())
    if not question or not flat.lower().startswith(question):
        return None
    rest = _QUESTION_THEN_LABEL.fullmatch(flat[len(question) :])
    if not rest:
        return None
    claim = [tokens(part) for part in _claim_parts(rest["label"])]
    found = _matches(claim, units(Evidence(item.kind, item.text)))
    if found is None:
        return None
    words = f"{asked} {' '.join(dict.fromkeys(found))}"
    return Match(item.kind, words, item, asked=True)


def best_match(text: str, evidence: list[Evidence]) -> Match | None:
    """The first piece of evidence that the claim copies, or None.

    A question states no rule, so a question in a claim matches no unit of the owner. A claim
    with a rule and a question binds when it is the owner's whole prompt, such as "ok let's make
    these optimizations. how?": the same words in the same order. Only case, spaces and the marks
    at the end can differ, so no question of the owner can move to a rule of another sentence.
    The question stays in the fact, so a reader sees it. A claim of a dialog's question and the
    label that the owner picked matches that pick (`_with_question`).
    """
    parts = _claim_parts(text)
    rules = [states_a_rule(part) for part in parts]
    if any(rules) and not all(rules) and (whole := _whole_prompt(text, evidence)):
        return whole
    claim = [tokens(part) for part in parts]
    for item in evidence:
        if item.question and (found := _with_question(text, item)):
            return found
        if (found := _matches(claim, units(item))) is not None:
            return Match(item.kind, " ".join(dict.fromkeys(found)), item)
    return None


def _info_question(sentence: str) -> bool:
    """A question that only asks for information: it opens with a wh word or `how`, and holds no
    word that turns or limits a rule and no fact id."""
    keys = {key for key, _ in tokens(sentence)}
    return (
        bool(_INFO_QUESTION.match(sentence))
        and not keys & (STRICT | {NOT})
        and not FACT_ID.search(sentence.lower())
    )


def _statements(prompt: str) -> list[str]:
    """The letters of each sentence of the prompt that is no question, or [] when a statement
    holds a word that is no a-z word, or when a question asks for more than information."""
    found = []
    for sentence in reply_sentences(prompt):
        if sentence.rstrip("*_\"')\u2019\u201d").endswith("?"):
            if not _info_question(sentence):
                return []
            continue
        if _OTHER_WORD.search(sentence):
            return []
        found.append(_APPROVAL_LEAD.sub("", _letters(sentence)))
    return found


def is_approval(prompt: str, strict: bool = False) -> bool:
    """True for a prompt that is only a short yes: `yes`, `go ahead`, `ok, do it`, `yes to all`.
    Questions of the owner can stand beside it: "What is X? Otherwise, go ahead." With `strict`,
    a word of it must be a strict yes (STRICT_ALL): `ok` and `sure, go ahead` are loose.

    `ok thanks`, `correct`, `I'll do it`, `yes 2` and `yes, and also ...` approve no rule.
    """
    said = _statements(prompt)
    if not said or not all(_ALL_RUN.fullmatch(part) for part in said):
        return False
    return not strict or not all(_LOOSE_RUN.fullmatch(part) for part in said)


Selection = tuple[str, tuple[int, ...]]  # ("all" | "some" | "all_but" | "none", item numbers)
_NUM = r"#?[1-9]\d*(?:\s*(?:-|\u2013|to)\s*#?[1-9]\d*)?"
_NUMS = rf"{_NUM}(?:(?:\s*(?:,\s*(?:and\s+|&\s*)?|and\s+|&\s*)|\s+){_NUM})*"
_GOOD = r"(?:good|ok|okay|fine|approved|yes)"
_SOME = re.compile(
    r"(?:(?P<lead>[a-z ,']+?),?\s+(?:to\s+)?)?"
    rf"(?P<nums>{_NUMS})(?:\s+only)?(?:\s+(?:look|looks|are|is))?(?:,?\s+{_GOOD})?(?:,?\s+please)?"
)
# Besides an all-word run, these words may lead the numbers of a pick: "go with 2", "just 2".
_PICK_LEADS = frozenset({"go with", "go ahead with", "only", "just"})
# The lead of "all but 2" is any all-word run: "ok but not 2", "sure, go ahead except 3".
_ALL_BUT = re.compile(
    r"(?P<lead>[a-z ,']+?),?\s+(?:but|except)\s+(?:not\s+|skip\s+|without\s+)?"
    rf"(?P<nums>{_NUMS})"
    rf"|(?:skip|not|except|without)\s+(?P<rest_nums>{_NUMS}),?\s+(?:the\s+)?(?:rest|others)"
    rf"(?:\s+(?:look|looks|are|is))?\s+{_GOOD}"
)
_RANGE = re.compile(r"#?(\d+)(?:\s*(?:-|\u2013|to)\s*#?(\d+))?")
# Past this, a number names no item: a range such as "1-1000" selects nothing.
_MAX_NUMBER = 99


def _numbers(nums: str) -> tuple[int, ...] | None:
    found: list[int] = []
    for low, high in _RANGE.findall(nums):
        first, last = int(low), int(high or low)
        if last < first:
            return None
        found += [last] if last > _MAX_NUMBER else list(range(first, last + 1))
    return tuple(dict.fromkeys(found))


def reply_selection(sentence: str) -> Selection | None:
    """What one sentence of the owner's reply selects of a numbered block, in a closed grammar:
    "yes to all", "2", "1-3 look ok", "all but 2", "no". Case and end marks do not count. Any
    other sentence gives None."""
    text = " ".join(sentence.strip().strip("*_\"'`").strip().rstrip(".!?").lower().split())
    if not _OTHER_WORD.search(text):
        if _ALL_RUN.fullmatch(_letters(text)):
            return ("all", ())
        if _letters(text) in NONE_REPLIES:
            return ("none", ())
        return None
    for kind, pattern in (("all_but", _ALL_BUT), ("some", _SOME)):
        found = pattern.fullmatch(text)
        if not found or not _approving_lead(found.groupdict().get("lead"), kind):
            continue
        if nums := _numbers(found["nums"] or found.groupdict().get("rest_nums") or ""):
            return (kind, nums)
    return None


def _approving_lead(lead: str | None, kind: str) -> bool:
    """The words before the numbers say yes: "ok but not 2", "yes to 2", "go with 2"."""
    if lead is None:
        return True
    words = _letters(lead)
    return bool(_ALL_RUN.fullmatch(words)) or (kind == "some" and words in _PICK_LEADS)


def approves_recs(prompt: str) -> bool:
    """True for a prompt that is a short yes to the agent's recommendation: `go with your recs`,
    `What is X? Otherwise, I'll go with your recs`. `go with your rec, but skip the docs` is
    not."""
    said = _statements(prompt)
    return any(_REC_RUN.fullmatch(part) for part in said) and all(
        _APPROVAL_RUN.fullmatch(part) or _REC_RUN.fullmatch(part) for part in said
    )


def _said_words(text: str) -> str:
    """The claim with no `The owner said:` lead and no rule frame."""
    parts = [part for part in _UNIT_END.split(_GAP.sub(" ", text)) if part.strip()]
    if parts and _is_attribution(parts[0].strip()):
        parts = parts[1:]
    return " ".join(_unframed(part) for part in parts)


def only_approval(text: str) -> bool:
    """True for a claim whose words say nothing, with `The owner said:` or not: `yes`, `ok`, and
    a claim with no letter and no digit, such as an emoji.

    It tells a later reader nothing. The words of the proposal that the yes approved do.
    """
    rest = _said_words(text)
    if not _LETTER_OR_DIGIT.search(rest):
        return True
    if all(reply_selection(sentence) for sentence in sentences(rest)):
        return True  # "3", "i approve", "1-3 look ok": the reply, not what it approved
    return not _OTHER_MARK.search(rest) and bool(_NOTHING_RUN.fullmatch(_letters(rest)))


def bare_answer(text: str) -> bool:
    """True for a claim that is only an answer: `only_approval`, or only numbers, single letters
    and ANSWER_WORDS (`Yes, every one`, `both`, `option B`). What it answers is the agent's
    reading, not the owner's words. `#42` and `0018` name work, so they are no answer."""
    if only_approval(text):
        return True
    found = _WORD_OR_NUMBER.findall(_said_words(text))
    return bool(found) and all(
        _ITEM_NUMBER.fullmatch(word) or len(word) == 1 or word.lower() in ANSWER_WORDS
        for word in found
    )


# What a typed sentence lacks when it says nothing alone. English only, and a missed one costs
# only what each such note cost before.
_ASIDE = re.compile(r"\([^()]*\)")
# Words that can stand before the first word that points, as in "so all these should go".
_FILLERS = (
    r"(?:(?>so|and|but|also|then|well|yes|yeah|ok|okay|no|maybe|i think(?: that)?|assuming"
    r"|all(?: of)?)\b[\s,]*)*"
)
# A first word that points outside the sentence. "This project" and "this week" name their thing.
_POINTS = re.compile(
    rf"(?i)^\W*{_FILLERS}(?:it|its|they|them|their|these|those|that|this)\b"
    r"(?!\s+(?:repo|repository|project|codebase|product|tool|app|package|library|machine"
    r"|day|week|month|year|time)s?\b)"
)
_HALF = re.compile(r"(?i)^\W*(?:assuming|so that|such as|for example|which|you know)\b")
# "..., then yes, I want it": a yes to something that the sentence does not name.
_YES_TO_IT = re.compile(
    r"(?i)\b(?:yes|yeah|yep|sure|ok|okay)\b,?(?:\s+[\w'\u2019]+){0,3}"
    r"\s+(?:it|that|this|them|these|those|one)\W*$"
)
_SAYS_YES = re.compile(r"(?i)\b(?:yes|yeah|yep|sure|approve[ds]?|(?<!you )agreed?|go ahead|lgtm)\b")
_WISH = re.compile(
    r"(?i)^\W*(?:i(?:['\u2019]d| would) like to|i want to|i wanna|let me|let['\u2019]?s)\s+"
    r"(?:run|see|look|check|open|show|try|start)\b"
)


def lacks(text: str) -> str | None:
    """Why a claim says nothing alone, or None: "question" and "wish" (to run or to see something
    now) state nothing, "part" is half a sentence, or points at words it does not hold, and "yes"
    is such a part that says yes, so what it approves is only the agent's reading."""
    head, *rest = _UNIT_END.split(text.strip(), maxsplit=1)
    if rest and _is_attribution(head.strip()):
        text = rest[0]
    bare = _ASIDE.sub(" ", text)
    if not _LETTER_OR_DIGIT.search(bare):
        return "part" if _LETTER_OR_DIGIT.search(text) else None
    said = [part for part in _UNIT_END.split(bare) if _LETTER_OR_DIGIT.search(part)]
    stated = [part for part in said if not (ends_in_question(part) or _QUESTION.match(part))]
    if not stated:
        return "question"
    if all(_WISH.match(part) and not _STANDING.search(part) for part in stated):
        return "wish"
    if _YES_TO_IT.search(bare):
        return "yes"
    if _POINTS.match(stated[0]) or _HALF.match(stated[0]) or len(stated) < len(said):
        return "yes" if _SAYS_YES.search(bare) else "part"
    return None


_APPROVAL_WORDS = re.compile(
    r"(?i)\b(?:approv|authori[sz]|permi(?:t|ss)|allow|consent|agree|sign(?:ed|s)?[- ]off"
    r"|green[- ]?light|go(?:es)?[- ]ahead|ok(?:ay)?(?:['\u2019]?e?d)?\b|lgtm|yes\b|confirm|may\b)"
)


def speaks_of_approval(text: str) -> bool:
    """The text holds a word of an approval, which only the owner's own words may state."""
    return bool(_APPROVAL_WORDS.search(text))


def copies(text: str, kind: str, words: str) -> bool:
    """`text` copies `words`, which the owner said (`owner_words` of a fact)."""
    return best_match(text, [Evidence(kind, words)]) is not None


def ends_in_question(sentence: str) -> bool:
    return sentence.rstrip(_CLOSING_MARKS).endswith("?")


def opens_an_ask(sentence: str) -> bool:
    """The sentence opens with an ask form of the agent: `Shall I`, `Do you want me to`, ..."""
    return bool(_ASK.match(sentence))


def asked_text(span: str) -> str:
    """The words that an ask proposes, with its ask form gone: "Shall I save the rule: X?" is
    "X"."""
    return _asked(span.strip(" *_")).strip()


def saves_a_rule(sentence: str) -> bool:
    """A save ask that names a rule: `Shall I save the rule: ...`, `Shall I add a rule that`."""
    asking = _ASK.match(sentence)
    rest = _SAVE_REST.match(sentence[asking.end() :]) if asking else None
    return bool(rest) and "rule" in rest[0].lower()


def save_ask(sentence: str) -> bool:
    """The sentence asks to save words: `Shall I save the rule: ...`, `Shall I remember that`."""
    asking = _ASK.match(sentence)
    return bool(asking) and bool(_SAVE_REST.match(sentence[asking.end() :]))


def final_question(message: str) -> str | None:
    """The sentence that ends the agent's message, when it is a question, or None.

    A short "yes" answers that question, and nothing else of the message.
    """
    found = sentences(message)
    last = found[-1] if found else ""
    return last if ends_in_question(last) else None


# The agent recommends in its own words: "I recommend ...", "we'd suggest ...", "my recs", or
# "..., and I recommend ..." at the start of a clause. A report of what a page or a README
# recommends is no recommendation of the agent. A clause after `:` does not count: "The page
# says: we recommend ..." is a report.
_RECOMMENDS = re.compile(
    r"(?i)(?:^[^\w\"\u201c\u2018]*|[,;\u2013\u2014]\s*(?:(?:and|so|but|then)\s+)?)"
    r"(?:i|we)(?:['\u2019]d| would)? (?:recommend|suggest)\b"
    r"|\bmy (?:recs?|recommendations?|suggestions?)\b"
)
# A line that is only a heading such as `**Recommendations:**` or `## Recs`.
_REC_HEADING = re.compile(r"(?i)^[\s#*_]*(?:recs?|recommendations?)[\s*_]*:?[\s*_]*$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+\u2022]|\d+[.)])\s")


def _opens_list(line: str) -> bool:
    """A heading line (_REC_HEADING), or a line that recommends and ends in `:` ("**My recs:**")."""
    if _REC_HEADING.match(line):
        return True
    said = any(_RECOMMENDS.search(sentence) for sentence in sentences(line))
    return said and line.rstrip("*_ ").endswith(":")


def _block_start(lines: list[str]) -> int | None:
    """Where the last recommendation starts: the last line that opens a list, or else the first
    line of the last paragraph (text between blank lines) that holds a sentence that recommends."""
    opens = [i for i, line in enumerate(lines) if _opens_list(line)]
    if opens:
        return opens[-1]
    says = [i for i, line in enumerate(lines) if any(map(_RECOMMENDS.search, sentences(line)))]
    if not says:
        return None
    start = says[-1]
    while start and lines[start - 1].strip():
        start -= 1
    return start


def recommended(message: str) -> list[str]:
    """The agent's last recommendation: from where it starts (`_block_start`), the sentences that
    recommend (_RECOMMENDS) and each list item under a line that opens a list. A blank line keeps
    that list open, and another line ends it. An earlier recommendation counts for nothing, and
    neither does a report. Text after it, such as a sign-off, may stand; text there that names a
    fact makes the whole message approve nothing."""
    lines = message.splitlines()
    start = _block_start(lines)
    found: list[str] = []
    rest: list[str] = []
    listed = False
    for line in lines[start:] if start is not None else []:
        if not line.strip():
            continue
        if listed and _LIST_ITEM.match(line):
            found += sentences(line)
            continue
        if _REC_HEADING.match(line):
            found.append(line.strip())
            listed = True
            continue
        said = [sentence for sentence in sentences(line) if _RECOMMENDS.search(sentence)]
        found += said
        rest += [sentence for sentence in sentences(line) if sentence not in said]
        listed = bool(said) and line.rstrip("*_ ").endswith(":")
    return [] if any(FACT_ID.search(sentence.lower()) for sentence in rest) else found


def sentences(text: str) -> list[str]:
    """The sentences of a text: it splits at `.`, `!` or `?` before a space, and at line breaks."""
    return [part.strip() for part in _SENTENCE_END.split(text.strip()) if part.strip()]


# A line that opens with a number marker and has words after it is an item of a list that the
# owner writes: "1. fix the flaky test" is the owner's task, not a pick of item 1.
_NUMBERED_LINE = re.compile(r"\s*(?:\*\*)?(\d+)[.):](?:\*\*)?\s+(\S.*)")


def reply_sentences(text: str) -> list[str]:
    """The sentences of the owner's reply, read line by line. A numbered line is one sentence,
    so its number is never a selection, except for a line that only says yes to its item:
    "1. yes" or "2: ok" answers item 1 or 2 of the agent's numbered asks, as "1" or "2" does."""
    found: list[str] = []
    for line in text.splitlines():
        if numbered := _NUMBERED_LINE.match(line):
            says = numbered[2].strip().strip("*_").rstrip(".!")
            yes = not _OTHER_WORD.search(says) and _APPROVAL_RUN.fullmatch(_letters(says))
            found.append(numbered[1] if yes else line.strip())
        else:
            found += sentences(line)
    return found


def join_labels(labels: list[str]) -> str:
    """The labels of a multi-select as Claude Code (2.1.325) joins them: with ", ", and a label
    that holds ", " or a double quote in JSON quotes."""
    return ", ".join(
        json.dumps(x, ensure_ascii=False) if ", " in x or '"' in x else x for x in labels
    )


def split_labels(answer: str) -> list[str] | None:
    """The parts of an answer that `join_labels` made, read as Claude Code reads them, or None
    when the answer has another shape."""
    parts, rest = [], answer
    while True:
        if rest.startswith('"'):
            try:
                part, end = json.JSONDecoder().raw_decode(rest)
            except ValueError:
                return None
            if not isinstance(part, str):
                return None
            rest = rest[end:]
        else:
            part, comma, tail = rest.partition(", ")
            if '"' in part:
                return None
            rest = comma + tail
        parts.append(part)
        if not rest:
            return parts
        if not rest.startswith(", ") or rest == ", ":
            return None
        rest = rest[2:]


def choice_evidence(labels: list[str], answer: str) -> Evidence | None:
    """What the owner chose in an agent question.

    The question, the descriptions and the labels are the agent's words. An answer that is one
    label, or labels joined as `join_labels` joins them, is a pick of those labels. An answer that
    holds the text of a label in another shape is a choice too, never words that the owner typed,
    so no label can end a fact. Only an answer with no label in it is the owner's own words.
    """
    labels = [label.strip() for label in labels if label.strip()]
    reply = answer.strip()
    if not reply:
        return None
    parts = [reply] if reply in labels else split_labels(reply) or []
    if parts and all(part in labels for part in parts):
        return Evidence("choice", "\n".join(parts))
    if any(_holds_label(reply, label) for label in labels):
        return Evidence("choice", reply)
    return Evidence("prompt", reply)


FACT_ID = re.compile(r"\bf-\d{8}-[0-9a-f]{4,}\b")


def _holds_label(reply: str, label: str) -> bool:
    """A long label, or one that names a fact, as a whole phrase of the reply.

    A short label such as "No" inside free text ("No, use staging") stays the owner's words.
    """
    if len(label.split()) < 3 and not FACT_ID.search(label):
        return False
    return re.search(rf"(?<!\w){re.escape(label)}(?!\w)", reply, re.IGNORECASE) is not None
