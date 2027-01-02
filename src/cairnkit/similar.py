"""When are two facts the same thing said twice?

Two tests:

- `repeat_key`: the same text, byte for byte, apart from whitespace and a final `.`, `,`, `;` or
  `:`. Only this test lets the code end a fact with no agent. A case, a plural, a stop word or a
  symbol can make a different fact: `Foo` and `foo`, `users` and `user`, `-1` and `1`.
- `similarity`: at least 75 percent of the words (Jaccard), with a plural and a stop word ignored.
  This test only flags a pair for an agent, so a false match costs one look and loses nothing.

`differ_on_purpose` then takes the pairs that are separate facts out of the agent's task.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import islice

from cairnkit import deadline
from cairnkit.ranking import STOPWORDS, index_words
from cairnkit.state import effective_status

NEAR = 0.75
# Same area and this much overlap: 11 of 13 stale pairs and 0 false pairs on the fixture.
# See docs/forgetting-tests.md. The fixture is hand-written, so this only prompts the agent.
CONFLICT_OVERLAP = 0.25
# The hint after a save names this many older facts at most.
NAMED = 3
# A new fact with one of these words can tell of a change, so its closest older facts are named.
CHANGE = re.compile(
    r"\b(now|no longer|any ?more|instead|from now on|as of|used to|until now|previously|formerly|"
    r"chang(?:e|es|ed)|switch(?:ed|es)?|mov(?:ed|es)|replac(?:ed|es|ing)|supersed(?:ed|es)|"
    r"drop(?:ped|s)|remov(?:ed|es)|retired|renamed|revert(?:ed|s)|gone|"
    r"rais(?:ed|es)|lower(?:ed|s)|increas(?:ed|es)|reduc(?:ed|es)|bumped)\b",
    re.IGNORECASE,
)
# About 0.1 s. A hook runs this at each session start and each write.
MAX_COMPARISONS = 30_000

# `!` and `?` stay: `println!` is not `println`, and `is it on?` is not `is it on`.
_FINAL_MARKS = ".,;: "
STOP_WORDS = {"a", "an", "the", "is", "are"}
_WORD = re.compile(r"[^\W_]+")


def repeat_key(text: str) -> str:
    """Two texts are a repeat when this key is the same. A text of marks alone keeps its marks."""
    flat = " ".join(text.split())
    return flat.rstrip(_FINAL_MARKS) or flat


def said_key(state: dict) -> str:
    """`repeat_key` of a fact. The same words of the owner about another topic are another fact.
    A rule has no topic."""
    key, about = repeat_key(str(state.get("text", ""))), str(state.get("about") or "")
    if state.get("kind") == "rule":
        return key
    return f"{key}\n{' '.join(about.lower().split())}" if key and about else key


def tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _singular(word: str) -> str:
    """One form for a word and its plural. It is a key, so it need not be a real word."""
    if not word.isalpha():
        return word
    if word.endswith(("ch", "sh", "ss", "x", "z")):  # branch and branches, cache and caches
        return word + "e"
    if len(word) < 4 or word.endswith(("us", "is")) or not word.endswith("s"):
        return word
    return word[:-3] + "y" if word.endswith("ies") else word[:-1]


def analyze(text: str) -> set[str]:
    """The words that `similarity` compares."""
    return {_singular(word) for word in tokens(text) if word not in STOP_WORDS}


def similarity(a: set[str], b: set[str]) -> float | None:
    """The overlap when the two word sets are similar, else None. This only flags a pair."""
    score = overlap(a, b)
    return score if score >= NEAR else None


@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    score: float


def differ_on_purpose(a: set[str], b: set[str]) -> bool:
    """True when a similar pair is two facts: one word swapped, or a change in numbers alone.

    `port 8080` and `port 9090` both stay and lose nothing. On the labelled set, a swap is a repeat
    in 1 of 10 pairs. A word added is a repeat in 13 of 19, so an added word stays in the task.
    """
    only_a, only_b = a - b, b - a
    if len(only_a) == 1 and len(only_b) == 1:
        return True
    changed = only_a | only_b
    return bool(changed) and all(any(char.isdigit() for char in word) for word in changed)


def similar_pairs(words: dict[str, set[str]], limit: int = MAX_COMPARISONS) -> list[Pair]:
    """Similar pairs among {id: word set}, with at most `limit` comparisons in all.

    A prefix filter finds them. Facts that use few distinct words defeat the filter, so each fact
    gets an equal share of the comparisons, nearest ids first. A real pair deep in a large memory
    still gets its turn, and a pair that shares a rare word comes first in that share.
    """
    freq = Counter(word for w in words.values() for word in w)
    share = limit // max(len(words), 1)
    index: dict[str, list[str]] = defaultdict(list)
    found: list[Pair] = []
    for fid in sorted(words, reverse=True):
        if not deadline.has_time():
            break
        ws = sorted(words[fid], key=lambda w: (freq[w], w))
        compared: set[str] = set()
        for word in ws[: len(ws) - math.ceil(NEAR * len(ws)) + 1]:
            for other in reversed(index[word][-share:] if share else ()):
                if len(compared) >= share:
                    break
                if other not in compared:
                    compared.add(other)
                    score = similarity(words[fid], words[other])
                    if score is not None:
                        found.append(Pair(fid, other, score))
            index[word].append(fid)
    return found


def _subject(state: dict) -> set[str]:
    """The words of a fact that say what it is about, so without the words of CHANGE.

    A line that another program wrote can hold any value in a field, such as a number as a tag.
    """
    parts = [state.get(name) for name in ("summary", "text", "area")]
    for name in ("tags", "files"):
        value = state.get(name)
        parts += value if isinstance(value, list) else [value]
    text = " ".join(str(part) for part in parts if part is not None)
    return set(index_words(CHANGE.sub(" ", text))) - STOPWORDS


def _closest(fact: dict, states: list[dict]) -> list[dict]:
    """The states that share a word with the fact, closest first. A rare word weighs more."""
    words = {s["id"]: _subject(s) for s in (*states, fact)}
    held = Counter(word for found in words.values() for word in found)
    weight = {word: math.log(1 + len(words) / n) ** 2 for word, n in held.items()}

    def size(found: set[str]) -> float:
        return sum(weight[word] for word in found)

    mine = words[fact["id"]]
    share = {
        s["id"]: size(mine & words[s["id"]]) / math.sqrt(size(words[s["id"]]))
        for s in states
        if mine & words[s["id"]]
    }
    found = [s for s in states if s["id"] in share]
    return sorted(found, key=lambda s: (-share[s["id"]], s["id"]))


def possible_conflicts(memory, fact: dict, moment, is_merged, skip=frozenset()) -> list[dict]:
    """Older active facts that the fact may replace, at most NAMED, and none of `skip`. It only
    prompts.

    A fact that tells of a change (CHANGE) names its closest facts of every area. Any other fact
    names only facts of its own area that share enough words to disagree. The end of a short-term
    fact can cost a git call, so it is read last, and only for a fact that can be named.
    """
    states = [
        s
        for s in memory.states.values()
        if s["id"] != fact["id"]
        and s["id"] not in skip
        and s.get("kind") != "rule"
        and s.get("status", "active") == "active"
    ]
    area = fact.get("area")
    if CHANGE.search(fact["text"]):
        ranked = _closest(fact, states)
    elif area and area != "general":
        words = tokens(fact["text"])
        rows = [
            (overlap(words, tokens(str(s.get("text", "")))), s)
            for s in states
            if s.get("area") == area
        ]
        rows = [row for row in rows if row[0] >= CONFLICT_OVERLAP]
        ranked = [s for _, s in sorted(rows, key=lambda row: (-row[0], row[1]["id"]))]
    else:
        return []
    active = (s for s in ranked if effective_status(s, moment, is_merged)[0] == "active")
    return list(islice(active, NAMED))
