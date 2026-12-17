"""`memory docs story`, `memory docs save` and `memory docs --open`: behavior stories in the memory
folder, held to the code's shape by a fingerprint."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from cairnkit.cli import main
from cairnkit.docs_story import Current, Gap, Gone, Missing, Moved, Unreadable, Workspace
from cairnkit.docs_story_page import diagram
from cairnkit.paths import find_project

MODELS = """\
from django.db import models


class Party(models.Model):
    reply_to = models.CharField(max_length=254, null=True)
    reply_to_code = models.CharField(max_length=90, null=True)
    title = models.CharField(max_length=100)


class Guest(models.Model):
    party = models.ForeignKey(Party, on_delete=models.CASCADE)
    coming = models.BooleanField()
"""

HOST_EMAIL = """\
from dataclasses import dataclass

from .models import Party


@dataclass(frozen=True)
class NoAddress:
    pass


@dataclass(frozen=True)
class Waiting:
    pass


def state(party: Party) -> NoAddress | Waiting:
    return Waiting() if party.reply_to else NoAddress()


def ask(party: Party, address: str) -> None:
    Party.objects.filter(pk=party.pk).update(reply_to=address, reply_to_code="x")


def clear(party: Party) -> None:
    Party.objects.filter(pk=party.pk).update(reply_to=None, reply_to_code=None)


def stop(party: Party) -> None:
    Party.objects.filter(pk=party.pk).update(reply_to=None, reply_to_code=None)
"""

REPLIES = """\
from .models import Guest


class Refused(Exception):
    pass


def save(guest: Guest, coming: bool) -> None:
    if guest.party is None:
        raise Refused("no party")
    guest.coming = coming
    guest.save()
"""

API = """\
from ninja import NinjaAPI

from . import replies

api = NinjaAPI(auth=None)


@api.post("/reply", response={200: dict, 400: dict, 409: dict})
def reply(request):
    replies.save(request.auth, True)
"""

STATECHART = """\
---
id: address
title: The host's reply address
kind: statechart
status: implemented
summary: "The host can get reply emails at an address."
parent: null
sources:
  - backend/party/host_email.py
diagramLinks: {}
diagramDetails:
  - diagram: 0
    node: Waiting
    section: Waiting
  - diagram: 0
    edge:
      from: Waiting
      to: NoAddress
      label: the host removes it
    section: Removed
---

# The host's reply address

The host types an address. It waits for a yes.

```mermaid
stateDiagram-v2
    [*] --> NoAddress
    NoAddress --> Waiting: the host saves an address
    Waiting --> NoAddress: the host removes it
    Waiting --> NoAddress: the owner says no
```

## Waiting

Code: `host_email.ask`.

## Removed

Code: `host_email.clear`.

## Not shown

- `host_email.stop`: the owner's own page; the same as a removal.
"""

FLOW = """\
---
id: guest-reply
title: A guest replies
kind: flow
status: implemented
summary: "A guest sends a reply."
parent: null
sources: []
diagramLinks: {}
---

# A guest replies

```mermaid
flowchart TD
    Form[Guest taps Send] --> Check{Still good?}
    Check -->|no| Refused[Refused]
    Check -->|yes| Saved[Reply saved]
```

Code: `replies.save`, `200`, `400`, `409`.
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def plant(repo: Path) -> None:
    backend = repo / "backend"
    write(backend / "manage.py", "import os\n")
    write(backend / "config" / "__init__.py", "")
    write(
        backend / "config" / "urls.py",
        "from django.urls import path\n\nfrom party.api import api\n\n"
        'urlpatterns = [path("api/", api.urls)]\n',
    )
    write(backend / "party" / "__init__.py", "")
    write(backend / "party" / "models.py", MODELS)
    write(backend / "party" / "host_email.py", HOST_EMAIL)
    write(backend / "party" / "replies.py", REPLIES)
    write(backend / "party" / "api.py", API)


@pytest.fixture
def party(mem: Path, repo: Path) -> Path:
    plant(repo)
    return mem


def workspace(repo: Path, mem: Path) -> Workspace:
    return Workspace.open(find_project(repo), str(mem))


def story(mem: Path, name: str, text: str) -> Path:
    path = mem / "docs" / "stories" / f"{name}.md"
    write(path, text)
    return path


def save(name: str, subject: str | None = None) -> int:
    return main(["docs", "save", name, *(["--subject", subject] if subject else [])])


def test_story_lists_the_subjects_ranked(party: Path, repo: Path, capsys):
    assert main(["docs", "story", "--all"]) == 0
    out = capsys.readouterr().out
    assert "party-reply-to  statechart  Party.reply_to*  (3 write sites)" in out
    assert "post-api-reply  flow  POST /api/reply" in out
    assert "host-email-state  statechart  host_email.state()" in out
    assert out.index("party-reply-to") < out.index("guest-coming"), "3 writers rank first"


def test_story_prints_the_shape_with_lines_and_a_brief(party: Path, repo: Path, capsys):
    assert main(["docs", "story", "address", "--subject", "party-reply-to"]) == 0
    out = capsys.readouterr().out
    assert "Write: party.host_email.ask sets reply_to=set, reply_to_code='x'" in out
    assert "(backend/party/host_email.py:21)" in out
    assert "write site `host_email.stop`" in out
    assert "kind: statechart" in out
    assert "Not shown" in out and "Simplified Technical English" in out
    assert str(party / "docs" / "stories" / "address.md") in out
    assert "memory docs save address --subject party-reply-to" in out
    assert "\n  ```mermaid card=lifecycle\n" in out and "uncertain" in out
    assert not (party / "docs" / "index.json").exists(), "story only reads"
    assert main(["docs", "story", "post-api-reply"]) == 0
    assert "\n  ```mermaid card=map\n" in capsys.readouterr().out


def test_story_brief_names_the_glossary_when_the_project_has_one(party, repo, capsys):
    write(repo / "GLOSSARY.md", "# Words\n")
    main(["docs", "story", "party-reply-to"])
    assert "Use the words of GLOSSARY.md" in capsys.readouterr().out


