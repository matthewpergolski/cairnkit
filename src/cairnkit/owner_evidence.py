"""What the owner said in a session, kept so that a `told` claim of an agent can be checked.

The data shape: one file for each session, `<memory>/.sessions/<id>.owner.json`, beside the session
state (see session.py), so the other hooks of a session do not read or write it.

    {"root": checkout path,
     "agent": the agent tool of the session,
     "ids": [the session ids that the hooks saw, newest last],
     "transcripts": [the transcript paths of the session, at most TRANSCRIPTS_KEPT, newest last],
     "built": the one of them that the hook built because no payload named it, or absent,
     "prompts": [{"at", "text", "kind"?}],  # the newest PROMPTS_KEPT typed prompts, and the
                                           # newest PASTES_KEPT paste bodies ("kind": "pasted")
     "choices": [{"at", "kind", "text", "answer", "question"?, "cut"?}],  # this turn only
     "approval": {"at", "prompt", "items", "open", "recs"?, "unasked"?} | null}  # what this
                                         # turn's reply approved; "unasked": it picked from a
                                         # numbered list that held no asks, and approved nothing

A prompt keeps only what the owner typed (`signals.owner_parts`): a quoted line, a side agent's note
and a quoted sentence are someone else's words. A paste body is kept apart, as a "pasted" row: it
confirms a fact, never a rule, and never ends a fact. A paste of the owner's own input (its first
line starts with Claude Code's input glyph) only answers a closing question. A free answer to an
agent question and a note on a pick are cleaned the same way. The proof cleans the transcript's
prompts the same way. Each text is masked as a whole, then cut. Each prompt that the owner sent
starts a turn, so it clears the choices and the approval of the turn before, also when it holds no
typed word or its words are kept as no evidence because they name a command of this tool; a prompt
that a tool wrote and a side agent's note leave them. The prompt hook writes it, and the hook after
a tool adds the label that the owner picked in an agent question; that pick ends the approval of
the turn. `memory add` reads it (`check_claim`), and so does `memory change` when an agent ends a
fact that a person stated (`names_ids`).

The approval. When the owner's own words are a reply (a short yes, see `is_approval`, or a
selection such as "2" or "1-3 look ok", see `reply_selection`), the prompt hook reads the
agent's last message from the transcript of the session (`transcripts.locate`). Only its asks
count (`closing_asks`): each item of a numbered list of asks that ends the message, or else the
ask that ends it. Each approved item is its ask span alone (`ask_span`), never the context
before it: that is often a report of what a tool or a page said, which the owner did not
approve. An item that offers a choice is kept as open: the reply approved no single meaning. A
tool step after the message, or a message that ends in no ask, gives no approval. A yes to the
recommendation ("go with your recs", `approves_recs`) approves only the sentences that recommend
(`recommended`), not the closing question. The proof must find the whole proposal in one agent
message.

The transcript proves the evidence. Any process of the same user can pipe a payload into
`memory hook prompt`, so for a tool whose transcript cairnkit reads (transcripts.READERS),
`check_claim` counts a prompt only when the transcript holds it as an owner prompt, an approval
only when it holds the "yes" and the question, and an answer only when the result of an agent
question holds it. A message that the owner typed while the agent worked is an owner prompt too:
Claude Code runs the prompt hook for it between tool calls, and records it as a queued attachment
(`transcripts._typed_queued`). It reads the transcript when the claim is checked, not in the
prompt hook, because the tool may write the prompt to the transcript after the hook runs. The
transcript of a session is the one that the payload names (`transcript_path`), or, for a tool
whose payload names none, the one that `transcripts.locate` builds: Grok's folder of the session,
OpenCode's database and the session id, Pi's session file. The first prompt of a session fixes
its transcript, and a prompt that names another one is not kept. A path that the hook built is
a guess, so a later prompt that names the same file, or for Grok the folder of the same session
id, replaces it (`transcripts.same_session`). Only a session start of the same session (a
resume, a compaction, a clear or a fork) adds a new one, because the tool may write a resumed
session to a new file. The proof reads the newest transcript and the one before
it. A transcript that cannot be read proves nothing, and neither does a Grok, OpenCode or Pi
session in no checkout of this project. For a tool with no reader (Cursor) there is no
transcript to read, so its evidence counts as kept: that is a known limit.

The real limit. This guard stops a confused agent and a naive injection, not a determined forger.
Any process of the user can write a fake transcript, the evidence file itself, or an instruction
file that loads. The before-shell hook (forgery.py) refuses some such commands in the agent's
shell, by their words only: it is a speed bump, not a proof.

How `memory add` finds its session (`session_file`). Claude Code, Codex and Grok put a session id
in the shell of the agent (SESSION_ENV). The hooks keep each id that they see for a session: the
payload's id, and the id in the hook's own environment. A session file is the agent's own when one
of its ids is in the agent's shell. A file is open when its newest owner prompt is less than
OPEN_SECONDS old. The claim takes, in this order: the one own file that is open; else the one own
file; else, only when the session has no own file at all, the one open file of this checkout. No
file, or a choice between two, gives no evidence, and the claim stays unconfirmed.

The open file of this checkout is the fallback for an agent with no id in its shell (Cursor, Pi,
OpenCode). A session that kept evidence never borrows another session's words, also when it has
been quiet for a while; after a resume the hooks record the shell's id as an alias, so the own
file is still found. What a claim binds is only what the owner typed in that session, and for a
tool in transcripts.READERS that session's transcript must prove it.
"""

from __future__ import annotations

import contextlib
import json
import os
import posixpath
import re
import time
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from cairnkit import enforcement, plainfile, transcripts
from cairnkit.memory import Memory
from cairnkit.ranking import ID
from cairnkit.schema import MAX_TEXT
from cairnkit.secretscan import mask
from cairnkit.selection import clean, load_text, person_said, shell_word, topic
from cairnkit.session import state_path, write_state
from cairnkit.signals import (
    NOT_TYPED,
    PASTE,
    QUOTE_PAIR,
    TUI_GLYPHS,
    OwnerParts,
    owner_parts,
    owner_typed,
    starts_a_turn,
    without_quoted_sentences,
)
from cairnkit.skills import running_tool
from cairnkit.told_match import (
    APPROVALS,
    NOT,
    Evidence,
    Match,
    approves_recs,
    asked_sentence,
    asked_text,
    bare_answer,
    best_match,
    choice_evidence,
    ends_in_question,
    final_question,
    is_approval,
    join_labels,
    opens_an_ask,
    recommended,
    reply_selection,
    reply_sentences,
    save_ask,
    saves_a_rule,
    sentences,
    stem,
    tokens,
)
from cairnkit.transcripts import (
    AgentText,
    Event,
    HelperStart,
    OwnerPrompt,
    ToolCall,
    ToolResult,
    Unread,
    block_texts,
)

PROMPTS_KEPT = 12
PROMPT_CHARS = 1500
# Pastes are kept apart from typed prompts, so a run of pastes pushes out no typed prompt.
PASTES_KEPT = 4
CHOICES_KEPT = 8
CHOICE_CHARS = 1000
PROPOSAL_CHARS = 1200
TAIL_BYTES = 512 * 1024
# The proof reads the end of the transcript. Older owner words are unproven, so they confirm
# nothing, which is the safe side; a told add stays fast in a long session.
PROOF_BYTES = 4 * 1024 * 1024
PROOF_AGENT_TEXTS = 20
OPEN_SECONDS = 1800
TRANSCRIPTS_KEPT = 2
IDS_KEPT = 8
# The variable that holds the session id in the agent's shell, for each tool. Claude Code sets it
# for each shell command and each hook from the current session (read in its binary, 2.1.319).
# Codex 0.153.4 sets it to the thread id, and Grok 1.0.70 to the session id (measured: each
# equals the id of the session's transcript). Codex also sets CODEX_SESSION_ID, but in a
# helper's shell that is the id of the parent's thread (measured), so it names no session.
AGENT_ENV = {
    "claude": "CLAUDE_CODE_SESSION_ID",
    "codex": "CODEX_THREAD_ID",
    "grok": "GROK_SESSION_ID",
}
SESSION_ENV = tuple(AGENT_ENV.values())
QUESTION_TOOL = "AskUserQuestion"
ANSWER_PAIR = re.compile(r'"([^"]*)"="([^"]*)"')
# How the tool result text that the model reads holds an answer: a pick, and the words that the
# owner typed instead of a pick (Claude Code 2.1.325; "They also wrote" in a follow-up round).
ANSWER_FORMS = ('="{}"', "The user responded: {}", 'They also wrote: "{}"')
# The answer row of a question with the notes that the owner added to a pick, as Claude Code
# (2.1.328) writes it in the result text: the pick, the preview of the pick, then the notes. An
# answer of NOTES_ONLY is no pick, and the row then shows NO_PICK.
NOTE_ROW = '"{question}"={pick}{preview} notes: {note}'
NO_PICK = "(no option selected)"
NOTES_ONLY = "(notes only)"
# What follows a row: the next row, or the end of the answers. A row that a longer note goes on
# from (`... notes: Push to main` in `... notes: Push to main unless CI is red`) is no proof.
NOTE_ROW_END = r'(?=, "|\.(?: You can now continue| They also wrote| Call |\Z))'
ANSWER_MARKS = (*(form.partition("{}")[0] for form in ANSWER_FORMS), " notes: ")
RESPONDED = "The user responded: "
# The result text of a dialog that closed while the owner was away (Claude Code 2.1.325).
AWAY = ("the user may be away from keyboard", "Before going idle the user had selected: ")
VIA = {
    "prompt": "words the owner typed in this session",
    "pasted": "text the owner pasted in this session",
    "choice": "the option the owner picked in this turn",
    "approval": "the proposal the owner approved in this turn",
    "recs": "the proposal the owner approved in this turn (a yes to the recommendations)",
}


