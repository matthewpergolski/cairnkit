"""`memory docs --open`: one local HTML page with the stories, the structure and the maps.

All repo and story text is escaped. Story Markdown goes through a small renderer that knows
headings, paragraphs, lists, tables, code and links, and emits no raw HTML. Mermaid loads from a
pinned CDN file with an integrity hash; offline, the diagram text and all words stay readable.
The tool makes no network call.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import re
import sys

from cairnkit.docs_cmd import Absent, Current, Page, Stale, build_atlas, freshness
from cairnkit.docs_pages_behavior import shape_line
from cairnkit.docs_shape import Route, StateFunc, StateGroup, Verb
from cairnkit.docs_story import (
    DOCS,
    VIEW,
    Freshness,
    Gap,
    Gone,
    Moved,
    NoStory,
    Unreadable,
    Workspace,
    _workspace,
    change_summary,
    read_story,
    replace_file,
    state_word,
)
from cairnkit.docs_story_page import PageError, front_matter
from cairnkit.docs_subjects import (
    Need,
    NeedKind,
    Process,
    Subject,
    ranked,
    short_name,
    split_source,
)
from cairnkit.paths import Project
from cairnkit.selection import clean_path
from cairnkit.writing import fail

MERMAID_VERSION = "12.2.0"
MERMAID_URL = f"https://cdn.jsdelivr.net/npm/mermaid@{MERMAID_VERSION}/dist/mermaid.min.js"
# sha384 of that file, computed from the file as served; it matches the npm tarball.
MERMAID_SRI = "sha384-8xUhuLNMjW/cI2Dacg3DR4WliYznvIg0LVG1stctThKD/YVrJFI9TNCFxft5NYgp"
# The diagram takes its colors from the page's own CSS, so it follows the page in light and
# dark, and it draws again when the color scheme changes.
_INIT = """(function () {
  var timer = null;
  function stopPlay() {
    if (timer) { clearInterval(timer); timer = null; }
  }
  function stepsOf(box) { return box.querySelectorAll("details"); }
  function indexOpen(box) {
    var steps = stepsOf(box);
    for (var i = 0; i < steps.length; i++) if (steps[i].open) return i;
    return 0;
  }
  function show(box, at) {
    var steps = stepsOf(box);
    if (at < 0 || at >= steps.length) return false;
    for (var i = 0; i < steps.length; i++) steps[i].open = i === at;
    return true;
  }
  document.addEventListener("click", function (event) {
    var jump = event.target.closest("[data-jump]");
    if (jump) {
      var el = document.getElementById(jump.getAttribute("data-jump"));
      if (el && el.scrollIntoView) el.scrollIntoView();
      return;
    }
    var act = event.target.closest("[data-act]");
    if (!act) return;
    var box = act.closest("[data-scenario]");
    if (!box) return;
    var name = act.getAttribute("data-act");
    if (name === "pause" || name === "back" || name === "next") stopPlay();
    if (name === "back") show(box, indexOpen(box) - 1);
    if (name === "next") show(box, indexOpen(box) + 1);
    if (name === "play") {
      stopPlay();
      timer = setInterval(function () {
        if (!show(box, indexOpen(box) + 1)) stopPlay();
      }, 1500);
    }
  });
  if (!window.mermaid) return;
  var blocks = Array.prototype.slice.call(document.querySelectorAll('pre.mermaid'));
  blocks.forEach(function (b) { b.dataset.source = b.textContent; });
  function draw() {
    var css = getComputedStyle(document.documentElement);
    var v = function (name) { return css.getPropertyValue(name).trim(); };
    mermaid.initialize({startOnLoad: false, securityLevel: 'strict', theme: 'base',
      themeVariables: {darkMode: v('--scheme') === 'dark', background: v('--card'),
        primaryColor: v('--node'), primaryTextColor: v('--fg'), primaryBorderColor: v('--muted'),
        secondaryColor: v('--node'), tertiaryColor: v('--card'), lineColor: v('--muted'),
        textColor: v('--fg'), nodeTextColor: v('--fg'), edgeLabelBackground: v('--card'),
        clusterBkg: v('--bg'), clusterBorder: v('--line'), noteBkgColor: v('--warn-bg'),
        noteTextColor: v('--fg'), fontFamily: 'system-ui, sans-serif'}});
    blocks.forEach(function (b) {
      b.removeAttribute('data-processed');
      b.textContent = b.dataset.source;
    });
    mermaid.run({nodes: blocks});
  }
  draw();
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
})();"""

_STYLE = """
:root { color-scheme: light dark; --scheme: light; --fg: #1d1d1f; --bg: #fbfbfa;
  --muted: #5f6368; --line: #d9d9d6; --card: #ffffff; --node: #eef1f6; --warn: #8a4b00;
  --warn-bg: #fff4e0; --ok: #1e6b3a; }
@media (prefers-color-scheme: dark) { :root { --scheme: dark; --fg: #e8e8e6; --bg: #161617;
  --muted: #a0a3a8; --line: #38383a; --card: #1f1f21; --node: #2b2f36; --warn: #ffcf8a;
  --warn-bg: #3a2a12; --ok: #8fd6a4; } }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 52rem; margin: 0 auto; padding: 1.5rem 1rem 4rem; }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; }
h2 { font-size: 1.25rem; margin-top: 2rem; border-bottom: 1px solid var(--line); }
article { background: var(--card); border: 1px solid var(--line); border-radius: 8px;
  padding: 1rem 1.25rem; margin: 1.25rem 0; overflow-wrap: anywhere; }
.tool { color: var(--muted); font-size: .9rem; margin: .25rem 0; }
.warn { color: var(--warn); background: var(--warn-bg); border-radius: 6px; padding: .4rem .6rem;
  font-size: .95rem; margin: .4rem 0; }
.ok { color: var(--ok); }
nav ul { padding-left: 1.2rem; } nav li { margin: .15rem 0; }
pre { overflow-x: auto; background: var(--bg); border: 1px solid var(--line); border-radius: 6px;
  padding: .6rem; font-size: .85rem; white-space: pre; }
pre.mermaid { background: transparent; text-align: center; }
code { font: .88em ui-monospace, SFMono-Regular, Menlo, monospace; }
table { border-collapse: collapse; display: block; overflow-x: auto; font-size: .9rem; }
th, td { border: 1px solid var(--line); padding: .3rem .5rem; text-align: left;
  vertical-align: top; }
details.shape { margin-top: 1rem; border-top: 1px dashed var(--line); padding-top: .5rem; }
details.shape summary { cursor: pointer; color: var(--muted); }
"""


def esc(text: object) -> str:
    return html.escape(str(text), quote=True)


_INLINE = re.compile(r"`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\s]+)\)|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*")


def inline(text: str) -> str:
    """Markdown inline text as HTML: code, links, bold and italic. Everything else is escaped."""
    out, at = [], 0
    for match in _INLINE.finditer(text):
        out.append(esc(text[at : match.start()]))
        code, label, url, bold, italic = match.groups()
        if code is not None:
            out.append(f"<code>{esc(code)}</code>")
        elif label is not None:
            if re.match(r"(?i)^https?://", url):
                out.append(f'<a href="{esc(url)}" rel="noopener noreferrer">{esc(label)}</a>')
            else:
                out.append(f"{esc(label)} ({esc(url)})")
        elif bold is not None:
            out.append(f"<strong>{esc(bold)}</strong>")
        else:
            out.append(f"<em>{esc(italic)}</em>")
        at = match.end()
    out.append(esc(text[at:]))
    return "".join(out)


def _cells(row: str) -> list[str]:
    row = row.strip().removeprefix("|").removesuffix("|")
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", row)]


def markdown(text: str, shift: int = 1) -> str:
    """A safe Markdown subset as HTML. It never passes raw HTML through: a tag in the text shows
    as text. A heading moves down `shift` levels, so a story's `#` sits under the page's."""
    lines = text.splitlines()
    out: list[str] = []
    para: list[str] = []
    at = 0

    def flush() -> None:
        if para:
            out.append(f"<p>{inline(' '.join(part.strip() for part in para))}</p>")
            para.clear()

    while at < len(lines):
        line = lines[at]
        fence = re.match(r"^\s*(```+|~~~+)\s*([\w-]*)", line)
        if fence:
            flush()
            mark, lang, block = fence.group(1), fence.group(2), []
            at += 1
            while at < len(lines) and not lines[at].strip().startswith(mark):
                block.append(lines[at])
                at += 1
            at += 1
            body = esc("\n".join(block))
            if lang == "mermaid":
                out.append(f'<pre class="mermaid">{body}</pre>')
            elif lang != "scenario":
                out.append(f"<pre><code>{body}</code></pre>")
            continue
        heading = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if heading:
            flush()
            level = min(6, len(heading.group(1)) + shift)
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            at += 1
            continue
        if line.lstrip().startswith("|") and at + 1 < len(lines):
            rule = lines[at + 1].strip()
            if re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?", rule):
                flush()
                head = _cells(line)
                rows = []
                at += 2
                while at < len(lines) and lines[at].lstrip().startswith("|"):
                    rows.append(_cells(lines[at]))
                    at += 1
                cells = "".join(f"<th>{inline(c)}</th>" for c in head)
                body = "".join(
                    "<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in rows
                )
                out.append(f"<table><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table>")
                continue
        item = re.match(r"^\s*([-*+]|\d+[.)])\s+(.*)$", line)
        if item:
            flush()
            ordered = item.group(1)[0].isdigit()
            entries: list[str] = []
            while at < len(lines):
                match = re.match(r"^\s*([-*+]|\d+[.)])\s+(.*)$", lines[at])
                if match and match.group(1)[0].isdigit() == ordered:
                    entries.append(match.group(2))
                elif lines[at].startswith(("  ", "\t")) and lines[at].strip() and entries:
                    entries[-1] += " " + lines[at].strip()
                else:
                    break
                at += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline(e)}</li>" for e in entries) + f"</{tag}>")
            continue
        if not line.strip():
            flush()
        else:
            para.append(line)
        at += 1
    flush()
    return "\n".join(out)


def _code_list(names: list[str] | tuple[str, ...]) -> str:
    return ", ".join(f"<code>{esc(name)}</code>" for name in names)


def _need_name(need: Need) -> str:
    if need.kind in (NeedKind.OUTCOME, NeedKind.SCHEDULE, NeedKind.SOURCE):
        return need.name
    return short_name(need.name)


def out_of_date(name: str, state: Moved) -> str:
    """The out-of-date line as HTML: first what matters most to the story, in words, then a
    count of the other changes."""
    said, other = change_summary(state)
    sentences = [f"Since this was written, {said[0]}"] if said else []
    sentences += [part[0].upper() + part[1:] for part in said[1:]]
    if other:
        changes = f"{other} {'other ' if said else ''}change{'s' if other > 1 else ''}"
        start = "And" if said else f"Since this was written, there {'is' if other == 1 else 'are'}"
        files = bool(state.added or state.removed) and all(
            line.startswith("source ") for line in (*state.added, *state.removed)
        )
        where = "in the cited files" if files else "in the functions it reaches"
        sentences.append(f"{start} {changes} {where}")
    text = " ".join(f"{sentence}." for sentence in sentences)
    return (
        f"Out of date. {inline(text)} <code>memory docs story {esc(name)}</code> lists each "
        "change, and an agent can update the story from there."
    )


def _tool_lines(name: str, state: Freshness) -> list[str]:
    if isinstance(state, NoStory):
        return []
    record = state.record
    who = (
        f"An agent ({record.written.by.removeprefix('agent:')})"
        if record.written.by
        else "An agent"
    )
    at = record.written.commit[:7] if record.written.commit else f"on {record.written.at[:10]}"
    at = f"at <code>{esc(at)}</code>" if record.written.commit else esc(at)
    checks = (
        "cairnkit checks that the cited files still have the same bytes. "
        "It does not check the words."
        if record.kind == "process"
        else "cairnkit checks that the code still has the same shape. It does not check the words."
    )
    lines = [f'<p class="tool">{esc(who)} wrote this {at}. {checks}</p>']
    if isinstance(state, Moved):
        lines.append(f'<p class="warn">{out_of_date(name, state)}</p>')
    if isinstance(state, Unreadable):
        lines.append(
            f'<p class="warn">The story file cannot be read: {esc(state.problem)}. An agent can '
            f"fix it and save it again with <code>memory docs save {esc(name)}</code>.</p>"
        )
    if isinstance(state, Gone):
        lines.append(
            f'<p class="warn">Gone. The code no longer has {esc(record.title)}. This story tells '
            "of code that is not there now.</p>"
        )
    if isinstance(state, (Moved, Gap)) and state.gaps:
        count = len(state.gaps)
        named = _code_list([_need_name(g) for g in state.gaps])
        if record.kind == "process":
            noun = "file" if count == 1 else "files"
            sentence = f"This story does not cite {count} {noun}: {named}."
        else:
            noun = "thing" if count == 1 else "things"
            sentence = f"The code has {count} {noun} that this story does not cite: {named}."
        lines.append(f'<p class="warn">{sentence}</p>')
    return lines


def _row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _player(origin: Process) -> str:
    """The step lists and their buttons. The buttons need the inline script. A summary does not."""
    if not origin.scenarios:
        return ""
    jumps = []
    blocks = []
    for number, item in enumerate(origin.scenarios):
        target = f"scenario-{number}-{esc(origin.name)}"
        jumps.append(f'<button type="button" data-jump="{target}">{esc(item.title)}</button>')
        steps = []
        for index, step in enumerate(item.steps):
            opened = " open" if index == 0 else ""
            actor = f"<p>{esc(step.actor)}</p>" if step.actor else ""
            steps.append(
                f"<li><details{opened}><summary>{esc(step.title)}</summary>"
                f"<p>{esc(step.text)}</p><p><code>{esc(step.source)}</code></p>{actor}</details></li>"
            )
        blocks.append(
            f'<section id="{target}" data-scenario="{esc(item.id)}">'
            f"<h3>{esc(item.title)}</h3><p>"
            '<button type="button" data-act="back">Back</button> '
            '<button type="button" data-act="next">Next</button> '
            '<button type="button" data-act="play">Play</button> '
            '<button type="button" data-act="pause">Pause</button></p>'
            f"<ol>{''.join(steps)}</ol></section>"
        )
    return f'<nav class="player">{"".join(jumps)}</nav>{"".join(blocks)}'


def shape_table(subject: Subject, revision: str | None) -> str:
    """'What the code shows' under a story, drawn by the tool from the shape. A process story
    says 'What the cited files show' and lists each path with the hash of its bytes."""
    origin = subject.origin
    at = esc(revision[:7]) if revision else "an unknown commit"
    if isinstance(origin, Process):
        rows = []
        for item in subject.items:
            found = split_source(item)
            if found:
                path, digest = found
                rows.append(_row(f"<code>{esc(path)}</code>", f"<code>{esc(digest)}</code>"))
        return (
            '<details class="shape" open><summary>What the cited files show</summary>'
            f'<p class="tool">From the cited files, no model, at <code>{at}</code>.</p>'
            f"<table><tbody>{''.join(rows)}</tbody></table></details>"
        )
    rows: list[str] = []
    if isinstance(origin, Route):
        rows.append(_row("Route", f"<code>{esc(subject.title)}</code>"))
        before = list(origin.before) + (["unknown"] if origin.before_unknown else [])
        rows.append(_row("Runs before", _code_list(before) or "nothing"))
        rows.append(_row("Outcomes", _code_list([str(c) for c in origin.outcomes])))
        if subject.schedules:
            rows.append(_row("On a schedule", _code_list([s.when for s in subject.schedules])))
    elif isinstance(origin, StateGroup):
        fields = [f"{f.field} ({' '.join(f.values) or f.kind.value})" for f in origin.fields]
        rows.append(_row("Fields", _code_list(fields)))
    elif isinstance(origin, StateFunc):
        rows.append(_row("Returns one of", _code_list([short_name(r) for r in origin.returns])))
    writes: dict[str, list[str]] = {}
    if isinstance(origin, StateGroup):
        for write in origin.writes:
            sets = ", ".join(f"{n}={v}" for n, v in write.fields)
            writes.setdefault(short_name(write.function), []).append(sets)
    for step in subject.reach.steps if subject.reach else ():
        if step.verb is Verb.WRITES:
            writes.setdefault(short_name(step.function), []).append(step.target.rsplit(".", 1)[-1])
    rows += [
        _row(f"Writes: <code>{esc(fn)}</code>", _code_list(sorted(set(v))))
        for fn, v in sorted(writes.items())
    ]
    if subject.reach:
        steps = subject.reach.steps
        for verb, word in ((Verb.SENDS, "Sends"), (Verb.SAVES, "Saves"), (Verb.RAISES, "Raises")):
            found = sorted(
                {
                    step.target.rsplit(" ", 1)[0] if verb is Verb.SAVES else step.target
                    for step in steps
                    if step.verb is verb
                }
            )
            if found:
                rows.append(_row(word, _code_list([short_name(t) for t in found])))
        rows.append(_row("Functions reached", str(len(subject.reach.functions))))
    return (
        '<details class="shape" open><summary>What the code shows</summary>'
        f'<p class="tool">From the code, no model, at <code>{at}</code>.</p>'
        f"<table><tbody>{''.join(rows)}</tbody></table></details>"
    )


def _story(ws: Workspace, name: str) -> tuple[str, str]:
    """The HTML of one story, and its title for the list."""
    text = read_story(ws.memdir, name) or ""
    state = ws.freshness(name)
    record = ws.records[name]
    title, summary, body = record.title, "", text
    try:
        front, body = front_matter(text)
        title = str(front.get("title") or title)
        summary = str(front.get("summary") or "")
    except PageError:
        pass
    # The page's own heading already shows the title.
    body = re.sub(rf"\A\s*#\s+{re.escape(title)}\s*\n", "", body)
    subject = ws.subject_for(record)
    origin = subject.origin if subject is not None else None
    parts = [
        f'<article id="story-{esc(name)}">',
        f"<h2>{esc(title)}</h2>",
        *_tool_lines(name, state),
        f"<p><em>{esc(summary)}</em></p>" if summary else "",
        markdown(body, shift=2),
        _player(origin) if isinstance(origin, Process) else "",
        shape_table(subject, ws.revision) if subject else "",
        "</article>",
    ]
    label = f"{title} ({state_word(state)})"
    return "\n".join(part for part in parts if part), label


MAX_MAPS = 30


def _freshness_line(state: Absent | Current | Stale) -> str:
    if isinstance(state, Absent):
        return (
            "No pages in <code>docs/state</code> yet. <code>memory docs</code> writes these "
            "pages there."
        )
    if isinstance(state, Current):
        return "The pages in <code>docs/state</code> match these."
    return (
        f"{len(state.changed)} page(s) in <code>docs/state</code> differ from these: "
        f"{_code_list(state.changed)}. <code>memory docs --force</code> writes them again."
    )


def _opens(page: Page, shown: dict[str, Page]) -> str:
    links = [
        f'<a href="#map-{esc(child)}">{esc(shown[child].title)}</a>'
        for child in dict.fromkeys(page.diagram_links.values())
        if child in shown
    ]
    return f'<p class="tool">Opens: {", ".join(links)}</p>' if links else ""


def _maps(ws: Workspace) -> str:
    """The atlas pages, built from the code in memory, so they hold even when docs/state is old.
    Mermaid links do not work in this page, so an "Opens:" line under a diagram links on."""
    pages = build_atlas(ws.project, ws.inv)
    shown = {page.id: page for page in pages[:MAX_MAPS]}
    found = freshness(ws.root, pages)
    state = _freshness_line(found)
    parts = ['<h2 id="maps">Maps</h2>', f'<p class="tool">From the code, no model. {state}</p>']
    for page in shown.values():
        html_text = markdown(page.body, shift=2)
        end = html_text.find("</pre>", html_text.find('<pre class="mermaid">'))
        if end >= 0 and page.diagram_links:
            end += len("</pre>")
            html_text = html_text[:end] + "\n" + _opens(page, shown) + html_text[end:]
        parts.append(f'<section id="map-{esc(page.id)}">\n{html_text}\n</section>')
    if len(pages) > MAX_MAPS:
        where = ". <code>memory docs</code> writes them to" if isinstance(found, Absent) else " in"
        parts.append(f"<p>{len(pages) - MAX_MAPS} more pages{where} <code>docs/state</code>.</p>")
    return "\n".join(parts)


def _structure(ws: Workspace) -> str:
    line = shape_line(ws.shape)
    parts = ["<h2>Where things live</h2>"]
    if line:
        parts.append(f"<p>From the code, no model: {esc(line)}.</p>")
    parts.append('<p>The structure pages: <a href="#maps">Maps</a>.</p>')
    if ws.stories == "off":
        return "\n".join(parts)
    told = ws.told()
    worth = [s for s in ranked(list(ws.subjects.values())) if s.worth and s.key not in told]
    if worth:
        items = "".join(
            f"<li><code>{esc(s.id)}</code>: {esc(s.kind)} about <code>{esc(s.title)}</code></li>"
            for s in worth[:12]
        )
        parts.append(
            "<h3>Subjects worth a story</h3><p>An agent writes one with "
            f"<code>memory docs story ID</code>.</p><ul>{items}</ul>"
        )
    return "\n".join(parts)


NO_STORY = "<p>No story yet. An agent writes one with <code>memory docs story</code>.</p>"


def render(ws: Workspace) -> str:
    names = [name for name in sorted(ws.records) if read_story(ws.memdir, name) is not None]
    stories = [_story(ws, name) for name in names]
    nav = "".join(
        f'<li><a href="#story-{esc(name)}">{esc(label)}</a></li>'
        for name, (_, label) in zip(names, stories, strict=True)
    )
    script_hash = base64.b64encode(hashlib.sha256(_INIT.encode()).digest()).decode()
    policy = (
        "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; "
        f"script-src {MERMAID_URL} 'sha256-{script_hash}'; base-uri 'none'; "
        "form-action 'none'; object-src 'none'"
    )
    project = esc(ws.project.main_root.name)
    off = ws.stories == "off"
    maps = _maps(ws)
    intro = (
        "How this project behaves, in stories that agents wrote, and where things live. "
        "The words are an agent's. The lines in grey and the tables come from the tool."
    )
    body = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{project} docs</title><style>{_STYLE}</style></head><body><main>",
        f"<h1>{project}</h1><p>{esc(intro)}</p>",
        maps if off else "",
        f"<nav><h2>Stories</h2><ul>{nav}</ul></nav>" if stories else "",
        "" if stories or off else NO_STORY,
        *(html_text for html_text, _ in stories),
        _structure(ws),
        "" if off else maps,
        f'<script src="{MERMAID_URL}" integrity="{MERMAID_SRI}" crossorigin="anonymous"></script>',
        f"<script>{_INIT}</script>",
        "</main></body></html>",
    ]
    return "\n".join(part for part in body if part) + "\n"


def _can_open() -> bool:
    """A browser opens only at a terminal, and on Linux only with a display to show it on."""
    display = not sys.platform.startswith("linux") or any(
        os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY")
    )
    return (
        sys.stdout.isatty()
        and display
        and not os.environ.get("PYTEST_CURRENT_TEST")
        and not os.environ.get("CI")
    )


def run_open(project: Project, path: str | None) -> int:
    ws = _workspace(project, path)
    if isinstance(ws, int):
        return ws
    target = ws.memdir / DOCS / VIEW
    try:
        replace_file(ws.memdir, target, render(ws))
    except OSError as exc:
        return fail(str(exc))
    print(f"wrote {clean_path(target)}")
    if _can_open():
        import webbrowser

        webbrowser.open(target.as_uri())
    return 0