def test_save_writes_index_json_and_leaves_the_story_as_it_is(party, repo, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDECODE", "1")
    path = story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == STATECHART, "the tool never writes a story"
    data = json.loads((party / "docs" / "index.json").read_text())
    record = data["stories"]["address"]
    assert record["key"] == "group party.models.Party.reply_to"
    assert record["kind"] == "statechart"
    assert record["written"]["by"] == "agent:claude"
    assert re.fullmatch(r"[0-9a-f]{40}", record["written"]["commit"])
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", record["written"]["fingerprint"])
    assert record["cited"] == ["host_email.ask", "host_email.clear", "host_email.stop"]
    assert isinstance(workspace(repo, party).freshness("address"), Current)
    assert save("address") == 0, "a saved name keeps its subject"


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (
            (
                "## Not shown\n\n- `host_email.stop`: the owner's own page; "
                "the same as a removal.\n",
                "",
            ),
            "not cited: write site `host_email.stop`",
        ),
        (
            ("status: implemented\n", "status: implemented\nowner: me\n"),
            "`owner` is not a Nessa field",
        ),
        (("It waits for a yes.", "It waits — for a yes."), "a long dash"),
        (("    node: Waiting\n", "    node: Pending\n"), "the diagram has no node 'Pending'"),
        (
            ("      label: the host removes it\n", "      label: removed\n"),
            "the diagram has no edge Waiting --> NoAddress with the label 'removed'",
        ),
        (("    section: Removed\n", "    section: Gone away\n"), "the heading 'Gone away'"),
        (("the owner's own page; the same as a removal.", ""), "has no reason"),
        (
            ("Code: `host_email.clear`.", "Code: `host_email.clear`, `host_email.nowhere`."),
            "`host_email.nowhere` names nothing",
        ),
        (("kind: statechart", "kind: flow"), "`kind` must be `statechart`"),
        (
            ('summary: "The host can get reply emails at an address."', "summary: The host: x"),
            "put a value with a colon in quotes",
        ),
        (("```mermaid", "```mermaid\nstateDiagram-v2\n```\n\n```mermaid"), "2 Mermaid blocks"),
        (("```mermaid", "```mermaid card=lifecycel"), "names card `lifecycel`"),
        (("```mermaid", "```mermaid card=handoff"), "is for a `sequenceDiagram`"),
    ],
)
def test_save_refuses_a_page_with_a_gap(party: Path, repo: Path, capsys, change, said):
    story(party, "address", STATECHART.replace(*change))
    assert save("address", "party-reply-to") == 1
    assert said in capsys.readouterr().err
    assert not (party / "docs" / "index.json").exists()


def test_save_refuses_a_missing_story_file_and_an_unknown_subject(party, repo, capsys):
    assert save("address", "party-reply-to") == 1
    assert "no story file" in capsys.readouterr().err
    story(party, "address", STATECHART)
    assert save("address") == 1
    assert "no subject or saved story named address" in capsys.readouterr().err


def test_a_bare_name_cites_a_write_site_only_when_one_need_ends_with_it(party, repo, capsys):
    story(party, "address", STATECHART.replace("- `host_email.stop`", "- `stop`"))
    assert save("address", "party-reply-to") == 0, "only host_email.stop ends with stop"
    write(
        repo / "backend" / "party" / "cleanup.py",
        "from .models import Party\n\n\ndef stop() -> None:\n"
        "    Party.objects.update(reply_to=None)\n",
    )
    assert save("address") == 1
    err = capsys.readouterr().err
    assert "not cited: write site `host_email.stop`" in err
    assert "not cited: write site `cleanup.stop`" in err
    story(
        party,
        "address",
        STATECHART.replace("- `host_email.stop`", "- `host_email.stop`, `cleanup.stop`"),
    )
    assert save("address") == 0, capsys.readouterr().err


def test_a_line_move_a_comment_or_a_format_change_keeps_the_fingerprint(party: Path, repo: Path):
    before = {s.id: s.fingerprint for s in workspace(repo, party).subjects.values()}
    moved = "# A comment.\n\n\n" + HOST_EMAIL.replace(
        "def clear(party: Party) -> None:\n",
        "def clear(party: Party) -> None:  # why\n    # It forgets the address.\n",
    )
    moved = moved.replace(
        'update(reply_to=address, reply_to_code="x")',
        "update(\n        reply_to=address,\n        reply_to_code='x',\n    )",
    )
    write(repo / "backend" / "party" / "host_email.py", moved)
    reformatted = REPLIES.replace(
        'raise Refused("no party")', "raise Refused(\n            'no party'\n        )"
    )
    write(repo / "backend" / "party" / "replies.py", "\n\n" + reformatted)
    after = {s.id: s.fingerprint for s in workspace(repo, party).subjects.values()}
    assert after == before


def test_a_new_writer_moves_the_story_and_names_it(party: Path, repo: Path, capsys):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    write(
        repo / "backend" / "party" / "cleanup.py",
        "from .models import Party\n\n\ndef forget() -> None:\n"
        "    Party.objects.update(reply_to=None)\n",
    )
    state = workspace(repo, party).freshness("address")
    assert isinstance(state, Moved)
    assert state.added == ("party.cleanup.forget writes party.models.Party(reply_to=None)",)
    assert [need.name for need in state.gaps] == ["party.cleanup.forget"]
    assert save("address") == 1
    assert "not cited: write site `cleanup.forget`" in capsys.readouterr().err
    main(["docs", "story", "address"])
    out = capsys.readouterr().out
    assert "State: Moved with a gap" in out
    assert "+ party.cleanup.forget writes party.models.Party(reply_to=None)" in out