APPROVAL_ONLY = (
    'its words are only a reply such as "yes" or "ok", which says nothing to a later reader'
)
NO_COPY = "it is no copy of one sentence the owner said in this session"
OPEN_CHOICE = "the reply approved an ask that offers a choice, and it picks no option"
PASTED_RULE = (
    "the owner's words for it are only in text that the owner pasted, and a pasted rule could "
    "be anyone's words"
)
# A label this short says nothing alone ("Both specs"), so it binds only with its question.
SHORT_LABEL_WORDS = 4
SHORT_PICK = "its words are only a short label that the owner picked, without its question"


@dataclass(frozen=True)
class Verdict:
    bound: bool
    via: str  # a VIA value when bound, else why not
    match: Match | None = None  # what of the owner's evidence the claim copies
    # One closing question can confirm the claim: the check read proven evidence, and the
    # claim only does not copy it. A structural failure (no evidence, no transcript) is not.
    askable: bool = False
    refusal: str = ""  # when set, `memory add` writes nothing and prints this
    # This turn's reply picked from, or said yes to, a numbered list that held no asks.
    unasked: bool = False


def evidence_path(memory: Memory, key: str) -> Path:
    state = state_path(memory, key)
    return state.with_name(state.stem + ".owner.json")


def _read(path: Path) -> dict:
    try:
        data = json.loads(plainfile.read_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _kept(memory: Memory, text: str, width: int) -> str:
    """The masked text, cut to width. The whole text is masked before the cut, so no cut leaves
    part of a secret: a raw cut first could split a value, and its first half would not look
    secret to the mask."""
    return mask(text, memory.env)[:width]


def _list(data: dict, name: str) -> list[dict]:
    rows = data.get(name)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _ids(data: dict, key: str, agent: str) -> list[str]:
    """The session ids kept, with the payload's id and the id in this hook's environment."""
    found = _strings(data, "ids")
    name = AGENT_ENV.get(agent)
    found += [key, *([os.environ[name]] if name and os.environ.get(name) else [])]
    return list(dict.fromkeys(found))[-IDS_KEPT:]


def _strings(data: dict, name: str) -> list[str]:
    items = data.get(name)
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, str) and item]


def _transcripts(data: dict) -> list[str]:
    return _strings(data, "transcripts")


def note_start(memory: Memory, key: str, agent: str, payload: dict) -> None:
    """A session resumes, is compacted, cleared or forked. When it has evidence, keep its ids, and
    make the transcript that the payload names the newest one of the session. A session with no
    evidence gets its transcript from its first prompt."""
    path = evidence_path(memory, key)
    data = _read(path)
    if not data:
        return
    known = _transcripts(data)
    transcript, built = transcripts.locate(agent, payload)
    if transcript:
        known = [item for item in known if item != transcript] + [transcript]
    known = known[-TRANSCRIPTS_KEPT:]
    data.update(
        root=str(memory.project.root),
        agent=agent,
        ids=_ids(data, key, agent),
        transcripts=known,
        built=transcript if built else data.get("built"),
    )
    if data["built"] not in known:
        del data["built"]
    write_state(memory, path, data)


def _of_session(agent: str, old: dict, transcript: str | None, built: bool) -> list[str] | None:
    """The transcripts of the session with the one of this prompt, or None when this prompt is
    of another transcript. A path that the hook built gives way to a named one of the same
    session (`transcripts.same_session`)."""
    known = _transcripts(old)
    if not known or transcript in known:
        return known or ([transcript] if transcript else [])
    guess = old.get("built")
    if transcript and built:
        return known if any(transcripts.same_session(agent, transcript, k) for k in known) else None
    if transcript and guess in known and transcripts.same_session(agent, guess, transcript):
        return [transcript if item == guess else item for item in known]
    return None


def note_prompt(memory: Memory, key: str, agent: str, payload: dict) -> list[str]:
    """Keep an owner prompt. For a reply, keep the asks of the agent that it approved. Return
    what the agent must hear of the pending asks (`pending_asks`).

    Each prompt that the owner sent starts a turn (`starts_a_turn`), so it ends the choices and
    the approval of the turn before, also when it holds only a quote or a paste, or names a
    command of this tool, and so keeps nothing of its own. A prompt that the owner did not send
    (a task notification, a `memory check` line, a side agent's note with no reply) keeps
    nothing and leaves the turn open: Claude Code gives such prompts to the agent in the middle
    of the owner's turn, also while a dialog is open.
    """
    prompt = str(payload.get("prompt") or "")
    path = evidence_path(memory, key)
    old = _read(path)
    transcript, built = transcripts.locate(agent, payload)
    known = _of_session(agent, old, transcript, built)
    if known is None:
        return []  # a prompt from another transcript is no prompt of this session
    moment = time.time()
    source = transcript if transcript in known else known[-1] if known else None
    # A quote of whole items of the agent's closing list points at them. It goes before any
    # other reading, so it is neither the owner's words nor text beside the reply.
    message, pointed, original = None, frozenset(), prompt
    if may_point(prompt):
        message = last_agent_message(agent, source, original, transcripts.project_roots(memory))
        prompt, pointed = pointers(prompt, closing_asks(message or ""))
    parts = owner_parts(prompt)
    own = _typed_words(memory, parts)
    turn = starts_a_turn(original) or starts_a_turn(prompt)
    prompts = _list(old, "prompts")
    if own:
        prompts.append({"at": moment, "text": own})
    prompts += [{"at": moment, "text": row, "kind": "pasted"} for row in _pasted(memory, parts)]
    approval = None
    # Both the owner's own words and the prompt with only its quoted sentences gone must
    # approve: a quoted "> yes" approves nothing, and a paste or a quoted line beside a yes
    # vetoes it. The quoted sentences go from both, so a question about a quote still stands.
    # With no typed words, a paste of the owner's own input answers when it stands alone.
    if parts.typed:
        typed, unquoted = parts.typed, without_quoted_sentences(prompt)
    else:
        typed = unquoted = _input_words(parts)
    said = _kept(memory, typed, PROMPT_CHARS) if typed else ""
    # The vetoes read the owner's words with their quotes kept.
    raw = NOT_TYPED.sub("\n", prompt).strip() if parts.typed else parts.own_input
    recs = bool(said) and approves_recs(typed) and approves_recs(unquoted)
    beside = bool(parts.typed) and bool(NOT_TYPED.search(prompt))  # a paste or a quoted line
    from cairnkit import pending_asks

    answers = recs or bool(said and not beside and _may_select(typed))
    waits = turn and pending_asks.waiting(memory)
    block, reply = Block(), Reply()
    if answers or waits:
        if message is None:
            roots = transcripts.project_roots(memory)
            message = last_agent_message(agent, source, original, roots)
        block = closing_asks(message or "")
        reply = reply_to(block, typed, raw, pointed) if answers and not recs else Reply()
    found = _recs(memory, message or "") if recs else _approved(memory, block, reply.chosen)
    if not found and answers and not recs and _unasked_list(message or "") and _picks(typed):
        found = {"items": [], "open": [], "unasked": True}
    if found:
        approval = {"at": moment, "prompt": said, **found}
    data = {
        "root": str(memory.project.root),
        "agent": agent,
        "ids": _ids(old, key, agent),
        "transcripts": known,
        "prompts": _trimmed(prompts),
        "choices": [] if turn else _list(old, "choices"),
        "approval": approval if turn else old.get("approval"),
    }
    guess = old.get("built") if _transcripts(old) else transcript if built else None
    if guess in known:
        data["built"] = guess
    write_state(memory, path, data)
    if not waits:
        return []
    reader = agent in transcripts.READERS
    return pending_asks.at_prompt(memory, key, message, block, reply, parts.typed, reader)


def _may_select(typed: str) -> bool:
    return is_approval(typed) or any(map(reply_selection, reply_sentences(typed)))


def _picks(typed: str) -> bool:
    """A yes, or numbers that pick items: "1-3 look ok", "2". Not a plain "no"."""
    found = map(reply_selection, reply_sentences(typed))
    return is_approval(typed) or any(pick and pick[0] != "none" for pick in found)


def _recs(memory: Memory, message: str) -> dict | None:
    """What a yes to the recommendations approves: the sentences that recommend."""
    text = _kept(memory, "\n".join(recommended(message)), PROPOSAL_CHARS + 1)
    if len(text) > PROPOSAL_CHARS:
        # A cut sentence can lose its `unless ...`, so only whole sentences are kept.
        text = text[:PROPOSAL_CHARS].rpartition("\n")[0]
    items = [line for line in text.splitlines() if line.strip()]
    return {"items": items, "open": [], "recs": True} if items else None


def _approved(memory: Memory, block: Block, chosen: frozenset[int]) -> dict | None:
    """The ask spans that the owner's reply approves. A selected ask that offers a choice is
    open: the reply approved no single meaning of it."""
    items: list[str] = []
    opened: list[str] = []
    for ask in block.asks:
        if ask.n not in chosen:
            continue
        text = _kept(memory, ask.text, PROPOSAL_CHARS + 1)
        if len(text) > PROPOSAL_CHARS:
            return None  # a cut ask can lose its `unless ...`
        (opened if ask.choice else items).append(text)
    return {"items": items, "open": opened} if items or opened else None


def _typed_words(memory: Memory, parts: OwnerParts) -> str:
    """The prompt as it is kept: only what the owner typed, masked, cut."""
    return _kept(memory, parts.typed, PROMPT_CHARS) if parts.typed else ""


