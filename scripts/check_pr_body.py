#!/usr/bin/env python3
"""Fail when a pull-request body does not follow the shared form.

Required nonempty H2 sections, in order, each exactly once:

  ## TL;DR
  ## Why
  ## How it works
  ## Summary
  ## Subjective calls
  ## Files changed
  ## How to test
  ## Review
  ## Not verified, and what needs a yes

"None." fills a section. A comment, a lone list mark, and a table with no
filled row do not. How it works, How to test and Review have more rules below.

Canonical body (Option A — prevents two visible copies):

  When CURSOR_AGENT_PR_BODY_BEGIN/END markers are present, the body is the
  text between them. A single cursor.com agent footer after END is ignored.
  Markers alone do not fail. Two marker pairs, or required headings both
  inside and outside the marker block, fail as a duplicate body.

Explicit authorship credits fail in PR_TITLE and the full PR description.
Also requires a ```mermaid fence and a sentence under How it works. Fails on
"Generated with", model names/ids, and Co-authored-by / Signed-off-by
trailers in the canonical body. Bare product names (Claude, Cursor,
Codex) are fine. "Open in Cursor" / "Open in Web" fail only inside the
canonical body (footer after END is ignored).

Extra shape rules (copyable with .github/workflows/pr-standards.yml):

  - No standalone Pending/TBD/TODO lines; no "paste the body" /
    "once the PR number is known" phrases
  - How to test: exactly three lines labeled Unit: / Smoke: /
    End-to-end:, each with a command+result or "not needed, because"
  - Rough STE: prose sentences over 25 words fail (skips code fences,
    tables, and mermaid)
  - Review: at least one fixed / accepted / rejected finding, and a
    head sha (short ok). When PR_HEAD_SHA is set, the Review sha must
    match that value (full or prefix of length >= 7).

Requires Python 3.10+ (stdlib only; no third-party imports).

Usage:
  python3 scripts/check_pr_body.py [PATH]
  PR_BODY='...' python3 scripts/check_pr_body.py

Reads PATH when given, else the PR_BODY environment variable, else stdin.
Exit 0 when clean, 1 when problems are found, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

REQUIRED_HEADINGS = [
    "TL;DR",
    "Why",
    "How it works",
    "Summary",
    "Subjective calls",
    "Files changed",
    "How to test",
    "Review",
    "Not verified, and what needs a yes",
]

_H2 = re.compile(r"^ {0,3}##(?:[ \t]+(.*?))?[ \t]*$", re.M)
_MERMAID = re.compile(r"^```mermaid\s*$", re.M | re.I)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)

_BEGIN = re.compile(r"<!--\s*CURSOR_AGENT_PR_BODY_BEGIN\s*-->", re.I)
_END = re.compile(r"<!--\s*CURSOR_AGENT_PR_BODY_END\s*-->", re.I)

_MODEL_ID = re.compile(
    r"(?i)\b(?:"
    r"gpt-[\w.\-]+|"
    r"o[1-9](?:-[\w.\-]+)+|"
    r"claude-[\w.\-]+|"
    r"gemini-[\w.\-]+|"
    r"composer-[\w.\-]+|"
    r"grok-[\w.\-]+|"
    r"llama-[\w.\-]+|"
    r"mistral-[\w.\-]+|"
    r"codex-[\w.\-]+|"
    r"cursor-[\w.\-]+"
    r")\b"
)
_ASSET_SUFFIX = re.compile(
    r"\.(?:png|jpe?g|gif|webp|svg|ico|js|css|map|md|txt)$",
    re.I,
)

_GENERATED_WITH = re.compile(r"Generated with", re.I)
_OPEN_PHRASES = ("Open in Cursor", "Open in Web")
_TRAILER = re.compile(r"(?im)^\s*(?:Co-authored-by|Co-Authored-By|Signed-off-by|Signed-Off-By)\s*:")

# Whole-line / bullet placeholders only (not mid-sentence English).
_STANDALONE_PLACEHOLDER = re.compile(
    r"(?im)^(?:[-*]\s+)?(?:\*\*)?(Pending|TBD|TODO)(?:\*\*)?\s*[.!?]?\s*$"
)
_PLACEHOLDER_PHRASE = re.compile(r"(?i)(?:paste the body|once the PR number is known)")

_TEST_LABELS = ("Unit", "Smoke", "End-to-end")
_TEST_LINE = re.compile(
    r"^(?:[-*]\s+)?(Unit|Smoke|End-to-end)\s*:\s*(.*?)\s*$",
    re.I,
)
_NOT_NEEDED = re.compile(r"(?i)not needed,\s*because")
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b", re.I)
_DISPOSITION = re.compile(r"(?i)\b(?:fixed|accepted|rejected)\b")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def canonical_pr_body(text: str) -> tuple[str, list[str]]:
    """Return (canonical body, packaging errors).

    Option A: text between a single BEGIN/END pair is the body. A footer
    after END is ignored. Duplicate marker pairs or required headings
    outside the pair fail.
    """
    errors: list[str] = []
    begins = list(_BEGIN.finditer(text))
    ends = list(_END.finditer(text))

    if not begins and not ends:
        return text, errors

    if len(begins) != 1 or len(ends) != 1:
        errors.append(
            "duplicate CURSOR_AGENT_PR_BODY marker wrap found. "
            "Fix: keep a single BEGIN/END pair around one body."
        )
        return text, errors

    begin, end = begins[0], ends[0]
    if end.start() < begin.end():
        errors.append(
            "CURSOR_AGENT_PR_BODY markers are out of order. "
            "Fix: place BEGIN before END around one body."
        )
        return text, errors

    inside = text[begin.end() : end.start()]
    outside = text[: begin.start()] + text[end.end() :]

    outside_titles = []
    for match in _H2.finditer(_outside_fences(_strip_comments(outside))):
        outside_titles.append((match.group(1) or "").strip())
    if outside_titles:
        shown = ", ".join(sorted(set(outside_titles)))
        errors.append(
            "duplicate PR body: heading(s) appear outside the "
            f"CURSOR_AGENT marker block ({shown}). "
            "Fix: keep one body inside the markers only."
        )

    return inside, errors


def _section(text: str, title: str) -> str | None:
    match = next((m for m in _H2.finditer(text) if m.group(1) == title), None)
    if match is None:
        return None
    rest = text[match.end() :]
    stop = _H2.search(rest)
    return rest[: stop.start()] if stop else rest


def _strip_comments(text: str) -> str:
    return _HTML_COMMENT.sub("", text)


_WRITER = (
    r"(?:AI|an? AI(?: agent| assistant)?|(?:a |the )?(?:language )?model|Claude|Codex|"
    r"(?:GitHub )?Copilot|ChatGPT|OpenAI|OpenCode|GPT-?\d[\w.-]*|Cursor|Gemini|Grok|Devin|Aider)"
)
_WORK = r"(?:code|changes?|patch|PR|pull request|commit|fix|implementation)"
_MADE = r"(?:co-?)?(?:generated|written|authored|created|implemented|drafted|assisted|made|built)"
_CREDIT = re.compile(
    rf"(?:^\W*|[.!?] +|\b{_WORK} (?:(?:was|is|were|are|has been) )?)"
    rf"(?:{_MADE}[- ](?:by|with)(?:: *| +)(?:the )?{_WRITER}\b"
    rf"|AI[- ]{_MADE}(?=[.!?]|$| {_WORK}\b))"
    rf"|\bAI[- ]{_MADE} {_WORK}\b"
    rf"|\b{_WRITER}(?: Code)?(?: and)? "
    r"(?:wrote|authored|implemented|generated|created|drafted|made)"
    rf" (?:this(?=[.!?]|$)|(?:this|the|these|my|our) {_WORK})\b",
    re.I | re.M,
)


def has_attribution(text: str) -> bool:
    """Match contribution credits, leaving descriptions of tool output alone."""
    prose = re.sub(r"[*_\[\]`]", "", _outside_fences(text))
    return bool(
        _CREDIT.search(re.sub(r"[ \t]+", " ", prose)) or _CREDIT.search(" ".join(prose.split()))
    )


def _check_markers(text: str, errors: list[str]) -> None:
    open_hits = [phrase for phrase in _OPEN_PHRASES if phrase in text]
    if open_hits:
        shown = " / ".join(open_hits)
        errors.append(
            f"{shown} found in the canonical PR body. "
            "Fix: remove Open in Cursor / Open in Web from the body "
            "(a cursor.com footer after CURSOR_AGENT_PR_BODY_END is ignored)."
        )

    if _GENERATED_WITH.search(text):
        errors.append(
            '"Generated with" attribution found. '
            'Fix: remove "Generated with ..." lines from the PR body.'
        )

    models = sorted(
        {m.group(0) for m in _MODEL_ID.finditer(text) if not _ASSET_SUFFIX.search(m.group(0))}
    )
    for model in models:
        errors.append(
            f"model id {model!r} found. "
            "Fix: remove model names/ids from the PR body; product names "
            "(Claude, Cursor, Codex) are fine."
        )


def _is_filled(section: str) -> bool:
    """Report text of the author: not list marks, a table head, or empty table cells."""
    lines = [line.strip() for line in section.splitlines()]
    for index, line in enumerate(lines):
        below = lines[index + 1] if index + 1 < len(lines) else ""
        table_head = (
            "|" in below
            and "-" in below
            and not below.strip("|:- \t")
            and not (index and lines[index - 1].startswith("|"))
        )
        if not table_head and line.strip("|:-* \t"):
            return True
    return False


def _check_headings(text: str, errors: list[str]) -> None:
    order = "; ".join(REQUIRED_HEADINGS)
    found: list[str] = []
    matches = list(_H2.finditer(text))
    for index, match in enumerate(matches):
        title = (match.group(1) or "").strip()
        if title not in REQUIRED_HEADINGS:
            errors.append(
                f"unexpected heading {title!r}. "
                f"Fix: use only the required headings, spelled like this: {order}."
            )
            continue
        found.append(title)
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        if not _is_filled(text[match.end() : end]):
            errors.append(
                f'the heading "## {title}" is empty. '
                "Fix: write at least one sentence below it. A table needs a filled row. "
                '"None." is enough where there is nothing to say.'
            )

    for title in REQUIRED_HEADINGS:
        count = found.count(title)
        if count > 1:
            errors.append(
                f"heading {title!r} appears {count} times. "
                f"Fix: keep a single ## {title} section; remove the duplicate copy."
            )

    for index, title in enumerate(REQUIRED_HEADINGS):
        if title not in found:
            place = f'after the section "## {REQUIRED_HEADINGS[index - 1]}"' if index else "first"
            errors.append(
                f'the heading "## {title}" is missing. Fix: add it {place}, with text below it.'
            )
    if sorted(found) == sorted(REQUIRED_HEADINGS) and found != REQUIRED_HEADINGS:
        errors.append(f"required headings are out of order. Fix: use this order: {order}.")


def _check_mermaid(text: str, errors: list[str]) -> None:
    how = _section(text, "How it works")
    if how is None:
        return
    if not _MERMAID.search(how):
        errors.append(
            "How it works lacks a ```mermaid fence. "
            "Fix: add a ```mermaid code fence under How it works."
        )
    elif not _is_filled("\n".join(x for x in how.splitlines() if not _FENCE.match(x))):
        errors.append(
            "How it works has a diagram but no sentence. "
            "Fix: add one sentence that says what to notice in the diagram."
        )


def _outside_fences(text: str, *, keep_blocks: bool = False) -> str:
    """Represent nonempty fenced examples by their opening marker for section checks."""
    out: list[str] = []
    fence = ""
    opening = ""
    for line in text.splitlines():
        match = _FENCE.match(line)
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip():
                fence = ""
            elif keep_blocks and opening and line.strip():
                out.append(opening)
                opening = ""
        elif match:
            fence = match[1]
            opening = line
        else:
            out.append(line)
    return "\n".join(out)


def _check_placeholders(visible: str, errors: list[str]) -> None:
    # H2: skip fences. H1: Pending/TBD/TODO only as a whole line or bullet.
    scan = _outside_fences(visible)
    words = sorted({m.group(1) for m in _STANDALONE_PLACEHOLDER.finditer(scan)})
    phrases = sorted({m.group(0) for m in _PLACEHOLDER_PHRASE.finditer(scan)})
    for item in words + phrases:
        errors.append(
            f"placeholder text {item!r} found. "
            "Fix: replace Pending/TBD/TODO and paste-later notes with real STE prose."
        )


def _test_line_ok(body: str) -> bool:
    if _NOT_NEEDED.search(body):
        return True
    # Prefer backticks, but allow a bare command plus trailing result text.
    if "`" in body:
        without_cmds = re.sub(r"`[^`]*`", " ", body).strip()
        return bool(without_cmds and re.search(r"[A-Za-z0-9]", without_cmds))
    if not re.search(r"[A-Za-z0-9]", body):
        return False
    # Result separators: em/en dash, ASCII hyphen-minus, colon, or "Result".
    em_en = "\u2014|\u2013"
    if re.search(r"(?i)\bResult\b\s*\S", body):
        return True
    if re.search(rf"(?:{em_en})\s*\S", body):
        return True
    # "cmd - pass" or "cmd: pass" (separator with surrounding spaces / end token)
    if re.search(r"\s[-:]\s+\S", body):
        return True
    return bool(re.search(r":\s*\S", body))


def _check_how_to_test(text: str, errors: list[str]) -> None:
    section = _section(text, "How to test")
    if section is None:
        return
    visible = _strip_comments(section)
    lines = [ln.strip() for ln in visible.splitlines() if ln.strip()]
    parsed: list[tuple[str, str]] = []
    for line in lines:
        match = _TEST_LINE.match(line)
        if match is None:
            errors.append(
                "How to test has a non-labeled line. "
                "Fix: keep exactly three lines: Unit: / Smoke: / End-to-end:."
            )
            return
        parsed.append((match.group(1), match.group(2)))

    norm = []
    for label, _ in parsed:
        low = label.casefold()
        if low == "unit":
            norm.append("Unit")
        elif low == "smoke":
            norm.append("Smoke")
        else:
            norm.append("End-to-end")

    expected = list(_TEST_LABELS)
    if norm != expected:
        errors.append(
            "How to test must be exactly three lines Unit:/Smoke:/End-to-end: "
            f"(found {norm!r}). "
            "Fix: use those three labels in order, one line each."
        )
        return

    for label, body in zip(norm, (b for _, b in parsed), strict=True):
        if not _test_line_ok(body):
            errors.append(
                f"How to test {label} line needs a command+result or "
                "'not needed, because'. "
                f"Fix: rewrite the {label} line with a command and result, "
                "or 'not needed, because …'."
            )


def _prose_regions(text: str) -> str:
    out: list[str] = []
    for line in _outside_fences(text).splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            continue
        if stripped.startswith("#"):
            continue
        if stripped.startswith(("- ", "* ")):
            continue
        if _TEST_LINE.match(stripped):
            continue
        out.append(line)
    return "\n".join(out)


def _check_ste(visible: str, errors: list[str]) -> None:
    prose = _prose_regions(visible)
    blob = re.sub(r"\s+", " ", prose).strip()
    if not blob:
        return
    for sentence in _SENTENCE_SPLIT.split(blob):
        sentence = sentence.strip()
        if not sentence:
            continue
        words = sentence.split()
        if len(words) > 25:
            preview = " ".join(words[:12]) + "…"
            errors.append(
                f"prose sentence has {len(words)} words (limit 25): {preview!r}. "
                "Fix: split into shorter STE sentences (about 25 words or fewer)."
            )


def _check_review(text: str, errors: list[str]) -> None:
    section = _section(text, "Review")
    if section is None:
        return
    visible = _strip_comments(section)
    if not _DISPOSITION.search(visible):
        errors.append(
            "Review has no fixed/accepted/rejected findings. "
            "Fix: record findings as fixed, accepted, or rejected."
        )

    labeled = re.findall(
        r"(?i)\b(?:Head|sha)\s*[:#]?\s*([0-9a-f]{7,40})\b",
        visible,
    )
    if not labeled:
        errors.append(
            "Review does not name the current head sha. "
            "Fix: add a Head: <sha> line in Review (short form is ok)."
        )
        return
    shas = labeled

    expected = os.environ.get("PR_HEAD_SHA") or os.environ.get("HEAD_SHA")
    if not expected:
        return
    expected = expected.strip().lower()
    if len(expected) < 7:
        errors.append(
            "PR_HEAD_SHA env is shorter than 7 characters. "
            "Fix: pass the full pull request head sha to the check."
        )
        return
    ok = False
    for found in shas:
        low = found.lower()
        if len(low) >= 7 and (expected.startswith(low) or low.startswith(expected)):
            ok = True
            break
    if not ok:
        errors.append(
            "Review head sha does not match PR_HEAD_SHA. "
            f"Fix: name the current head sha ({expected[:7]}…) in Review."
        )


def check_body(text: str) -> list[str]:
    """Return problem lines for one PR body (empty when clean)."""
    canonical, errors = canonical_pr_body(text)
    # Packaging errors still allow shape checks on the best-effort body.
    title = os.environ.get("PR_TITLE", "")
    if has_attribution(title) or has_attribution(text):
        errors.append(
            "AI attribution found. Fix: remove authorship claims from the title and body."
        )
    _check_markers(canonical, errors)
    if _TRAILER.search(title) or _TRAILER.search(text):
        errors.append(
            "AI/co-author trailer found. Fix: remove Co-authored-by / Signed-off-by trailers."
        )
    visible = _strip_comments(canonical)
    sections = _outside_fences(visible, keep_blocks=True)
    _check_headings(sections, errors)
    _check_mermaid(sections, errors)
    _check_placeholders(visible, errors)
    _check_how_to_test(sections, errors)
    _check_ste(visible, errors)
    _check_review(sections, errors)
    return errors


def _read_body(path: str | None) -> str:
    if path is not None:
        return Path(path).read_text(encoding="utf-8")
    env = os.environ.get("PR_BODY")
    if env is not None:
        return env
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise SystemExit("usage: check_pr_body.py [PATH]  (or set PR_BODY, or pipe stdin)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        nargs="?",
        help="PR body file (default: PR_BODY env or stdin)",
    )
    args = parser.parse_args(argv)
    try:
        body = _read_body(args.path)
    except OSError as exc:
        print(f"pr-body: could not read input: {exc}", file=sys.stderr)
        return 2
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2

    problems = check_body(body)
    if not problems:
        print("pr-body: ok")
        return 0
    print(f"pr-body: {len(problems)} problem(s)", file=sys.stderr)
    for line in problems:
        print(f"error: {line}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
