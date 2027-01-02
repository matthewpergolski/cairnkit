"""The record format: field names, allowed values, and checks of one record."""

from __future__ import annotations

import re

from cairnkit.clock import is_time

KINDS = ("rule", "decision", "event", "trap", "preference", "lesson", "fact")
BASES = ("seen", "told", "guess")
STATUSES = ("active", "superseded", "expired", "wrong", "promoted")
SCOPES = ("long", "short")
RELS = ("related", "depends_on", "caused_by", "contradicts", "similar_to")
TYPES = ("fact", "change", "tombstone", "repair")
MAX_TEXT = 2000  # fact body, every kind except rule
RULE_MAX_TEXT = 400  # kind == rule; each rule loads in every session
MAX_SUMMARY = 200  # optional load line
MAX_ABOUT_WORDS = 8  # the agent's topic for a sentence of the owner
MAX_ABOUT = 80
MAX_FILES = 10  # repo paths beside the text, outside its limit
MAX_FILE_PATH = 200
ID_RE = re.compile(r"^f-\d{8}-[0-9a-f]{4}$")
SOURCE_RE = re.compile(r"^(default$|[a-z][a-z0-9_-]*:\S)")
# The check that fails when a rule is broken: githook:commit-msg, lint:ruff:T201, ci:<job>.
ENFORCED_RE = re.compile(r"^[a-z][a-z0-9_-]*:\S{1,120}$")
# Words, with no mark that could end a sentence, a quote or a bracket: a topic stands beside the
# owner's words, also in a question to the owner, so it can neither ask nor close its own mark.
ABOUT_RE = re.compile(r"[\w#/](?:[\w ,'&+#/-]|\.(?=\w))*")
_ANY_ID = re.compile(r"(?i)\bf-\d{8}-[0-9a-f]{4}")
TIP_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")

FACT_REQUIRED = (
    "id",
    "kind",
    "text",
    "area",
    "happened_at",
    "learned_at",
    "source",
    "basis",
    "status",
    "writer",
)


def _check_links(value: object, field: str) -> list[str]:
    if not isinstance(value, list):
        return [f"{field} must be a list"]
    errors = []
    for link in value:
        if not isinstance(link, dict) or set(link) != {"rel", "id"}:
            errors.append(f"{field}: each link must be {{rel, id}}")
        elif link["rel"] not in RELS:
            errors.append(f"{field}: rel {link['rel']!r} is not one of {', '.join(RELS)}")
    return errors


def _check_enforced(value: object) -> list[str]:
    if not isinstance(value, str) or not ENFORCED_RE.match(value):
        return [f"enforced_by {value!r} is not <type>:<value>, for example githook:commit-msg"]
    return []


def _check_tip(value: object) -> list[str]:
    if not isinstance(value, str) or not TIP_RE.match(value):
        return [f"branch_tip {value!r} is not a full commit hash"]
    return []


def _check_summary(value: object, kind: object) -> list[str]:
    if kind == "rule":
        return ["a rule has no summary"]
    if not isinstance(value, str) or not value or value != value.strip():
        return ["summary must be a non-empty string with no leading or trailing space"]
    if len(value) > MAX_SUMMARY:
        return [f"summary has {len(value)} characters; the limit is {MAX_SUMMARY}"]
    return []


def _check_about(value: object, rec: dict) -> list[str]:
    if rec.get("kind") == "rule":
        return ["a rule takes no about; write the rule in one full sentence"]
    if rec.get("basis") != "told":
        return ["about is only for basis 'told'; write what a note is about in its text"]
    if rec.get("summary"):
        return ["a fact has about or summary, not both"]
    if not isinstance(value, str) or not ABOUT_RE.fullmatch(value) or value != value.strip():
        return ["about must be a few plain words, with no quote, bracket or sentence mark"]
    if _ANY_ID.search(value):
        return ["about names no fact; use --supersedes or --link"]
    if len(value.split()) > MAX_ABOUT_WORDS or len(value) > MAX_ABOUT:
        return [f"about is a topic of at most {MAX_ABOUT_WORDS} words and {MAX_ABOUT} characters"]
    return []


def file_problem(path: object) -> str | None:
    """Why one entry of `files` is no clean repo path, or None."""
    if not isinstance(path, str) or not path:
        return "each path must be a non-empty string"
    if len(path) > MAX_FILE_PATH:
        return f"a path has {len(path)} characters; the limit is {MAX_FILE_PATH}"
    if path.startswith("/") or "\\" in path or any(p in ("", ".", "..") for p in path.split("/")):
        return f"{path!r} is not a path inside the repo, with / between its parts"
    # Files show only inside the data frame, never on a line of the owner's rules, so any
    # printable path counts (`app/[id]/page.tsx`, `docs/My Notes.md`). A comma splits the list.
    if "," in path or not path.isprintable():
        return f"{path!r} holds a comma or a character that does not print"
    return None


def _check_files(value: object) -> list[str]:
    if not isinstance(value, list) or not value:
        return ["files must be a non-empty list of repo paths"]
    if len(value) > MAX_FILES:
        return [f"files has {len(value)} paths; the limit is {MAX_FILES}"]
    if len(set(map(str, value))) != len(value):
        return ["files must name each path once"]
    return [f"files: {problem}" for problem in map(file_problem, value) if problem]