def _input_words(parts: OwnerParts) -> str:
    """The owner's own input in a paste, as an answer: only when nothing stands beside it, and
    with its quoted sentences gone."""
    return without_quoted_sentences(parts.own_input).strip() if parts.input_alone else ""


_STOP = re.compile(r"[.!?](?=\s)|\n")


def _pasted(memory: Memory, parts: OwnerParts) -> list[str]:
    """Each paste body as it is kept: masked, then cut at a whole sentence."""
    rows = []
    for body in parts.pasted:
        text = mask(body, memory.env)
        if len(text) > PROMPT_CHARS:
            stops = [stop.end() for stop in _STOP.finditer(text, 0, PROMPT_CHARS)]
            text = text[: stops[-1]] if stops else ""
        if text.strip():
            rows.append(text.strip())
    return rows


def _trimmed(prompts: list[dict]) -> list[dict]:
    """The newest PROMPTS_KEPT typed prompts and the newest PASTES_KEPT pastes, in order."""
    typed = [row for row in prompts if row.get("kind") != "pasted"][-PROMPTS_KEPT:]
    pasted = [row for row in prompts if row.get("kind") == "pasted"][-PASTES_KEPT:]
    kept = {id(row) for row in typed + pasted}
    return [row for row in prompts if id(row) in kept]


def _holder(value: object, depth: int = 3) -> dict | None:
    """The dict that holds a dict `answers`: the value, or a dict nested in it."""
    if isinstance(value, dict):
        if isinstance(value.get("answers"), dict):
            return value
        value = list(value.values())
    for child in value if depth and isinstance(value, list) else []:
        if (found := _holder(child, depth - 1)) is not None:
            return found
    return None


def _reply(value: object) -> str:
    """One answer. A list of labels is joined as Claude Code joins a multi-select."""
    if isinstance(value, list):
        return join_labels([item for item in value if isinstance(item, str)])
    return value if isinstance(value, str) else ""


def _answers(*sources: object) -> dict[str, str]:
    """{question: answer} from the tool input and the tool result. A later source wins.

    Claude Code (2.1.325) gives the tool's data `{questions, answers, ...}` as the result, and
    the input holds the answers that the dialog collected. A result can also be text, or a list
    of text blocks, with `"question"="answer"` pairs: the text that the model reads.
    """
    found: dict[str, str] = {}
    for source in sources:
        holder = _holder(source)
        if holder is not None:
            found.update({str(q): _reply(a) for q, a in holder["answers"].items()})
        else:
            for text in block_texts(source, ("text",)):
                found.update(ANSWER_PAIR.findall(text))
    return {question: reply for question, reply in found.items() if reply.strip()}


def _response(*sources: object) -> str:
    """The words that the owner typed in the dialog instead of a pick: `response` in the tool
    input or data, or the result text "The user responded: ..." that the model reads. A later
    source wins."""
    found = ""
    for source in sources:
        holder = _holder(source) or source
        if isinstance(holder, dict) and isinstance(holder.get("response"), str):
            found = holder["response"]
        for text in block_texts(source, ("text",)):
            if text.startswith(RESPONDED):
                found = text[len(RESPONDED) :]
    return found.strip()


def _annotations(response: object) -> dict:
    """{question: annotation} from the tool result. The agent writes the tool input, so the
    input gives no annotation."""
    holder = _holder(response) or response
    value = holder.get("annotations") if isinstance(holder, dict) else None
    return value if isinstance(value, dict) else {}


def _note_row(question: str, reply: str, note: dict) -> str:
    """The answer row that the result text must hold for the notes on a pick (NOTE_ROW)."""
    preview = note.get("preview")
    return NOTE_ROW.format(
        question=question,
        pick=f'"{reply}"' if reply and reply != NOTES_ONLY else NO_PICK,
        preview=f" selected preview:\n{preview}" if isinstance(preview, str) and preview else "",
        note=note["notes"],
    )


def note_answer(memory: Memory, key: str, payload: dict) -> None:
    """Keep what the owner chose in an agent question (Claude Code's AskUserQuestion), and the
    notes that the owner typed on a pick (`annotations`), cleaned as a prompt is.

    A dialog that closed while the owner was away (`afkTimeoutMs`, or a result text of AWAY)
    and a question that Claude Code marks as `unanswered` keep nothing: the owner gave no answer,
    and the text in `answers` is then the tool's. A kept answer ends the approval of the turn.
    """
    if payload.get("tool_name") != QUESTION_TOOL:
        return
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    result = _holder(payload.get("tool_response")) or {}
    texts = block_texts(payload.get("tool_response"), ("text",))
    if result.get("afkTimeoutMs") or any(mark in text for text in texts for mark in AWAY):
        return
    notes = _annotations(payload.get("tool_response"))
    answers = _answers(tool_input, payload.get("tool_response"))
    found = []
    for item in questions if isinstance(questions, list) else []:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "")
        note = notes.get(question)
        if isinstance(note, dict) and note.get("unanswered"):
            continue
        options = item.get("options")
        options = (
            [opt for opt in options if isinstance(opt, dict)] if isinstance(options, list) else []
        )
        labels = [str(opt.get("label") or "") for opt in options]
        reply = answers.get(question, "")
        evidence = choice_evidence(labels, reply) if reply != NOTES_ONLY else None
        if evidence and evidence.kind == "prompt":
            evidence = Evidence("prompt", owner_typed(evidence.text, veto=False))
        elif evidence:
            evidence = _picked(evidence.text, question)
        if evidence and evidence.text:
            found.append((evidence, reply))
        typed_note = note.get("notes") if isinstance(note, dict) else None
        if isinstance(typed_note, str) and (typed := owner_typed(typed_note)):
            row = _note_row(question, reply, note)
            # The proof finds the whole row, so a row that the cut would shorten is not kept.
            if len(mask(row, memory.env)) <= CHOICE_CHARS:
                found.append((Evidence("note", typed), row))
    response = _response(tool_input, payload.get("tool_response"))
    if typed := owner_typed(response, veto=False):
        found.append((Evidence("prompt", typed), response))
    if not found:
        return
    path = evidence_path(memory, key)
    data = _read(path)
    data.setdefault("root", str(memory.project.root))
    moment = time.time()
    choices = _list(data, "choices") + [
        {
            "at": moment,
            "kind": item.kind,
            "text": _kept(memory, item.text, CHOICE_CHARS),
            "answer": _kept(memory, reply, CHOICE_CHARS),
            **_question_fields(memory, item.question),
        }
        for item, reply in found
    ]
    data["choices"] = choices[-CHOICES_KEPT:]
    data["approval"] = None  # a yes approves only the proposal just before it
    write_state(memory, path, data)


def _picked(label: str, question: str) -> Evidence:
    """A pick with its question. A "Yes" to a save ask in the question approves that ask, as a
    typed yes to a closing question does, so the claim is the rule and not "Yes"."""
    span = _last_line_ask(question) if label.strip().lower().rstrip(".!") in APPROVALS else None
    if span and save_ask(span) and len(span) <= CHOICE_CHARS:
        return Evidence("choice", span, question)
    return Evidence("choice", label, question)


def _question_fields(memory: Memory, question: str) -> dict:
    if not question:
        return {}
    masked = mask(question, memory.env)
    cut = {"cut": True} if len(masked) > CHOICE_CHARS else {}
    return {"question": masked[:CHOICE_CHARS], **cut}


def _last_reply(turns, prompt: str) -> str | None:
    """The agent's last message before the owner's prompt, from (role, texts) newest first.

    The role is "agent", "owner", "tool" or "mark". The prompt itself may be in the transcript
    already. A tool step after the message gives None, because the message did not end the turn.
    Another owner prompt after it gives None too. A mark (text that no person typed, or a message
    with no text) between the message and the prompt hides nothing, but it ends the message: the
    agent text before a mark is another message.
    """
    found: list[str] = []
    for role, texts in turns:
        if role == "agent":
            found = texts + found
        elif role == "mark" and not found:
            continue
        elif found:
            break
        elif role == "tool" or " ".join(texts).strip() != prompt.strip():
            return None
    return "\n".join(found).strip() or None


def _turns(events: Iterable[Event]) -> list[tuple[str, list[str]]]:
    """(role, texts) for each source record, newest first. The role is "owner", "agent", "tool"
    or "mark". A tool step gives the text of a result only for an agent question
    (QUESTION_TOOL), matched by the id of its call. A record that the read left out (Unread) is a
    tool step too: its text is not known, so no message before it ends the turn. Injected text,
    and an agent message with no text, is a mark."""
    events = list(events)
    asked = {e.call_id for e in events if isinstance(e, ToolCall) and e.name == QUESTION_TOOL}
    turns: list[tuple[str, list[str]]] = []
    for _, group in groupby(events, key=lambda event: event.seq):
        record = list(group)
        kinds = {type(event) for event in record}
        if kinds & {ToolCall, HelperStart, Unread}:
            turns.append(("tool", []))
        elif ToolResult in kinds:
            texts = [e.text for e in record if isinstance(e, ToolResult) and e.call_id in asked]
            turns.append(("tool", texts))
        elif OwnerPrompt in kinds:
            texts = [e.text for e in record if isinstance(e, OwnerPrompt) and e.text]
            turns.append(("owner", texts))
        else:
            texts = [e.text for e in record if isinstance(e, AgentText) and e.text]
            turns.append(("agent" if texts else "mark", texts))
    return turns[::-1]


def _read_turns(
    agent: str, path: object, width: int, roots: list[str]
) -> list[tuple[str, list[str]]] | None:
    """The turns of the last `width` bytes of a transcript, or None when it cannot be read. A
    session in no checkout of this project (`roots`) cannot be read."""
    if agent not in transcripts.READERS or not isinstance(path, str) or not path:
        return None
    found = transcripts.read(agent, path, width, roots)
    return None if found.session.unreadable else _turns(found.events)