def test_a_variable_write_moves_no_story(party: Path, repo: Path):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    write(
        repo / "backend" / "party" / "bulk.py",
        'from .models import Party\n\nFIELDS = ("reply_to",)\n\n\n'
        "def wipe(changed: dict) -> None:\n    Party.objects.filter(pk=1).update(**changed)\n",
    )
    assert isinstance(workspace(repo, party).freshness("address"), Current)
    assert main(["docs", "--force"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    row = next(line for line in page.splitlines() if line.startswith("| `reply_to"))
    assert row.endswith("maybe through a variable: `backend/party/bulk.py` |")


def test_a_deep_change_moves_a_flow(party: Path, repo: Path):
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    write(
        repo / "backend" / "party" / "replies.py",
        REPLIES.replace("    guest.save()\n", "    guest.save()\n    raise Refused(409)\n"),
    )
    state = workspace(repo, party).freshness("guest-reply")
    assert isinstance(state, Moved)
    assert "party.replies.save raises party.replies.Refused 409" in state.added


def test_a_new_name_for_a_local_exception_keeps_the_fingerprint(party: Path, repo: Path):
    def fingerprint(source: str) -> str:
        write(repo / "backend" / "party" / "replies.py", source)
        return workspace(repo, party).subjects["post-api-reply"].fingerprint

    direct = fingerprint(REPLIES)
    local = REPLIES.replace(
        'raise Refused("no party")', 'err = Refused("no party")\n        raise err'
    )
    assert fingerprint(local) == direct
    assert fingerprint(local.replace("err", "problem")) == direct
    caught = REPLIES.replace(
        '        raise Refused("no party")\n',
        "        try:\n            pass\n        except Refused as err:\n            raise err\n",
    )
    assert fingerprint(caught) == fingerprint(caught.replace("err", "problem"))
    assert fingerprint(caught) != fingerprint(caught.replace("except Refused", "except KeyError"))
    builtin = REPLIES.replace('raise Refused("no party")', "raise ValueError")
    write(repo / "backend" / "party" / "replies.py", builtin)
    items = workspace(repo, party).subjects["post-api-reply"].items
    assert "party.replies.save raises ValueError" in items, "a builtin is no local"


def test_an_edit_that_drops_a_citation_is_a_gap(party: Path, repo: Path):
    path = story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    path.write_text(STATECHART.replace("Code: `host_email.clear`.", ""), encoding="utf-8")
    state = workspace(repo, party).freshness("address")
    assert isinstance(state, Gap)
    assert [need.name for need in state.gaps] == ["party.host_email.clear"]


def test_a_subject_that_leaves_the_code_is_gone(party: Path, repo: Path, capsys):
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    write(repo / "backend" / "party" / "api.py", API.replace('"/reply"', '"/answer"'))
    assert isinstance(workspace(repo, party).freshness("guest-reply"), Gone)
    assert save("guest-reply") == 1
    assert "memory docs forget guest-reply" in capsys.readouterr().err


def test_a_model_with_the_same_name_elsewhere_keeps_the_story(party: Path, repo: Path):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    write(repo / "backend" / "shop" / "__init__.py", "")
    write(
        repo / "backend" / "shop" / "models.py",
        "from django.db import models\n\n\nclass Party(models.Model):\n"
        "    open = models.BooleanField()\n",
    )
    ws = workspace(repo, party)
    assert "party-reply-to" not in ws.subjects, "the short id changed"
    assert isinstance(ws.freshness("address"), Current)
    assert save("address") == 0


def test_a_module_with_the_same_name_elsewhere_keeps_a_state_function_story(party, repo, capsys):
    text = STATECHART.replace("id: address", "id: states") + (
        "\nCode: `host_email.NoAddress`, `host_email.Waiting`.\n"
    )
    story(party, "states", text)
    assert save("states", "host-email-state") == 0, capsys.readouterr().err
    write(repo / "backend" / "other" / "__init__.py", "")
    write(repo / "backend" / "other" / "host_email.py", HOST_EMAIL)
    ws = workspace(repo, party)
    assert "host-email-state" not in ws.subjects, "the short id changed"
    assert isinstance(ws.freshness("states"), Current)


def test_a_route_story_keeps_its_route_when_the_short_ids_shift(party: Path, repo: Path):
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    write(
        repo / "backend" / "party" / "api.py",
        API + '\n\n@api.post("/reply")\ndef reply_again(request):\n    raise ValueError\n',
    )
    ws = workspace(repo, party)
    assert "post-api-reply" not in ws.subjects, "two routes share the short id now"
    state = ws.freshness("guest-reply")
    assert isinstance(state, Current), state


def test_a_renamed_handler_keeps_its_story_and_moves_it(party: Path, repo: Path):
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    write(repo / "backend" / "party" / "api.py", API.replace("def reply(", "def answer("))
    state = workspace(repo, party).freshness("guest-reply")
    assert isinstance(state, Moved)
    assert "party.api.answer calls party.replies.save" in state.added


def test_a_save_on_a_broken_index_keeps_a_copy_and_the_records_it_can_read(party, repo, capsys):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    story(party, "guest-reply", FLOW)
    index = party / "docs" / "index.json"
    broken = index.read_text()[:-5]
    index.write_text(broken)
    assert main(["docs", "story"]) == 0
    out = capsys.readouterr().out
    assert "cannot be read" in out and "moves it aside" in out
    assert "Story files with no saved record (2): address, guest-reply" in out
    assert "--subject ID" in out
    assert save("guest-reply", "post-api-reply") == 0
    assert "moved it to" in capsys.readouterr().err
    [aside] = (party / "docs").glob("index.json.bad-*")
    assert aside.read_text() == broken
    assert sorted(json.loads(index.read_text())["stories"]) == ["guest-reply"]
    assert main(["docs", "story"]) == 0
    assert "Story files with no saved record (1): address" in capsys.readouterr().out


def test_a_save_keeps_a_copy_of_a_record_it_cannot_read(party: Path, repo: Path, capsys):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    index = party / "docs" / "index.json"
    data = json.loads(index.read_text())
    data["stories"]["odd"] = {"key": 3}
    index.write_text(json.dumps(data))
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    assert "1 record in" in capsys.readouterr().err
    assert sorted(json.loads(index.read_text())["stories"]) == ["address", "guest-reply"]
    [aside] = (party / "docs").glob("index.json.bad-*")
    assert "odd" in json.loads(aside.read_text())["stories"]


@pytest.mark.parametrize(
    "nested",
    ["[" * 100_000 + "]" * 100_000, '{"stories": {"\udcff": 1}}'],
    ids=["deep", "not-utf8"],
)
def test_an_index_nested_too_deep_or_not_utf8_is_a_note(party, repo, capsys, nested):
    (party / "docs").mkdir()
    (party / "docs" / "index.json").write_text(nested, errors="surrogateescape")
    assert main(["docs", "story"]) == 0
    assert "index.json cannot be read" in capsys.readouterr().out


def test_no_write_goes_through_a_link_in_the_docs_folder(party, repo, tmp_path, capsys):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me\n")
    docs = party / "docs"
    docs.mkdir()
    (docs / "view.html").symlink_to(outside)
    assert main(["docs", "--open"]) == 1
    assert "is a link" in capsys.readouterr().err
    (docs / ".index.lock").symlink_to(outside)
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 1
    assert "Nothing was saved" in capsys.readouterr().err
    (docs / ".index.lock").unlink()
    (docs / "index.json").symlink_to(outside)
    assert save("address", "party-reply-to") == 0
    assert outside.read_text() == "keep me\n"
    assert not (docs / "index.json").is_symlink()
    assert [p.is_symlink() for p in docs.glob("index.json.bad-*")] == [True]


def test_an_empty_story_file_is_unreadable_not_current(party: Path, repo: Path, capsys):
    path = story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    path.write_text("")
    assert isinstance(workspace(repo, party).freshness("address"), Unreadable)
    assert main(["docs", "story"]) == 0
    assert "address  statechart  Party.reply_to*  Unreadable" in capsys.readouterr().out


def test_a_deleted_story_file_is_missing_and_forget_drops_its_record(party, repo, capsys):
    path = story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    path.unlink()
    assert isinstance(workspace(repo, party).freshness("address"), Missing)
    assert main(["docs", "story"]) == 0
    out = capsys.readouterr().out
    assert "Missing (no story file)" in out and "memory docs forget address" in out
    assert out.count("party-reply-to") == 1, "the subject is worth a story again"
    assert main(["docs", "forget", "address"]) == 0
    assert json.loads((party / "docs" / "index.json").read_text())["stories"] == {}
    assert main(["docs", "forget", "address"]) == 1


def test_view_escapes_story_and_repo_text(party: Path, repo: Path, capsys):
    hostile = (
        STATECHART.replace(
            "title: The host's reply address",
            'title: "<img src=x onerror=alert(1)>"',
        )
        .replace(
            "It waits for a yes.",
            "It waits <script>alert(2)</script> [x](javascript:alert(3)) for a yes.",
        )
        .replace(
            "    Waiting --> NoAddress: the owner says no",
            "    Waiting --> NoAddress: </pre><script>alert(4)</script>",
        )
    )
    story(party, "address", hostile)
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err
    assert main(["docs", "--open"]) == 0
    page = (party / "docs" / "view.html").read_text(encoding="utf-8")
    assert "<script>alert" not in page
    assert "<img" not in page
    assert 'href="javascript' not in page
    assert page.count("<script") == 2, "only Mermaid and its start"
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in page
    assert 'integrity="sha384-' in page and "mermaid@12.2.0" in page
    assert "Content-Security-Policy" in page
    assert "An agent wrote this at <code>" in page
    assert "It does not check the words." in page
    assert "From the code, no model, at <code>" in page
    assert "wrote " in capsys.readouterr().out


def test_view_says_what_moved(party: Path, repo: Path):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    write(
        repo / "backend" / "party" / "cleanup.py",
        "from .models import Party\n\n\ndef forget() -> None:\n"
        "    Party.objects.update(reply_to=None)\n",
    )
    assert main(["docs", "--open"]) == 0
    page = (party / "docs" / "view.html").read_text(encoding="utf-8")
    assert (
        "Out of date. Since this was written, the code added <code>cleanup.forget</code>, which "
        "clears <code>reply_to</code> of <code>Party</code>. <code>memory docs story address"
        "</code> lists each change"
    ) in page
    assert "does not cite: <code>cleanup.forget</code>" in page


def test_view_says_what_matters_first_and_counts_the_other_changes(party: Path, repo: Path):
    story(party, "guest-reply", FLOW)
    assert save("guest-reply", "post-api-reply") == 0
    write(
        repo / "backend" / "party" / "replies.py",
        REPLIES.replace("    guest.save()\n", "    guest.save()\n    raise Refused(409)\n"),
    )
    assert main(["docs", "--open"]) == 0
    page = (party / "docs" / "view.html").read_text(encoding="utf-8")
    assert "Since this was written, there is 1 change in the functions it reaches." in page
    write(repo / "backend" / "party" / "api.py", API.replace("409: dict", "409: dict, 403: dict"))
    assert main(["docs", "--open"]) == 0
    page = (party / "docs" / "view.html").read_text(encoding="utf-8")
    assert (
        "Out of date. Since this was written, it can now answer HTTP 403. And 1 other change in "
        "the functions it reaches."
    ) in page
    assert "save raises" not in page, "the full list is in `memory docs story NAME`"


def test_view_pins_its_scripts_and_follows_the_color_scheme(party: Path, repo: Path):
    import base64
    import hashlib

    from cairnkit.docs_view import MERMAID_URL

    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    assert main(["docs", "--open"]) == 0
    page = (party / "docs" / "view.html").read_text(encoding="utf-8")
    policy = re.search(r'Content-Security-Policy" content="([^"]*)"', page).group(1)
    inline = re.search(r"<script>(.*?)</script>", page, re.DOTALL).group(1)
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    assert f"script-src {MERMAID_URL} 'sha256-{digest}';" in policy
    for rule in ("base-uri 'none'", "form-action 'none'", "object-src 'none'"):
        assert rule in policy
    assert "prefers-color-scheme: dark" in inline and "--scheme" in inline


@pytest.mark.parametrize(
    ("platform", "env", "opens"),
    [
        ("linux", {}, False),
        ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, True),
        ("linux", {"DISPLAY": ":0"}, True),
        ("darwin", {}, True),
    ],
)
def test_view_opens_a_browser_only_where_one_can_show(monkeypatch, platform, env, opens):
    from cairnkit import docs_view

    for name in ("DISPLAY", "WAYLAND_DISPLAY", "PYTEST_CURRENT_TEST", "CI"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(docs_view.sys, "platform", platform)
    monkeypatch.setattr(docs_view.sys.stdout, "isatty", lambda: True)
    assert docs_view._can_open() is opens


def test_an_old_note_in_docs_is_a_stray_and_what_the_tool_writes_there_is_not(party, repo, capsys):
    from cairnkit.migrate_refs import stray_files

    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    (party / "docs" / "index.json").write_text("{")
    assert save("address", "party-reply-to") == 0, "a broken index moves aside"
    assert main(["docs", "--open"]) == 0
    write(party / "docs" / "api.md", "# The old API note\n")
    assert stray_files(party) == ["docs/api.md"]
    capsys.readouterr()
    assert main(["migrate", "--preset", "none"]) == 0
    out = capsys.readouterr().out
    assert "docs/api.md" in out
    assert "stories" not in out and "index.json" not in out and "view.html" not in out
    assert main(["load"]) == 0
    assert "outside notes/" in capsys.readouterr().out


def test_docs_flags_do_not_mix_with_a_story_command(party: Path, repo: Path, capsys):
    assert main(["docs", "--open", "--check"]) == 1
    assert main(["docs", "--force", "story"]) == 1
    assert "takes no atlas flag" in capsys.readouterr().err


def test_diagram_reads_nodes_and_labeled_edges():
    flow = diagram(
        "flowchart TD\n    A[Start: one] --> B{Ok?}\n    B -->|no| C(Stop)\n"
        "    B -- yes --> D & E\n    class C refused\n"
    )
    assert flow.nodes == {"A", "B", "C", "D", "E"}
    assert ("B", "C", "no") in flow.edges and ("B", "D", "yes") in flow.edges
    chart = diagram(
        "stateDiagram-v2\n    [*] --> Idle\n    state Busy {\n        Run --> Wait: tick\n    }\n"
        "    Busy --> Idle: done [ok]\n"
    )
    assert chart.nodes == {"Idle", "Busy", "Run", "Wait"}
    assert ("Busy", "Idle", "done [ok]") in chart.edges


def test_diagram_reads_compact_classed_and_quoted_mermaid():
    flow = diagram(
        "---\ntitle: A guest replies\n---\nflowchart TD\n"
        "    A-->B\n    C-.->D\n    E==>F\n    G~~~H\n"
        "    I:::red --> J\n    K[Start]:::red -->|go| L\n"
        "    endpoint[API] --> directions\n"
        '    M["a ] b"] --> N\n'
        "    O-- text -->P\n"
        "    subgraph Box [The box]\n        Q --> R\n    end\n"
        "    end-state --> S\n    class-a --> T\n    style-x --> U\n    click-me-->V\n"
        "    class S,T red\n    style U fill:#fff\n"
    )
    assert flow.kind == "flowchart"
    assert set(flow.edges) == {
        ("A", "B", ""),
        ("C", "D", ""),
        ("E", "F", ""),
        ("G", "H", ""),
        ("I", "J", ""),
        ("K", "L", "go"),
        ("endpoint", "directions", ""),
        ("M", "N", ""),
        ("O", "P", "text"),
        ("Q", "R", ""),
        ("end-state", "S", ""),
        ("class-a", "T", ""),
        ("style-x", "U", ""),
        ("click-me", "V", ""),
    }
    assert "Box" in flow.nodes and "red" not in flow.nodes
    chart = diagram(
        "stateDiagram-v2\n    directionSet --> Idle\n    endless-->Busy: go\n"
        "    Idle:::cold --> Busy\n    note right of Busy\n        Ghost --> Busy\n    end note\n"
        "    note left of Idle : a note\n    class-a --> Idle\n"
    )
    assert chart.nodes == {"directionSet", "Idle", "endless", "Busy", "class-a"}
    assert chart.edges == {
        ("directionSet", "Idle", ""),
        ("endless", "Busy", "go"),
        ("Idle", "Busy", ""),
        ("class-a", "Idle", ""),
    }


EDGE_DETAIL = """\
diagramDetails:
  - diagram: 0
    node: Saved
    section: A guest replies
  - diagram: 0
    edge:
      from: Form
      to: Check
      label:
    section: A guest replies
"""


def test_save_takes_a_page_with_compact_mermaid_and_an_empty_label(party, repo, capsys):
    page = FLOW.replace("diagramLinks: {}\n", "diagramLinks: {}\n" + EDGE_DETAIL).replace(
        "    Check -->|yes| Saved[Reply saved]\n", "    Check-->Saved:::ok\n"
    )
    story(party, "guest-reply", page)
    assert save("guest-reply", "post-api-reply") == 0, capsys.readouterr().err


def test_save_notes_a_class_that_is_no_role(party: Path, repo: Path, capsys):
    page = STATECHART.replace(
        "    Waiting --> NoAddress: the owner says no\n",
        "    Waiting --> NoAddress: the owner says no\n    class Waiting pending\n",
    )
    story(party, "address", page)
    assert save("address", "party-reply-to") == 0
    assert "note: class `pending` is no state role" in capsys.readouterr().err


def test_save_refuses_a_card_that_is_a_field_of_a_project_card(party: Path, repo: Path, capsys):
    write(
        repo / "docs" / "state" / "nessa-docs.yaml",
        "version: 1\ncards:\n  phases:\n    look: lifecycle\n",
    )
    story(party, "address", STATECHART.replace("```mermaid", "```mermaid card=look"))
    assert save("address", "party-reply-to") == 1
    assert "names card `look`" in capsys.readouterr().err


def test_save_takes_roles_a_classdef_and_a_card(party: Path, repo: Path, capsys):
    # A guard: it passes before and after the card check and the class note.
    page = STATECHART.replace("```mermaid", '```mermaid card=lifecycle title="Address"').replace(
        "    Waiting --> NoAddress: the owner says no\n",
        "    Waiting --> NoAddress: the owner says no\n    class NoAddress start\n"
        "    Waiting:::waiting\n    classDef hot,cold fill:#f00\n    class Waiting cold\n",
    )
    story(party, "address", page)
    assert save("address", "party-reply-to") == 0
    assert "note:" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("config", "fence"),
    [
        ("version: 1\ncards: { phases: { look: lifecycle, label: Phases } }\n", "card=phases"),
        ("version: 1\ncards:\n  handoff: { look: lifecycle }\n", "card=handoff"),
        ("version: 1\ncards:   # mine\n  phases:\n    look: lifecycle\n", "card=phases"),
        ('version: 1\n"cards":\n  phases:\n    look: lifecycle\n', "card=phases"),
        ("version: 1\n'cards':\n  phases:\n    look: lifecycle\n", "card=phases"),
        ('{"version": 1, "cards": {"phases": {"look": "lifecycle"}}}\n', "card=phases"),
        (None, 'card=""'),
        (None, "card=handoff card=lifecycle"),
    ],
)
def test_save_takes_what_nessa_takes(party: Path, repo: Path, capsys, config, fence):
    # A guard: Nessa takes each of these cards, so save must too.
    if config:
        write(repo / "docs" / "state" / "nessa-docs.yaml", config)
    story(party, "address", STATECHART.replace("```mermaid", f"```mermaid {fence}"))
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err


def test_save_help_names_the_card_check_and_the_class_note_as_the_readme_does(capsys):
    with pytest.raises(SystemExit):
        main(["docs", "save", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text("utf-8").split())
    for words in (
        "a `card=` on its fence that Nessa knows and that fits the chart",
        "It notes, and does not refuse, a class that is no state role and no classDef",
    ):
        assert words in out and words in readme


def test_a_label_with_three_colons_is_no_class(party: Path, repo: Path, capsys):
    # A guard: `:::` inside a label tags no node.
    story(party, "guest-reply", FLOW.replace("Saved[Reply saved]", 'Saved["a:::b"]'))
    assert save("guest-reply", "post-api-reply") == 0
    assert "note:" not in capsys.readouterr().err


DEEP = "sources:\n" + "".join(" " * n + "-\n" for n in range(2, 6000, 2))


@pytest.mark.parametrize(
    ("name", "change", "said"),
    [
        ("123", ("id: guest-reply", "id: 123"), 'quote it: id: "123"'),
        ("guest-reply", ("sources: []\n", DEEP), "nests too deep"),
    ],
    ids=["number-id", "deep"],
)
def test_save_says_what_to_fix_in_odd_front_matter(party, repo, capsys, name, change, said):
    story(party, name, FLOW.replace(*change))
    assert save(name, "post-api-reply") == 1
    assert said in capsys.readouterr().err


def test_front_matter_keeps_a_comma_inside_quotes():
    from cairnkit.docs_story_page import front_matter

    front, _ = front_matter("---\nx: [\"a, b\", c, 'it''s, so', it's]\ny: {k: \"1, 2\"}\n---\n")
    assert front == {"x": ["a, b", "c", "it's, so", "it's"], "y": {"k": "1, 2"}}


def view(mem: Path) -> str:
    assert main(["docs", "--open"]) == 0
    return (mem / "docs" / "view.html").read_text(encoding="utf-8")


def test_view_draws_each_map_and_each_opens_link_lands(mem: Path, repo: Path):
    from conftest import plant_cairnkit

    plant_cairnkit(repo)
    page = view(mem)
    sections = re.findall(r'<section id="map-([\w-]+)">(.*?)</section>', page, re.DOTALL)
    ids = [name for name, _ in sections]
    assert ids[:4] == ["cairnkit", "agent-session", "fact-lifecycle", "card-lifecycle"]
    assert "architecture" in ids and "area-core" in ids
    for name, body in sections:
        assert body.count('<pre class="mermaid">') == (0 if name.startswith("area-") else 1)
    opens = re.findall(r'<p class="tool">Opens: (.*?)</p>', page)
    assert len(opens) == 2, "the root and the architecture page"
    targets = re.findall(r'href="#map-([\w-]+)"', page)
    assert {"agent-session", "area-core"} <= set(targets)
    assert set(targets) <= set(ids)
    assert '<a href="#maps">Maps</a>' in page
    assert "No pages in <code>docs/state</code> yet." in page


def test_view_says_whether_docs_state_matches_the_maps(mem: Path, repo: Path):
    from conftest import SCHEMA, plant_cairnkit

    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    assert "The pages in <code>docs/state</code> match these." in view(mem)
    plant_cairnkit(repo, schema=SCHEMA.replace('"promoted"', '"promoted", "held"'))
    page = view(mem)
    assert "<code>docs/state/fact-lifecycle.md</code>. <code>memory docs --force</code>" in page
    assert "state &quot;held&quot; as s_held" in page, "the maps come from the code, not docs/state"


def test_view_says_where_the_maps_it_leaves_out_are(mem: Path, repo: Path, monkeypatch):
    from conftest import plant_cairnkit

    from cairnkit import docs_view

    monkeypatch.setattr(docs_view, "MAX_MAPS", 2)
    plant_cairnkit(repo)
    assert "more pages. <code>memory docs</code> writes them to <code>docs/state</code>." in view(
        mem
    )
    assert main(["docs", "--force"]) == 0
    assert "more pages in <code>docs/state</code>." in view(mem)


def test_view_with_stories_off_puts_maps_first_and_keeps_saved_stories(party: Path, repo: Path):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    (party / "config.toml").write_text('docs_stories = "off"\n', encoding="utf-8")
    page = view(party)
    assert page.index('<h2 id="maps">') < page.index('<article id="story-address">')
    assert "Subjects worth a story" not in page
    assert "No story yet" not in page
    (party / "docs" / "stories" / "address.md").unlink()
    page = view(party)
    assert "No story yet" not in page and '<h2 id="maps">' in page


def test_view_lists_the_files_once(party: Path, repo: Path, monkeypatch):
    from cairnkit import docs_inventory

    calls = []
    real = docs_inventory.inventory
    monkeypatch.setattr(docs_inventory, "inventory", lambda root: calls.append(root) or real(root))
    assert "Subjects worth a story" in view(party)
    assert len(calls) == 1


def _yaml(value: str) -> str:
    if any(char in value for char in ":#<>") or value[:1] in "\"'[]{}&*!|>@`":
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _step(step: dict) -> str:
    lines = [
        f"  - id: {step['id']}",
        f"    title: {_yaml(step['title'])}",
        f"    source: {_yaml(step['source'])}",
        f"    text: {_yaml(step['text'])}",
    ]
    if "actor" in step:
        lines.append(f"    actor: {_yaml(step['actor'])}")
    return "\n".join(lines)


def process_text(
    name: str, sources: list[str], scenarios: list[dict], mermaid: str | None = None
) -> str:
    chart = "flowchart TD\n  A --> B" if mermaid is None else mermaid
    listed = "\n".join(f"  - {path}" for path in sources)
    codes = "\n".join(f"Code: `{path}`." for path in sources)
    fences = "\n\n".join(
        "```scenario\n"
        f"id: {item['id']}\n"
        f"title: {_yaml(item['title'])}\n"
        "steps:\n" + "\n".join(_step(step) for step in item["steps"]) + "\n```"
        for item in scenarios
    )
    return (
        "---\n"
        f"id: {name}\n"
        f"title: {name}\n"
        "kind: process\n"
        "status: implemented\n"
        "summary: The files hold the steps.\n"
        "parent: null\n"
        "sources:\n"
        f"{listed}\n"
        "diagramLinks: {}\n"
        "---\n\n"
        f"# {name}\n\n"
        "The files hold the steps.\n\n"
        f"{codes}\n\n"
        f"{fences}\n\n"
        "```mermaid\n"
        f"{chart}\n"
        "```\n"
    )


def _two_walks(sources: list[str]) -> list[dict]:
    first, second = sources[0], sources[-1]
    return [
        {
            "id": "one",
            "title": "First walk",
            "steps": [
                {
                    "id": "start",
                    "title": "Start here",
                    "source": first,
                    "text": "Open the file.",
                    "actor": "lead",
                },
                {
                    "id": "next",
                    "title": "Read the next file",
                    "source": second,
                    "text": "<script>",
                    "actor": "lead",
                },
            ],
        },
        {
            "id": "two",
            "title": "Second walk",
            "steps": [
                {
                    "id": "end",
                    "title": "Stop there",
                    "source": first,
                    "text": "Close the file.",
                    "actor": "lead",
                }
            ],
        },
    ]


def _plant_notes(repo: Path) -> list[str]:
    paths = ["notes/a.md", "notes/b.md", "notes/c.md"]
    for path in paths:
        write(repo / path, f"# {path}\n\nA line.\n")
    return paths


def _record(mem: Path, name: str) -> dict:
    data = json.loads((mem / "docs" / "index.json").read_text(encoding="utf-8"))
    assert data["version"] == 1
    return data["stories"][name]


def _source_line(repo: Path, path: str) -> str:
    digest = hashlib.sha256((repo / path).read_bytes()).hexdigest()
    return f"source {path} sha256:{digest}"


def test_an_empty_shape_offers_a_process_story(mem: Path, repo: Path, capsys):
    _plant_notes(repo)
    assert main(["docs", "story"]) == 0
    out = capsys.readouterr().out
    assert "memory docs story NAME --kind process" in out
    assert "A story needs one." not in out


def test_an_unsaved_process_file_omits_subject(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert main(["docs", "story"]) == 0
    out = capsys.readouterr().out
    assert "Process story files with no saved record (1): walk" in out
    assert "memory docs save NAME" in out
    assert "--subject" not in out


def test_kind_process_prints_the_path_and_writes_no_file(mem: Path, repo: Path, capsys):
    assert main(["docs", "story", "walk", "--kind", "process"]) == 0
    out = capsys.readouterr().out
    assert "walk.md" in out
    assert "sources" in out and "scenario" in out and "flowchart" in out
    assert not (mem / "docs" / "stories" / "walk.md").exists()


def test_kind_process_refuses_a_code_subject(party: Path, capsys):
    assert main(["docs", "story", "party-reply-to", "--kind", "process"]) == 1
    assert "party-reply-to" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("mutate", "said"),
    [
        ("no-scenario", "scenario"),
        ("short-source", "sources entry"),
        ("missing", "names no file"),
        ("directory", "names no file"),
        ("state", "flowchart"),
        ("root-name", "folder"),
    ],
)
def test_save_refuses_a_bad_process_story(mem: Path, repo: Path, capsys, mutate, said):
    paths = _plant_notes(repo)
    scenarios = _two_walks(paths)
    sources = list(paths)
    mermaid = None
    if mutate == "no-scenario":
        scenarios = []
    elif mutate == "short-source":
        scenarios[0]["steps"][0]["source"] = "a.md"
    elif mutate == "missing":
        sources = ["notes/missing.md", *paths]
        scenarios = _two_walks(sources)
    elif mutate == "directory":
        folder = repo / "notes" / "folder"
        folder.mkdir()
        sources = ["notes/folder", *paths]
        scenarios = _two_walks(sources)
    elif mutate == "state":
        mermaid = "stateDiagram-v2\n  [*] --> Idle"
    elif mutate == "root-name":
        sources = ["README.md", *paths]
        scenarios = _two_walks(sources)
    story(mem, "walk", process_text("walk", sources, scenarios, mermaid))
    assert save("walk") == 1
    assert said in capsys.readouterr().err


def test_save_records_the_raw_bytes_of_each_source(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    path = story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    before = path.read_bytes()
    assert save("walk") == 0, capsys.readouterr().err
    assert path.read_bytes() == before
    record = _record(mem, "walk")
    assert record["kind"] == "process"
    assert record["key"] == "process walk"
    assert record["items"] == sorted(_source_line(repo, item) for item in paths)


def test_a_byte_change_and_a_comment_move_the_story(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert save("walk") == 0, capsys.readouterr().err
    first = _record(mem, "walk")["written"]["fingerprint"]
    target = repo / paths[0]
    original = target.read_bytes()
    target.write_bytes(original + b"x")
    assert main(["docs", "story", "walk"]) == 0
    out = capsys.readouterr().out
    assert "Moved" in out and paths[0] in out
    assert "the file `" in out and "changed" in out
    target.write_bytes(original)
    assert main(["docs", "story", "walk"]) == 0
    assert "Current" in capsys.readouterr().out
    target.write_bytes(original + b"<!-- note -->\n")
    assert main(["docs", "story", "walk"]) == 0
    moved = capsys.readouterr().out
    assert "Moved" in moved and paths[0] in moved
    assert save("walk") == 0, capsys.readouterr().err
    assert _record(mem, "walk")["written"]["fingerprint"] != first


def test_an_edit_of_a_step_sentence_stays_current(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    page = story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert save("walk") == 0, capsys.readouterr().err
    page.write_text(page.read_text(encoding="utf-8").replace("Open the file.", "Open it again."))
    assert main(["docs", "story", "walk"]) == 0
    assert "Current" in capsys.readouterr().out


def test_a_deleted_source_is_moved_and_save_fails(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert save("walk") == 0, capsys.readouterr().err
    (repo / paths[1]).unlink()
    assert main(["docs", "story", "walk"]) == 0
    out = capsys.readouterr().out
    assert "Moved" in out and paths[1] in out
    assert "gone" in out
    assert save("walk") == 1
    assert "names no file" in capsys.readouterr().err


def test_open_plays_both_scenarios_without_a_fetch(mem: Path, repo: Path):
    from cairnkit.docs_view import MERMAID_URL

    paths = _plant_notes(repo)
    story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert save("walk") == 0
    page = view(mem)
    assert "First walk" in page and "Second walk" in page
    assert page.count("<details") == 4  # three steps, plus the shape table
    for word in ("Back", "Next", "Play", "Pause"):
        assert f">{word}</button>" in page
    assert "&lt;script&gt;" in page
    pres = re.findall(r"<pre\b[^>]*>.*?</pre>", page, re.DOTALL)
    assert all("id: one" not in block for block in pres)
    sources = re.findall(r'<script[^>]+src="([^"]+)"', page)
    assert sources == [MERMAID_URL]
    assert page.count("<script") == 2
    inline = re.search(r"<script>(.*?)</script>", page, re.DOTALL).group(1)
    assert "fetch(" not in inline
    assert inline.find('getAttribute("data-act")') < inline.find("if (!window.mermaid) return;")
    assert "What the cited files show" in page
    assert "same bytes" in page
    assert "What the code shows" not in page


def test_a_code_story_still_saves_and_names_the_code(party: Path, repo: Path, capsys):
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err
    page = view(party)
    assert "What the code shows" in page
    assert "same shape" in page


def test_a_stop_asks_about_the_code_story_and_not_the_process_story(
    party: Path, repo: Path, capsys, monkeypatch
):
    from test_stop_replay import Session

    paths = _plant_notes(repo)
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err
    story(party, "note-walk", process_text("note-walk", paths, _two_walks(paths)))
    assert save("note-walk") == 0, capsys.readouterr().err
    session = Session("claude", repo, capsys, monkeypatch)
    session.begin()
    session.hook("prompt", prompt="edit a note")
    (repo / paths[0]).write_text("# changed\n", encoding="utf-8")
    said = session.stop_text(session.hook("stop")) or ""
    assert "note-walk" not in said
    session.hook("prompt", prompt="add a cleanup")
    write(
        repo / "backend" / "party" / "cleanup.py",
        "from .models import Party\n\n\ndef forget(party: Party) -> None:\n"
        "    Party.objects.filter(pk=party.pk).update(reply_to=None)\n",
    )
    said = session.stop_text(session.hook("stop")) or ""
    assert "address" in said and "party-reply-to" in said
    assert "note-walk" not in said


def test_a_cited_python_file_with_no_named_change_does_not_ask(
    party: Path, repo: Path, capsys, monkeypatch
):
    from test_stop_replay import Session

    write(repo / "pkg" / "note.py", 'print("a")\n')
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0, capsys.readouterr().err
    source = "pkg/note.py"
    story(party, "byte-note", process_text("byte-note", [source], _two_walks([source])))
    assert save("byte-note") == 0, capsys.readouterr().err
    session = Session("claude", repo, capsys, monkeypatch)
    session.begin()
    session.hook("prompt", prompt="change the note and add a cleanup")
    (repo / source).write_text('print("b")\n', encoding="utf-8")
    write(
        repo / "backend" / "party" / "cleanup.py",
        "from .models import Party\n\n\ndef forget(party: Party) -> None:\n"
        "    Party.objects.filter(pk=party.pk).update(reply_to=None)\n",
    )
    said = session.stop_text(session.hook("stop")) or ""
    assert "address" in said and "party-reply-to" in said
    assert "byte-note" not in said


def test_a_dropped_citation_is_a_gap(mem: Path, repo: Path, capsys):
    paths = _plant_notes(repo)
    page = story(mem, "walk", process_text("walk", paths, _two_walks(paths)))
    assert save("walk") == 0, capsys.readouterr().err
    text = page.read_text(encoding="utf-8")
    text = text.replace(f"Code: `{paths[2]}`.\n", "")
    text = text.replace(f"source: {paths[2]}\n", f"source: {paths[0]}\n")
    page.write_text(text, encoding="utf-8")
    assert main(["docs", "story", "walk"]) == 0
    assert "Gap" in capsys.readouterr().out
    page = view(mem)
    assert f"This story does not cite 1 file: <code>{paths[2]}</code>." in page
    assert "The code has" not in page
    assert save("walk") == 1
    assert paths[2] in capsys.readouterr().err


def test_scenario_buttons_jump_to_distinct_sections_across_stories(mem: Path, repo: Path):
    paths = _plant_notes(repo)
    for name in ("first", "second"):
        story(mem, name, process_text(name, paths, _two_walks(paths)))
        assert save(name) == 0
    page = view(mem)
    targets = re.findall(r'data-jump="([^"]+)"', page)
    assert len(targets) == len(set(targets)) == 4
    for target in targets:
        assert page.count(f'id="{target}"') == 1


@pytest.mark.parametrize("name", ["address", "party-reply-to"])
def test_process_save_preserves_code_story_and_subject_names(party: Path, repo: Path, name: str):
    paths = _plant_notes(repo)
    story(party, "address", STATECHART)
    assert save("address", "party-reply-to") == 0
    index = party / "docs/index.json"
    before = index.read_bytes()
    story(party, name, process_text(name, paths, _two_walks(paths)))
    assert save(name) == 1
    assert index.read_bytes() == before