def _check_fact(rec: dict) -> list[str]:
    errors = [f"missing field {name!r}" for name in FACT_REQUIRED if name not in rec]
    if "id" in rec and not ID_RE.match(str(rec["id"])):
        errors.append(f"id {rec['id']!r} is not f-YYYYMMDD-xxxx")
    if rec.get("kind", "fact") not in KINDS:
        errors.append(f"kind {rec['kind']!r} is not one of {', '.join(KINDS)}")
    if rec.get("basis", "seen") not in BASES:
        errors.append(f"basis {rec['basis']!r} is not one of {', '.join(BASES)}")
    if rec.get("status", "active") != "active":
        errors.append("a new fact must have status 'active'; use a change record")
    if rec.get("scope", "long") not in SCOPES:
        errors.append(f"scope {rec['scope']!r} is not one of {', '.join(SCOPES)}")
    text = rec.get("text", "")
    limit = RULE_MAX_TEXT if rec.get("kind") == "rule" else MAX_TEXT
    if not isinstance(text, str) or not text.strip():
        errors.append("text must be a non-empty string")
    elif len(text) > limit:
        errors.append(f"text has {len(text)} characters; the limit is {limit}")
    if "summary" in rec:
        errors += _check_summary(rec.get("summary"), rec.get("kind"))
    if "about" in rec:
        errors += _check_about(rec["about"], rec)
    if "source" in rec and not SOURCE_RE.match(str(rec["source"])):
        errors.append(f"source {rec['source']!r} is not <kind>:<value> or default")
    for name in ("happened_at", "learned_at", "expires_at"):
        if name in rec and not is_time(rec[name]):
            errors.append(f"{name} {rec[name]!r} is not an ISO 8601 date or date-time")
    if "learned_at" in rec and is_time(rec["learned_at"]) and len(rec["learned_at"]) == 10:
        errors.append("learned_at needs a time with an offset")
    if "tags" in rec and not (
        isinstance(rec["tags"], list) and all(isinstance(t, str) for t in rec["tags"])
    ):
        errors.append("tags must be a list of strings")
    if "files" in rec:
        errors += _check_files(rec["files"])
    if "links" in rec:
        errors += _check_links(rec["links"], "links")
    if "enforced_by" in rec:
        errors += _check_enforced(rec["enforced_by"])
        if rec.get("kind") != "rule":
            errors.append("enforced_by is only for kind 'rule'")
    if "branch_tip" in rec:
        errors += _check_tip(rec["branch_tip"])
    if "author" in rec and not (isinstance(rec["author"], str) and rec["author"].strip()):
        errors.append("author must be a non-empty string, for example agent:claude")
    if "pinned" in rec and not isinstance(rec["pinned"], bool):
        errors.append("pinned must be true or false")
    if "confirmed" in rec and (rec["confirmed"] is not False or rec.get("basis") != "told"):
        errors.append("confirmed is only false, on a fact with basis 'told'")
    return errors


def stated(rec: dict) -> bool:
    """A person said it: basis `told`, and not an agent's claim that the owner's words did not
    confirm (`confirmed: false`)."""
    return rec.get("basis") == "told" and rec.get("confirmed") is not False


def _check_change(rec: dict) -> list[str]:
    errors = [f"missing field {n!r}" for n in ("id", "at", "writer") if n not in rec]
    if "at" in rec and not is_time(rec["at"]):
        errors.append(f"at {rec['at']!r} is not an ISO 8601 date-time")
    status = rec.get("status")
    if status is not None:
        if status not in STATUSES:
            errors.append(f"status {status!r} is not one of {', '.join(STATUSES)}")
        if not rec.get("reason"):
            errors.append("a status change needs a reason")
        if status == "superseded" and not rec.get("superseded_by"):
            errors.append("status 'superseded' needs superseded_by")
        if status == "promoted" and not rec.get("held_by"):
            errors.append("status 'promoted' needs held_by (the rules file that holds it)")
    if rec.get("scope") is not None and rec["scope"] not in SCOPES:
        errors.append(f"scope {rec['scope']!r} is not one of {', '.join(SCOPES)}")
    if "add_links" in rec:
        errors += _check_links(rec["add_links"], "add_links")
    if "remove_links" in rec:
        errors += _check_links(rec["remove_links"], "remove_links")
    if rec.get("enforced_by") is not None:  # null clears it
        errors += _check_enforced(rec["enforced_by"])
    if "branch_tip" in rec:
        errors += _check_tip(rec["branch_tip"])
    sets = ("status", "add_links", "remove_links", "scope", "enforced_by", "branch_tip")
    if not any(k in rec for k in sets):
        errors.append("a change must set status, scope, add_links, remove_links or enforced_by")
    if "text" in rec:
        errors.append("a change cannot set text; add a new fact with --supersedes")
    if "summary" in rec:
        errors.append("a change cannot set summary; add a new fact with --supersedes")
    return errors


def _check_tombstone(rec: dict) -> list[str]:
    errors = [f"missing field {n!r}" for n in ("id", "at", "reason") if n not in rec]
    extra = set(rec) - {"type", "id", "at", "reason", "writer"}
    if extra:
        errors.append(f"a tombstone holds no content; remove {', '.join(sorted(extra))}")
    return errors


def _check_repair(rec: dict) -> list[str]:
    errors = [f"missing field {n!r}" for n in ("file", "sha", "at", "writer") if n not in rec]
    if "at" in rec and not is_time(rec["at"]):
        errors.append(f"at {rec['at']!r} is not an ISO 8601 date-time")
    return errors


def validate_record(rec: object) -> list[str]:
    """Return the problems with one record. An empty list means it is well formed."""
    if not isinstance(rec, dict):
        return ["a record must be a JSON object"]
    kind = rec.get("type")
    if kind == "fact":
        return _check_fact(rec)
    if kind == "change":
        return _check_change(rec)
    if kind == "tombstone":
        return _check_tombstone(rec)
    if kind == "repair":
        return _check_repair(rec)
    return [f"type {kind!r} is not one of {', '.join(TYPES)}"]