def last_agent_message(agent: str, path: object, prompt: str, roots: list[str]) -> str | None:
    """The agent's message just before this prompt, from the end of the transcript, or None."""
    turns = _read_turns(agent, path, TAIL_BYTES, roots)
    return None if turns is None else _last_reply(turns, prompt)


def _last_prompt(data: dict) -> float:
    times = [row.get("at") for row in _list(data, "prompts")]
    return max((at for at in times if isinstance(at, (int, float))), default=0.0)


def session_file(memory: Memory) -> Path | None:
    """The evidence file of the session that runs this command. See the module text."""
    ids = {os.environ[name] for name in SESSION_ENV if os.environ.get(name)}
    named = {evidence_path(memory, item) for item in ids}
    root, since = str(memory.project.root), time.time() - OPEN_SECONDS
    own, own_open, here_open = [], [], []
    for path in plainfile.files_in(memory.dir, memory.dir / ".sessions", "*.owner.json"):
        with contextlib.suppress(OSError):
            data = _read(path)
            fresh = _last_prompt(data) >= since
            if path in named or ids & set(_strings(data, "ids")):
                own.append(path)
                own_open += [path] if fresh else []
            if fresh and data.get("root") == root:
                here_open.append(path)
    # Another open session of the checkout counts only when this session kept no evidence at
    # all: a quiet own session must not borrow another session's words.
    found = own_open or own or here_open
    return found[0] if len(found) == 1 else None


@dataclass(frozen=True)
class Seen:
    """What the transcript holds, masked and cut as the evidence is."""

    owner: frozenset[str]  # owner prompts
    agent: tuple[str, ...]  # agent messages
    tool: tuple[str, ...]  # the results of agent questions
    pasted: frozenset[str] = frozenset()  # the paste bodies of owner prompts
    own_input: frozenset[str] = frozenset()  # the owner's own input in a paste, as an answer


def _pointing_prompts(turns) -> list[OwnerParts]:
    """The owner prompts of one transcript, newest first, with the quotes that point at items of
    the agent's message before them gone, as the prompt hook read them (`note_prompt`)."""
    found = []
    for at, (role, texts) in enumerate(turns):
        if role == "owner" and len(texts) == 1 and may_point(texts[0]):
            block = closing_asks(_last_reply(turns[at:], texts[0]) or "")
            text, items = pointers(texts[0], block)
            found += [owner_parts(text)] if items else []
    return found


def transcript_seen(memory: Memory, data: dict) -> Seen | None:
    """What the session's transcripts hold, newest first, or None when none can be read."""
    turns, read, pointing = [], False, []
    roots = transcripts.project_roots(memory)
    for path in reversed(_transcripts(data)):
        found = _read_turns(str(data.get("agent")), path, PROOF_BYTES, roots)
        if found is not None:
            turns += found
            read = True
            pointing += _pointing_prompts(found)
    if not read:
        return None
    texts = {role: [text for r, texts in turns if r == role for text in texts] for role in
             ("owner", "agent", "tool")}  # fmt: skip
    parts = [owner_parts(text) for text in texts["owner"]]
    return Seen(
        frozenset(_typed_words(memory, part) for part in parts + pointing),
        tuple(
            mask(text, memory.env) for text in texts["agent"][:PROOF_AGENT_TEXTS]
        ),  # newest first
        tuple(
            mask(text, memory.env)
            for text in texts["tool"]
            if any(mark in text for mark in ANSWER_MARKS)
        ),
        frozenset(row for part in parts for row in _pasted(memory, part)),
        frozenset(
            _kept(memory, words, PROMPT_CHARS) for part in parts if (words := _input_words(part))
        ),
    )


def evidence(data: dict, seen: Seen | None = None) -> list[Evidence]:
    """The evidence of the session, oldest first by the time that the owner gave it. With
    `seen`, only what the transcript holds."""

    def held(row: dict) -> bool:
        if seen is None:
            return True
        answer = str(row.get("answer") or "")
        if row.get("kind") == "note":
            whole = re.compile(re.escape(answer) + NOTE_ROW_END)
            return bool(answer) and any(whole.search(text) for text in seen.tool)
        forms = [form.format(answer) for form in ANSWER_FORMS]
        question = str(row.get("question") or "")
        # The pair binds the pick to its question. A question with a quote, or a cut one, cannot
        # be found as a pair, so it keeps the proof of the label alone.
        if row.get("kind") == "choice" and question and '"' not in question and not row.get("cut"):
            forms[0] = f'"{question}"{forms[0]}'
        return bool(answer) and any(form in text for text in seen.tool for form in forms)

    def said(row: dict) -> Evidence | None:
        text = str(row.get("text", ""))
        pasted = row.get("kind") == "pasted"
        proven = seen is None or text in (seen.pasted if pasted else seen.owner)
        return Evidence("pasted" if pasted else "prompt", text) if proven else None

    rows = [(row, item) for row in _list(data, "prompts") if (item := said(row))]
    rows += [(row, _choice(row)) for row in _list(data, "choices") if held(row)]
    approval = data.get("approval")
    if isinstance(approval, dict):
        items, opened = _strings(approval, "items"), _strings(approval, "open")
        # The whole approval must be in one agent message: each ask that the reply answered.
        shown = [_spaced(text) for text in items + opened]
        proven = seen is None or (
            approval.get("prompt") in seen.owner | seen.own_input
            and any(all(item in _spaced(text) for item in shown) for text in seen.agent)
        )
        if shown and proven:
            kind = "recs" if approval.get("recs") else "approval"
            rows += [(approval, Evidence(kind, item)) for item in items]
            rows += [(approval, Evidence("open", item)) for item in opened]
        elif approval.get("unasked") and proven:
            rows.append((approval, Evidence("unasked", str(approval.get("prompt")))))
    rows.sort(key=lambda pair: at if isinstance(at := pair[0].get("at"), (int, float)) else 0.0)
    return [item for _, item in rows]


def _spaced(text: str) -> str:
    return " ".join(text.split())


def _choice(row: dict) -> Evidence:
    if row.get("kind") != "choice":
        return Evidence("prompt", str(row.get("text", "")))
    return Evidence("choice", str(row.get("text", "")), str(row.get("question") or ""))


def _session_evidence(memory: Memory) -> list[Evidence] | Verdict:
    """The proven evidence of the session that runs this command, or a Verdict that says why
    there is none."""
    path = session_file(memory)
    data = _read(path) if path else {}
    if not data or not data.get("agent"):
        return Verdict(False, "no owner prompt of this session was found")
    seen = None
    if data["agent"] in transcripts.READERS:
        seen = transcript_seen(memory, data)
        if seen is None:
            return Verdict(False, "the transcript of this session could not be read")
    return evidence(data, seen)


def check_claim(memory: Memory, text: str, kind: str = "fact") -> Verdict:
    """Does a `told` claim of an agent match the owner's evidence of its session?

    A pasted text confirms a fact, never a rule: a page, an email or another agent's output can
    hold a planted rule, so a rule that only a paste holds needs one yes of the owner."""
    if bare_answer(text):
        return Verdict(False, APPROVAL_ONLY, refusal=_reply_only(memory, text))
    found_items = _session_evidence(memory)
    if isinstance(found_items, Verdict):
        return found_items
    items = [item for item in found_items if item.kind not in ("pasted", "open", "unasked")]
    found = best_match(text, items)
    if found is not None and _short_pick(found):
        typed = best_match(text, [item for item in items if item.kind != "choice"])
        if typed is None:
            return Verdict(False, SHORT_PICK, found, refusal=_short_pick_refusal(found))
        found = typed
    if found is None and (span := _open_choice(text, found_items)):
        refusal = (
            f'the owner\'s reply approved "{clean(span)}", but it offers a choice and the reply '
            "picks none. Nothing was written. Save your reading with --basis guess, and tell the "
            "owner which option you took."
        )
        return Verdict(False, OPEN_CHOICE, refusal=refusal)
    if found is None:
        found = best_match(text, [item for item in found_items if item.kind == "pasted"])
        if found is not None and kind == "rule":
            return Verdict(False, PASTED_RULE, askable=True)
    if found is None:
        unasked = any(item.kind == "unasked" for item in found_items)
        return Verdict(False, NO_COPY, askable=True, unasked=unasked)
    return Verdict(True, VIA[found.kind], found)


def _options(span: str) -> list[str]:
    either = re.search(r"(?i)\beither\b(.*)\bor\b(.*)", span)
    return [either[1], either[2]] if either else re.split(r",\s+or\s+", span)


def _open_choice(text: str, items: list[Evidence]) -> str | None:
    """The open ask that the claim copies, whole or one of its options, or None."""
    for item in items:
        options = [item.text, *_options(item.text)] if item.kind == "open" else []
        if any(best_match(text, [Evidence("approval", option)]) for option in options):
            return item.text
    return None


def _reply_only(memory: Memory, claim: str) -> str:
    """The refusal of a claim that is only the owner's reply, with the adds of what it approved.
    Only a save ask is offered as a fact; an act and a gate ask are never facts."""
    found = _session_evidence(memory)
    asks = [] if isinstance(found, Verdict) else [
        item.text for item in found if item.kind == "approval" and save_ask(item.text)
    ]  # fmt: skip
    head = (
        f'the told claim "{clean(claim)}" is only the owner\'s reply, so it says nothing to a '
        "later reader. Nothing was written."
    )
    if not asks:
        return (
            f"{head} Save the words that the reply answers: the proposal the owner approved, or "
            "the question with the option the owner picked. With neither in this session, save "
            "your reading with --basis seen, and quote the owner's reply in it."
        )
    adds = [
        f"  memory add {shell_word(asked_text(span).rstrip(' .!?') + '.')}"
        f"{' --kind rule' if saves_a_rule(span) else ''} --basis told"
        for span in asks
    ]
    return "\n".join([f"{head} Save what the reply approved, one add for each:", *adds])


def _short_pick(found: Match) -> bool:
    """The claim is only a short label of a pick, with no question: it says nothing alone."""
    source = found.source
    return (
        source is not None
        and source.kind == "choice"
        and bool(source.question)
        and not found.asked
        and _last_line_ask(source.text) is None  # a "Yes" to a save ask is the ask, no label
        and len(found.words.split()) < SHORT_LABEL_WORDS
    )


def _short_pick_refusal(found: Match) -> str:
    label = clean(found.words).rstrip(" .!?")
    head = (
        f'the told claim "{label}" is only a label that the owner picked, so it says nothing to a '
        "later reader. Nothing was written."
    )
    question = asked_sentence(found.source.question if found.source else "")
    if question is None:
        return f"{head} Save your own context of the pick as a fact with --basis seen."
    return (
        f"{head} Save the question with the pick: memory add "
        f"{shell_word(f'{clean(question)} {label}.')} --basis told"
    )


# A sentence with one of these words keeps the fact, or makes its end wait for something.
_KEEP_TEXT = "keep stay retain stop skip avoid refuse except unless until without if"
_KEEPS = frozenset([NOT, *map(stem, _KEEP_TEXT.split())])
# A later sentence with one of these words takes an end back: "Wait, don't."
_TAKES_BACK = _KEEPS | {*map(stem, ["wait", "cancel", "hold", "scratch"])}
# Unless its only take-back word is one of _KEEP_ONLY and it points that at the other facts, by
# another id or a word of _ELSEWHERE: "End ID. Keep the rest." "End ID. Wait, I meant ID2." still
# takes the end back: the owner may have named the wrong fact.
_KEEP_ONLY = frozenset(map(stem, ["keep", "stay", "retain"]))
# For these actions a keep word agrees with the action: "Restore ID. Keep it."
_KEEP_AGREES = ("active", "lasting")
_ELSEWHERE = frozenset(map(stem, ["rest", "other", "others", "else", "remaining"]))
_IDS = rf"(?P<ids>{ID}(?:(?:,? and|,) {ID})*)"
_SLOTS = {"{ids}": _IDS, "{path}": r"(?P<path>\S+?)", "{new}": rf"(?P<new>{ID})"}
_END = "end|expire|forget|drop|remove|retire|delete"


@dataclass(frozen=True)
class Action:
    """How the owner approves one way to change whether, or how long, a fact that a person
    stated is active."""

    ask: str  # the exact question that the agent asks as the last sentence of its message
    typed: tuple[str, ...]  # the forms of a sentence that the owner types, as patterns
    verb: str  # what the agent may do, for the refusal
    also: str | None = None  # a status whose ask and forms approve this one too


# The one table of approvals. A yes approves only a message whose last sentence is `ask`, and
# a typed sentence counts only in one of the `typed` forms: "f-X is correct, thanks." and a yes
# to "Did you drop the tests in f-X?" end nothing.
ACTIONS = {
    "expired": Action(
        "End {ids}?",
        (
            rf"(?:{_END}) {{ids}}(?: from (?:the )?memory)?",
            r"{ids} (?:is|are) (?:now )?(?:stale|outdated|obsolete)(?: now)?",
        ),
        "end it",
    ),
    "wrong": Action(
        "Mark {ids} wrong?",
        (r"mark {ids} (?:as )?(?:wrong|incorrect)", r"{ids} (?:is|are) (?:wrong|incorrect)"),
        "mark it wrong",
        also="expired",
    ),
    "promoted": Action(
        "Promote {ids} to {path}?", (r"(?:promote|move) {ids} to {path}",), "promote it"
    ),
    "superseded": Action(
        "Replace {ids} with {new}?", (r"replace {ids}(?: with {new})?",), "replace it"
    ),
    "purged": Action("Purge {ids}?", (r"purge {ids}",), "purge it"),
    "active": Action(
        "Bring back {ids}?",
        (r"(?:bring back|restore|revive|reactivate) {ids}", r"{ids} (?:still )?(?:applies|holds)"),
        "bring it back",
    ),
    # Not "keep ID": keep is a word of _KEEPS.
    "lasting": Action(
        "Make {ids} lasting?", (r"make {ids} (?:lasting|long-term)",), "make it lasting"
    ),
    # The check picks the heading and the place in the word budget. `{path}` is the REF.
    "enforced": Action(
        "Mark {ids} enforced by {path}?",
        (r"mark {ids} (?:as )?enforced by {path}",),
        "mark it enforced",
    ),
    "advisory": Action("Make {ids} advisory?", (r"make {ids} advisory",), "make it advisory"),
}
# A typed form may open with a yes or as a request, and may end in a short reason that names no
# fact. The keep words count only before the reason ("End ID, it no longer applies." ends ID);
# in the reason only a condition or a take-back keeps the fact ("End ID, unless CI is red.").
# The yes may be loose: the owner typed the action itself.
_YES_WORDS = "|".join(sorted(map(re.escape, APPROVALS), key=len, reverse=True))
_YES = rf"(?:(?:{_YES_WORDS})(?:,| and)? )?"
_REQUEST = r"(?:please |(?:can|could) you(?: please)? )"
_TAIL = r"(?P<tail>(?:,|:|;| because| since| as) [^?]*?)?(?:,? please)?"
TAIL_WORDS = 12
_TAIL_TEXT = "keep stay retain unless until if except without wait cancel kidding joke"
# A reason or a next sentence with one of these words doubts the action or takes it back.
_DEFERS = frozenset(map(stem, ["maybe", "perhaps", "mind"]))
_TAIL_KEEPS = frozenset(map(stem, _TAIL_TEXT.split())) | _DEFERS
# These words also tell of the past ("we moved to pip before the release"), so they defer only
# as the first word: "End ID, after the release." "End ID, later." "End ID, or is it still
# needed?" In a next sentence with a comma, the connectors start a new instruction: "End ID.
# When you are done, run the tests."
_CONNECTORS = frozenset(map(stem, ["after", "before", "once", "when", "or"]))
_TAIL_OPENS = _CONNECTORS | frozenset(
    map(stem, ["hold", "scratch", "undo", "revert", "yet", "later", "tomorrow"])
)
# A time word defers anywhere when it follows a negation ("not just yet"), ends a clause ("I
# will do it later", "but only later"), or names a time to come ("next week"). A time word with
# more words after it can tell of the past: "we moved to pnpm later that week" ends the fact.
_LATER = re.compile(
    r"(?:\bnot|\bnever|n't)\b.*\byet\b"
    r"|\bnot (?:right )?now\b"
    r"|\b(?:yet|later|tomorrow|soon|tonight)\s*(?:[,;:.!]|$)"
    r"|\bnext (?:day|week|month|year|sprint|release|time)\b"
)
# A reason that tells of the future or a maybe defers: "End ID, I will do it." "End ID, we may."
_FUTURE = re.compile(r"\b(?:will|shall|gonna|going to|may|might)\b|'ll\b")
# A reason of only these words and a negation is a bare no: "End ID, but not yet." "End ID, no."
_BARE_NO = frozenset([NOT, *map(stem, ["but", "actually", "do", "it", "now", "yet", "today"])])
_QUOTES = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")
SHOWN_CHARS = 120
NEW_SHOWN_CHARS = MAX_TEXT  # the new fact of a Replace ask shows in full, also a long fact


def _keys(text: str) -> set[str]:
    return {key for key, _ in tokens(text)}


def _defers(text: str, next_sentence: bool = False) -> bool:
    """Does a reason, or the next sentence, defer the action or take it back? When unsure, it
    does: a kept fact costs the owner one more answer, an ended fact costs the owner's rule."""
    lower = text.translate(_QUOTES).lower()
    words = re.findall(r"[a-z']+", lower)
    if words[:1] in (["because"], ["since"], ["as"]):
        words = words[1:]
    while words[:1] in (["but"], ["actually"]):
        words = words[1:]
    opens = _TAIL_OPENS - _CONNECTORS if next_sentence and "," in text else _TAIL_OPENS
    return (
        bool(_keys(text) & _DEFERS)
        or (bool(words) and stem(words[0]) in opens)
        or bool(_LATER.search(lower))
        or (not next_sentence and bool(_FUTURE.search(lower)))
    )


def _bare_no(tail: str) -> bool:
    keys = _keys(tail)
    return NOT in keys and keys <= _BARE_NO


def _slots(form: str, literal: bool) -> str:
    parts = re.split(r"(\{ids\}|\{path\}|\{new\})", form)
    return "".join(_SLOTS.get(part) or (re.escape(part) if literal else part) for part in parts)


def asks(status: str, sentence: str, fact_id: str, kind: str, path=None, new=None) -> bool:
    """Does one sentence of the owner's evidence approve `status` for fact_id?

    An approval (the agent's closing question that the owner said yes to) must be the exact
    `ask`, with "Shall I" in front or not. A typed sentence must be one of the `typed` forms. The
    path of a promotion and the new fact of a replacement must be the ones of the command."""
    action = ACTIONS[status]
    actions = [action, *([ACTIONS[action.also]] if action.also else [])]
    text = _flat(sentence)
    if kind == "approval":
        forms = [rf"(?:shall i )?{_slots(a.ask, True)}" for a in actions]
    else:
        forms = [
            pattern
            for a in actions
            for form in a.typed
            for pattern in (rf"{_YES}{_REQUEST}{_slots(form, False)}{_TAIL}\?*",
                            rf"{_YES}{_REQUEST}?{_slots(form, False)}{_TAIL}[.!]*")
        ]  # fmt: skip
    for form in forms:
        found = re.fullmatch(form, text, re.IGNORECASE)
        if not found or fact_id not in re.findall(ID, found["ids"].lower()):
            continue
        slots = found.groupdict()
        tail = slots.get("tail") or ""
        head = text[: found.start("tail")] if tail else text
        # "Restore ID, we still need it, keep it." brings it back.
        keeps = _TAIL_KEEPS - _KEEP_ONLY if status in _KEEP_AGREES else _TAIL_KEEPS
        if _keys(head) & _KEEPS or len(tail.split()) > TAIL_WORDS or _keys(tail) & keeps:
            continue
        if tail and (_defers(tail) or _bare_no(tail)):
            continue
        typed_path = slots.get("path")
        # The REF of a check is no path: `manual:https://example.com/x` keeps its `//`.
        same_path = path is None or (
            typed_path and path in (typed_path, posixpath.normpath(typed_path))
        )
        if same_path and slots.get("new") == new:
            return True
    return False


def _flat(text: str) -> str:
    return " ".join(text.translate(_QUOTES).strip(" *_`").split())


def _is_action_ask(sentence: str) -> bool:
    text = _flat(sentence)
    return any(
        re.fullmatch(rf"(?:shall i )?{_slots(action.ask, True)}", text, re.IGNORECASE)
        for action in ACTIONS.values()
    )


def _tail(line: str, parts: list[str], first: int) -> str:
    """The line from the sentence `parts[first]` to its end."""
    at = len(line)
    for part in reversed(parts[first:]):
        at = line.rindex(part, 0, at)
    return line[at:].strip()


def ask_span(line: str) -> str | None:
    """The ask in one line of agent text: the only text that a yes approves.

    The last sentence must end in `?`. When it opens with an ask form (`Shall I`, `OK to`, ...)
    or is an ask of ACTIONS (`End ID?`), it is the span. Else the span runs from an earlier save
    ask (`Shall I save the rule: X. Y?`) to the end, when no sentence between them asks. The
    sentences before the span are context, never approved. A note in brackets after the ask,
    such as "(recommended)", is no part of it."""
    parts = sentences(line)
    if len(parts) > 1 and re.fullmatch(r"\([^()]*\)[*_]*", parts[-1]):
        line = line[: line.rindex(parts.pop())]
    if not parts or not ends_in_question(parts[-1]):
        return None
    if opens_an_ask(parts[-1]) or _is_action_ask(parts[-1]):
        return parts[-1]
    for at in range(len(parts) - 2, -1, -1):
        if ends_in_question(parts[at]):
            return None
        if save_ask(parts[at]):
            return _tail(line, parts, at)
    return None


def confirming_question(claim: str, rule: bool) -> str | None:
    """The closing question whose yes confirms the claim, or None when no one question can: the
    claim is too long, or the question does not read back as one ask of the claim."""
    lead = "Shall I save the rule:" if rule else "Shall I save this:"
    question = f"{lead} {claim.rstrip(' .!?')}?"
    if len(question) > PROPOSAL_CHARS or ask_span(question) != question:
        return None
    return question if best_match(claim, [Evidence("approval", question)]) else None


def _last_line_ask(text: str) -> str | None:
    lines = [line for line in text.splitlines() if line.strip()]
    return ask_span(lines[-1]) if lines else None


@dataclass(frozen=True)
class Ask:
    """One ask of the agent that a reply can approve."""

    n: int  # its number in the block, from 1
    text: str  # the ask span (`ask_span`): the only text that a yes approves
    choice: bool  # it offers options, so a yes picks none of them
    # It has an ask span. A bare closing question has none, so only a strict yes approves it.
    real: bool = True
    line: str = ""  # the item as the message shows it, without its number


@dataclass(frozen=True)
class Block:
    """The asks that end an agent message."""

    asks: tuple[Ask, ...] = ()
    numbered: bool = False  # a numbered list of asks: numbers in the reply select items
    lead_in: bool = False  # the line before the list asks a question: it lists options


MAX_ASKS = 9
BLOCK_CLOSERS = frozenset({"which do you approve", "which of these do you approve", "which ones"})
_ITEM = re.compile(r"(?:\*\*)?(\d+)[.)](?:\*\*)?\s+(\S.*)")
_SUB_ITEM = re.compile(r"\s+(?:[-*+\u2022]|\d+[.)])\s")
_CHOICE = re.compile(r"(?i),\s+or\s|\beither\b.*\bor\b")
# A number in a sentence: `5`, `5.`, `#5`, `item 5`, `(5)`. `247` and `1.5` are no item 2 or 1.
_ITEM_NUMBER = re.compile(r"(?<![\w.])#?(\d+)(?!\w)(?!\.\d)")


def offers_choice(span: str) -> bool:
    return bool(_CHOICE.search(span))


def _block_lines(message: str) -> tuple[list[tuple[int, str]], str] | None:
    """The numbered items that end the message, as (number, text), and the line before them. A
    continuation line joins its item; a sub-item makes it no block."""
    lines = message.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and " ".join(lines[-1].lower().split()).strip(" *_").rstrip("?:") in BLOCK_CLOSERS:
        lines.pop()
    run: list[str] = []
    while lines:
        line = lines[-1]
        if line.strip() and not line[0].isspace() and not _ITEM.fullmatch(line.rstrip()):
            break
        if line.strip() and line[0].isspace() and _SUB_ITEM.match(line):
            return None
        run.insert(0, lines.pop())
    items: list[tuple[int, str]] = []
    head = list(lines)  # the lines before the first item
    for line in run:
        if (item := _ITEM.fullmatch(line.rstrip())) and not line[0].isspace():
            items.append((int(item[1]), item[2]))
        elif line.strip() and items:
            items[-1] = (items[-1][0], f"{items[-1][1]} {line.strip()}")
        elif not items:
            head.append(line)
    before = next((line for line in reversed(head) if line.strip()), "")
    return (items, before) if items else None


def closing_asks(message: str) -> Block:
    """The asks that a reply to the message can approve.

    A numbered list at the end of the message, numbered from 1, where each item has an ask span
    (`ask_span`), is a block: a reply can approve each item. One closing line of BLOCK_CLOSERS may
    follow it. A list with an item that asks nothing (a report line, an option) is no block, and
    approves nothing: a yes to it could mean any of its items. With no numbered list at the end,
    only the closing ask counts, as one item: the ask span of the last line, or else the bare
    question that ends the message, which is no real ask."""
    found = _block_lines(message)
    if found:
        items, before = found
        spans = [ask_span(text) for _, text in items]
        numbers = [n for n, _ in items]
        if numbers != list(range(1, len(items) + 1)) or len(items) > MAX_ASKS or not all(spans):
            return Block()
        asks = tuple(
            Ask(n, span, offers_choice(span), line=text)
            for n, (span, (_, text)) in enumerate(zip(spans, items, strict=True), 1)
        )
        lead_in = before.rstrip(" *_").endswith("?")
        return Block(asks, numbered=True, lead_in=lead_in)
    span = _last_line_ask(message)
    single = span or final_question(message)
    if not single:
        return Block()
    last = next((line for line in reversed(message.splitlines()) if line.strip()), "")
    return Block((Ask(1, single, offers_choice(single), bool(span), last),))


# The parts of a prompt that can point at items: a run of `>` lines, a closed paste, and a run of
# straight or curly double quotes (the first two forms of QUOTE_PAIR).
_QUOTE_RUN = re.compile(r"(?:^[ \t]*>(?:[ \t][^\n]*)?(?:\n|\Z))+", re.MULTILINE)
_POINTER_QUOTE = re.compile('(?:(?<!\\d)|(?=.\\w))"[^"]*"|“[^“”]*”')
_BETWEEN_QUOTES = re.compile(r"[\s,;]*")
_AFTER_QUOTE = re.compile(r"[ \t.!,;]*(?:\n|\Z)")
# The reply before a quote run on its line ("sure, both:"). A longer lead is a sentence of other
# words, so its quote points at nothing.
LEAD_CHARS = 40
# A prompt that points copies at most every item of a block, each a fact of the longest kind with
# its ask around it. A longer prompt points at nothing, so its scan stays cheap.
POINTER_CHARS = MAX_ASKS * (MAX_TEXT + 200)
# A part with a fence mark or a paste tag in it would change, when cut, which text is fenced.
_MARKS = ("```", "pasted_content")


def _plain(text: str) -> str:
    """Text as a terminal copy keeps it: straight quotes, no `**`, backtick or glyph, one space
    for each run of whitespace, case folded."""
    text = text.translate(_QUOTES).replace("**", "").replace("`", "")
    for glyph in TUI_GLYPHS:
        text = text.replace(glyph, " ")
    return " ".join(text.split()).casefold()


def covers(text: str, block: Block) -> frozenset[int]:
    """The items whose whole lines, each with its own number or none, make up the text exactly,
    in any order and each once. Empty when any character is left over."""
    rest, found = _plain(text), set()
    lines = sorted(((a.n, _plain(a.line)) for a in block.asks if a.line), key=lambda p: -len(p[1]))
    while rest:
        for n, line in lines:
            heads = (f"{n}. {line}", f"{n}) {line}", line)
            hit = next(
                (h for h in heads if rest.startswith(h) and rest[len(h) :][:1] in ("", " ")), ""
            )
            if hit and n not in found:
                found.add(n)
                rest = rest[len(hit) :].lstrip()
                break
        else:
            return frozenset()
    return frozenset(found)


def _quote_runs(prompt: str) -> list[tuple[int, int, str]]:
    """Runs of quotes with only spaces, line breaks, `,` or `;` between them. A run counts only
    alone on its line or after a short reply ("sure:"), with only `.!,;` after it on its line: a
    quote in a sentence of other words ("what does "..." mean?") points at nothing."""
    quotes, found, at = list(_POINTER_QUOTE.finditer(prompt)), [], 0
    while at < len(quotes):
        end = at
        while end + 1 < len(quotes) and _BETWEEN_QUOTES.fullmatch(
            prompt, quotes[end].end(), quotes[end + 1].start()
        ):
            end += 1
        run, at = quotes[at : end + 1], end + 1
        start, stop = run[0].start(), run[-1].end()
        line = prompt.rfind("\n", max(start - LEAD_CHARS - 1, 0), start)
        if not _AFTER_QUOTE.match(prompt, stop) or (line < 0 and start > LEAD_CHARS):
            continue
        before = prompt[line + 1 : start].rstrip(" \t:,-")
        if not before.strip() or _may_select(before):
            found.append((start, stop, " ".join(q[0][1:-1] for q in run)))
    return found


def _parts(prompt: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of each part of the prompt that may point at items, in order. A part
    inside another belongs to it.

    What the owner did not type is read on the prompt as given (NOT_TYPED), so a cut never
    changes it: a quote run counts only outside that text, and a run of `>` lines or a paste
    only when it holds whole spans of it, never a part of a fence or of another paste."""
    hidden = [(m.start(), m.end()) for m in NOT_TYPED.finditer(prompt)]
    ends = [end for _, end in hidden]

    def overlapping(start: int, end: int) -> list[tuple[int, int]]:
        at = bisect_right(ends, start)
        found = []
        while at < len(hidden) and hidden[at][0] < end:
            found.append(hidden[at])
            at += 1
        return found

    marked = [
        (m.start(), m.end(), "\n".join(line.strip()[1:] for line in m[0].splitlines()))
        for m in _QUOTE_RUN.finditer(prompt)
    ]
    marked += [(m.start(), m.end(), m[2]) for m in PASTE.finditer(prompt)]
    found = [
        part
        for part in marked
        if all(part[0] <= start and end <= part[1] for start, end in overlapping(*part[:2]))
    ]
    found += [part for part in _quote_runs(prompt) if not overlapping(*part[:2])]
    kept: list[tuple[int, int, str]] = []
    for part in sorted(found):
        if any(mark in part[2] for mark in _MARKS):
            continue
        if not kept or part[0] >= kept[-1][1]:
            kept.append(part)
    return kept


def _without(prompt: str, parts: list[tuple[int, int, str]]) -> str:
    for start, end, _ in reversed(parts):
        prompt = f"{prompt[:start]}\n{prompt[end:]}"
    return prompt


def may_point(prompt: str) -> bool:
    """The prompt has a part that may point at items, and with each such part gone the owner's
    words are a yes, a selection or a no: the cheap test before the transcript read. A prompt
    longer than POINTER_CHARS points at nothing."""
    found = _parts(prompt) if len(prompt) <= POINTER_CHARS else []
    typed = owner_typed(_without(prompt, found)) if found else ""
    return bool(typed) and _may_select(typed)


def pointers(prompt: str, block: Block) -> tuple[str, frozenset[int]]:
    """The prompt with each part that copies whole items of the block gone, and the numbers of
    those items. A part that copies anything else stays, and its vetoes apply.

    A cut that would make a word count as typed that the prompt as given shows as not typed
    points at nothing: the cut only takes text away from the owner's words."""
    found = [(part, covers(part[2], block)) for part in _parts(prompt)] if block.asks else []
    pointing = [part for part, items in found if items]
    stripped = _without(prompt, pointing)
    shown = Counter(re.findall(r"\w+", NOT_TYPED.sub("\n", prompt)))
    if Counter(re.findall(r"\w+", owner_typed(stripped))) - shown:
        return prompt, frozenset()
    return stripped, frozenset(n for _, items in found for n in items)


def _unasked_list(message: str) -> bool:
    """The message ends in a numbered list with an item that asks nothing: a statement, a to-do
    or an either/or choice. A yes or a pick of numbers to it approves nothing."""
    found = _block_lines(message)
    return bool(found) and not all(ask_span(text) for _, text in found[0])


def _numbers_in(sentence: str, count: int) -> set[int]:
    return {n for n in map(int, _ITEM_NUMBER.findall(sentence)) if 1 <= n <= count}


@dataclass(frozen=True)
class Reply:
    """What the owner's reply answers of a block of asks."""

    kind: str | None = None  # "all", "some", "all_but" or "none"; None when it answers nothing
    chosen: frozenset[int] = frozenset()  # the asks that it approves
    named: frozenset[int] = frozenset()  # the asks that another sentence names or quotes


def reply_to(block: Block, typed: str, raw: str, pointed: frozenset[int] = frozenset()) -> Reply:
    """What the owner's reply answers of the asks.

    `typed` is the owner's words with quoted sentences gone, `raw` the same words with them
    kept. `pointed` holds the items that a quote beside the reply copies whole (`pointers`): a
    yes approves only them, a no declines only them, and a pointed item that a selection leaves
    out stays open. An all-word reply ("yes", "yes to all") approves every ask, unless the line
    before the block asks a question (a list of options); a loose one ("ok", "sure") approves
    only a real ask, never a bare closing question (`Ask.real`). A selection ("2", "1-3 look ok",
    "all but 2") approves its asks; its numbers must all be in the block. A reply of only "no"
    answers each ask with no. Then the vetoes: an item number in another sentence or a quote of
    an ask's words (or of its whole line) leaves that ask out, and a take-back word in another
    sentence cancels the reply, or only the asks that it names."""
    count = len(block.asks)
    plain = reply_sentences(typed)
    picks = [(sentence, reply_selection(sentence)) for sentence in plain]
    numbered = [pick for _, pick in picks if pick and pick[0] in ("some", "all_but")]
    statements = [pick for sentence, pick in picks if not ends_in_question(sentence)]
    if not count:
        return Reply()
    if numbered:
        if not block.numbered:
            return Reply()  # numbers need a block
        chosen: set[int] = set()
        for kind, nums in numbered:
            if any(n < 1 or n > count for n in nums):
                return Reply()
            chosen |= set(nums) if kind == "some" else set(range(1, count + 1)) - set(nums)
        kind = numbered[0][0]
        others = [sentence for sentence, pick in picks if not pick or pick[0] in ("all", "none")]
    elif is_approval(typed) and not block.lead_in:
        strict = is_approval(typed, strict=True)
        kind, chosen = "all", {ask.n for ask in block.asks if ask.real or strict}
        if not chosen:
            return Reply()
        others = [sentence for sentence in plain if ends_in_question(sentence)]
    elif statements and all(pick == ("none", ()) for pick in statements):
        return Reply("none", named=pointed)
    else:
        return Reply()
    if pointed and kind == "all":
        chosen &= pointed
        if not chosen:
            return Reply()
    named = set(pointed - chosen)
    for sentence in reply_sentences(raw) if block.numbered else []:
        pick = reply_selection(sentence)
        if not pick or pick[0] in ("all", "none"):
            named |= _numbers_in(sentence, count)
    for quote in QUOTE_PAIR.finditer(raw):
        words = _keys(quote[0][1:-1])
        named |= {
            ask.n
            for ask in block.asks
            if len(words) >= 2 and (words <= _keys(ask.text) or words <= _keys(ask.line))
        }
    for sentence in others:
        # A take-back that names items leaves only them out: they are in `named` already.
        named_here = _numbers_in(sentence, count) if block.numbered else set()
        if _keys(sentence) & _TAKES_BACK and not named_here:
            return Reply()
    return Reply(kind, frozenset(chosen - named), frozenset(named))


def keeps(sentence: str, fact_id: str, status: str) -> bool:
    """A sentence that names the id and holds a keep word keeps the fact: "Do not end ID". To
    make a fact lasting or to bring it back, keep agrees."""
    if status in _KEEP_AGREES:
        return False
    return fact_id in re.findall(ID, sentence.lower()) and bool(_keys(sentence) & _KEEPS)


def asks_to_keep(sentence: str, fact_id: str) -> bool:
    """The agent's question whose yes keeps the fact: "Shall I keep ID?"."""
    return _flat(sentence).lower().rstrip("?").removeprefix("shall i ") == f"keep {fact_id}"


def join_ids(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}"


def _ask_words(memory: Memory, text) -> str:
    """Stored words for an ask: masked, on one line, with no double quote."""
    return clean(mask(str(text or ""), memory.env)).replace('"', "'").rstrip(" .!?")


def part_note(state: dict) -> str:
    """What an ask adds when it does not show the whole text of a fact."""
    return f" (not the whole text; `memory show {state['id']}` shows it)"


def shown(memory: Memory, state: dict, width: int = SHOWN_CHARS) -> str:
    """A fact's words as an ask shows them: the whole text when it fits in `width`. Else its
    summary, or the start of the text, and a note that this is only a part."""
    text = _ask_words(memory, state.get("text"))
    if len(text) <= width:
        whole = _ask_words(memory, load_text(state)) if topic(state) else text
        return whole if len(whole) <= width else text
    part = _ask_words(memory, load_text(state, with_topic=False))
    if len(part) > width:
        part = part[: width - 1].rstrip() + "…"
    return part + part_note(state)


def _own_summary(memory: Memory, state: dict) -> str:
    """The summary of a fact, or "" when it is the whole text, apart from capitals, spaces and the
    last full stop. A load shows the summary in place of the text, and a part of a text can say
    the opposite of the text, so an ask names each other summary."""
    summary, text = (
        " ".join(str(words).split()).lower().removesuffix(".").rstrip()
        for words in (load_text(state, with_topic=False), state.get("text", ""))
    )
    return "" if summary == text else _ask_words(memory, load_text(state, with_topic=False))


def says(memory: Memory, state: dict) -> str:
    """The first sentence of an ask: whose fact it is, its id and its words."""
    whose = "Your" if person_said(state) else "The"
    return f"{whose} {state.get('kind', 'fact')} {state['id']} says: {shown(memory, state)}."


# The agent writes its reason for REASON, before the question that replaces a fact.
REPLACE_ADVICE = "I recommend replacing it, because REASON"


def owner_ask(
    memory: Memory, states: list[dict], status: str, reason: str, path=None, new=None
) -> str:
    """What the agent says to the owner (U1): each fact's own words, for a Replace the whole text
    of the new fact and its summary, the reason, then the exact question as the last sentence, so
    the owner never has to look up an id."""
    said = [says(memory, state) for state in states]
    other = memory.fact(new) if status == "superseded" and new else None
    if other:
        words = shown(memory, other, NEW_SHOWN_CHARS)
        said.append(f"The new {other.get('kind', 'fact')} {new} says: {words}.")
        if summary := _own_summary(memory, other):
            said.append(f"Its summary says: {summary}.")
    if reason.rstrip(". "):
        said.append(f"{reason.rstrip('. ')}.")
    ids = join_ids([state["id"] for state in states])
    return " ".join([*said, ACTIONS[status].ask.format(ids=ids, path=path, new=new)])


def askable_path(path: str) -> bool:
    """A path that an ask can name: one word with no `?` and no quote. Anything else could end
    the ask early and put the agent's words where the owner's yes lands."""
    return bool(re.fullmatch(r"[^\s?\"'`]+", path))


def typed_form(status: str, ids: list[str], path=None, new=None) -> str:
    """The words that the owner can type instead: the ask as a request."""
    ask = ACTIONS[status].ask.format(ids=join_ids(ids), path=path, new=new).rstrip("?")
    return ask[0].lower() + ask[1:]


def names_ids(
    memory: Memory, ids: list[str], status: str, path: str | None = None, new: str | None = None
) -> Verdict:
    """Does the owner's own evidence of this session approve `status` for each id, so that an
    agent may change a fact that a person stated?

    Only a sentence that the owner typed (a prompt, or an answer that is no option) or the
    question that the owner said yes to in this turn counts, with the transcript proof of
    `check_claim`, and only in the form of ACTIONS (`asks`). The newest sentence with the id
    decides: one in no such form ("f-X is correct, thanks."), or with a word of _KEEPS ("Do not end
    ID"), keeps the fact, and so does a later sentence without that id and with a word of
    _TAKES_BACK ("End ID. Wait, I meant ID2."), also in a later prompt. Only a sentence whose
    take-back words are all of _KEEP_ONLY, and that names another id or a word of _ELSEWHERE
    ("Keep the rest."), leaves the approval. The sentence right after the approving one, in the
    same message, also takes it back when it names no id and defers (`_defers`: "End ID. Maybe
    later."). "End ID. End ID2, maybe later." approves ID. A pick never approves.
    """
    items = _session_evidence(memory)
    if isinstance(items, Verdict):
        return items
    kinds, words = [], None
    for fact_id in ids:
        newest = None  # the kind of the evidence of the newest sentence, or "keep"
        approved = False
        for item in items:  # oldest first
            if item.kind not in ("prompt", "approval"):
                continue
            just = False  # the sentence before, in this message, approved
            for sentence in sentences(item.text):
                keys = {key for key, _ in tokens(sentence)}
                named = re.findall(ID, sentence.lower())
                if fact_id not in named:
                    # Take-back words count only in the owner's own sentences, never in an ask
                    # of the agent: one ask of a block keeps no other ask's fact.
                    if item.kind == "prompt":
                        back = keys & (
                            _TAKES_BACK - _KEEP_ONLY if status in _KEEP_AGREES else _TAKES_BACK
                        )
                        elsewhere = back <= _KEEP_ONLY and (named or keys & _ELSEWHERE)
                        defers = just and not named and _defers(sentence, next_sentence=True)
                        if approved and ((back and not elsewhere) or defers):
                            newest, approved = "keep", False
                    just = False
                    continue
                approved = just = asks(status, sentence, fact_id, item.kind, path, new)
                newest = item.kind if approved else "keep"
                if approved:  # the owner's words, for owner_words: the whole ask, or the sentence
                    words = Match(item.kind, item.text if item.kind == "approval" else sentence)
        if newest is None:
            return Verdict(
                False,
                f"no sentence that the owner typed or approved in this session holds {fact_id}",
            )
        if newest == "keep":
            return Verdict(
                False,
                f"the newest sentence of the owner with {fact_id} does not approve it in the "
                "exact form",
            )
        kinds.append(newest)
    return Verdict(True, " and ".join(VIA[kind] for kind in dict.fromkeys(kinds)), words)


@dataclass(frozen=True)
class Gate:
    """What the one owner gate decided for an agent's status change of some facts."""

    told: tuple[dict, ...] = ()  # the facts that need the owner's approval
    verdict: Verdict | None = None  # the approval of them; None when `told` is empty
    refusal: str = ""  # why the change waits, with the ask to give the owner

    @property
    def passed(self) -> bool:
        return self.verdict is None or self.verdict.bound


def needs_owner(memory: Memory, state: dict, status: str | None, path: str | None = None) -> bool:
    """A change of `state` to `status` needs the owner: it moves a fact that a person stated out
    of active, purges it, brings it back into force (unless auto-tidy ended it), makes a stated
    rule lasting, or moves it between enforced and advisory. A fact that holds a built-in secret
    shape is free to purge: a `.env` value that any process in the checkout can write does not
    make it so (`shaped`). Each promotion of a private decision record to `path` needs the
    owner, whoever wrote it and whatever its status: a project ADR speaks for the project to each
    contributor. Only a promotion that the record already has, to the same path, is free."""
    if status == "promoted" and state.get("kind") == "decision":
        return not (state.get("status") == "promoted" and state.get("held_by") == path)
    if status not in ACTIONS or not person_said(state):
        return False
    words = state.get("owner_words")
    if isinstance(words, dict) and words.get("via") == "pasted":
        return False  # a paste could hold anyone's words, so the agent may end the fact
    if status == "purged":
        return not memory.shaped(state.get("id"))
    if status == "active":  # a promoted fact comes back freely, and an active one needs nothing
        return state.get("status") in ("expired", "wrong", "superseded") and not _tool_ended(state)
    if status in ("lasting", "enforced"):
        return state.get("kind") == "rule"
    if status == "advisory":  # dropping a REF that names no check stays free (`memory check`)
        return state.get("kind") == "rule" and not enforcement.is_false(memory.project, state)
    return state.get("status") == "active"


def _owner_decides(told: list[dict]) -> str:
    """Why the owner decides: a person stated the fact, or it is a private decision record that
    would become a project ADR. Only a stated fact is named as the owner's own."""
    stated_ids = [state["id"] for state in told if person_said(state)]
    others = [state["id"] for state in told if not person_said(state)]
    parts = [f"a person stated {', '.join(stated_ids)}"] if stated_ids else []
    if others:
        parts.append(
            f"the owner decides each promotion of decision {', '.join(others)} to a project ADR"
        )
    return " and ".join(parts)


def _tool_ended(state: dict) -> bool:
    """Auto-tidy wrote the newest end of the fact: its record has a `cid`."""
    ends = [c for c in state.get("history") or [] if c.get("status") not in (None, "active")]
    return bool(ends and ends[-1].get("cid"))


def gate(
    memory: Memory,
    states: list[dict],
    status: str | None,
    path: str | None = None,
    new: str | None = None,
) -> Gate:
    """The one gate of each writer that an agent runs to change whether, or how long, a fact
    that a person stated is active: `change`, `purge`, `keep`, `add --supersedes` and `tidy
    --apply`. Each fact that a person stated needs the
    owner's approval of `status` in this session (`names_ids`); a person at a terminal needs
    none."""
    told = [state for state in states if needs_owner(memory, state, status, path)]
    if not told or not running_tool():
        return Gate()
    ids = [state["id"] for state in told]
    why = _owner_decides(told)
    if path is not None and not askable_path(path):
        refusal = (
            f"{why}, so an agent may {ACTIONS[status].verb} only on "
            f"the owner's approval, and no ask can name {clean(path)!r}: it holds a space, a "
            "question mark or a quote. Nothing was written. Name a path without them."
        )
        return Gate(tuple(told), Verdict(False, "the path cannot be asked about"), refusal)
    # Only a Replace names NEW: "End ID." still approves an end with --superseded-by NEW.
    named = new if status == "superseded" else None
    verdict = names_ids(memory, ids, status, path=path, new=named)
    if verdict.bound:
        return Gate(tuple(told), verdict)
    reason = REPLACE_ADVICE if status == "superseded" else "REASON"
    ask = owner_ask(memory, told, status, reason, path=path, new=new)
    typed = typed_form(status, ids, path=path, new=new)
    refusal = (
        f"{why}, so an agent may {ACTIONS[status].verb} only on the "
        f"owner's approval in this session, and {verdict.via}. Nothing was written. Ask the owner: "
        f"end your message with this exact text, with your reason in one sentence for REASON: "
        f'"{ask}" After the owner\'s yes, run your command again. Or the owner types "{typed}".'
    )
    return Gate(tuple(told), verdict, refusal)
