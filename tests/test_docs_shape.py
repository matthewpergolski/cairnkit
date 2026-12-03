"""`memory docs` reads the behavior shape: routes with their gates, jobs, and what changes state."""

from __future__ import annotations

import json
import random
from pathlib import Path

from cairnkit.cli import main
from cairnkit.docs_inventory import inventory
from cairnkit.docs_shape import (
    CallSite,
    Command,
    FieldKind,
    Model,
    Route,
    Schedule,
    Source,
    StateField,
    StateFunc,
    Write,
    extract,
    shape_json,
    state_groups,
)

GOLDEN = Path(__file__).parent / "fixtures" / "docs_shape" / "how-it-behaves.md"

MODELS = '''\
from django.db import models


class Party(models.Model):
    """One party."""

    OPEN = "open"
    STAGES = ((OPEN, "Open"), ("closed", "Closed"))
    stage = models.CharField(max_length=10, choices=STAGES, default=OPEN)
    public = models.BooleanField(default=False)
    reply_to = models.CharField(max_length=254, null=True)
    reply_to_code = models.CharField(max_length=90, null=True)
    reply_to_asked = models.CharField(max_length=40, null=True)
    title = models.CharField(max_length=100)


class Guest(models.Model):
    party = models.ForeignKey(Party, on_delete=models.CASCADE)
    coming = models.BooleanField()
'''

INVITES = '''\
"""What a host and a guest can change."""

from dataclasses import dataclass
from typing import Literal

from .models import Guest, Party


@dataclass(frozen=True)
class Open:
    pass


@dataclass(frozen=True)
class Closed:
    pass


Stage = Open | Closed


def state(party: Party) -> Stage:
    return Open() if party.stage == "open" else Closed()


def look(party: Party) -> Literal["open", "closed"]:
    return party.stage


def ask(party: Party, address: str) -> None:
    Party.objects.filter(pk=party.pk).update(reply_to=address, reply_to_code="x")


def count(party: Party) -> None:
    Party.objects.filter(pk=party.pk).update(reply_to_asked="1")


def close(party: Party) -> None:
    party.stage = "closed"
    party.save()


def answer(party: Party, coming: bool) -> Guest:
    return Guest(party=party, coming=coming)


def sweep() -> None:
    Party.objects.filter(public=False).update(reply_to=None, reply_to_code=None)


def reopen(party: Party) -> None:
    party.stage, party.public = "open", True
'''

API = '''\
from ninja import NinjaAPI

from . import invites


def nobody(request):
    raise PermissionError


def a_host(request):
    return True


api = NinjaAPI(auth=nobody)


@api.post("/close", auth=a_host, response={200: dict, 403: dict}, summary="Close the party")
def close(request):
    invites.close(request.auth)


@api.post("/rsvp", response={200: dict, 400: dict, 409: dict})
def rsvp(request):
    """Save a guest's answer. More words here."""
    return invites.answer(request.auth, True)


@api.get("/wake", auth=None)
def wake(request):
    invites.sweep()
'''

COMMAND = """\
from django.core.management.base import BaseCommand

from party import invites


class Command(BaseCommand):
    help = "Forget old addresses. Run it by hand."

    def handle(self, *args, **options):
        invites.sweep()
"""

FASTAPI = '''\
from fastapi import APIRouter, Depends, FastAPI, status

app = FastAPI()
router = APIRouter(dependencies=[Depends(require_user)])


def require_user():
    return "user"


def load():
    return {}


@router.get("/me", responses={404: {"description": "No user"}})
def me():
    """The user who calls."""
    return load()


@app.post("/items", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_user)])
def make_item():
    return load()


app.include_router(router)
'''

SCRIPT = """\
export async function sendRsvp(body: string) {
  return fetch("/api/rsvp", { method: "POST", body });
}
export const other = "/api/nowhere";
export const wake = `/api/wake?now=1`;
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def line_of(text: str, needle: str) -> int:
    return text[: text.index(needle)].count("\n") + 1


def plant(repo: Path) -> None:
    write(repo / "pyproject.toml", '[project]\nname = "party"\ndescription = "Parties."\n')
    backend = repo / "backend"
    write(backend / "manage.py", 'import os\nos.environ.setdefault("X", "y")\n')
    write(backend / "config" / "__init__.py", "")
    write(backend / "config" / "settings.py", 'ROOT_URLCONF = "config.urls"\n')
    write(
        backend / "config" / "urls.py",
        "from django.urls import path\n\nfrom party.api import api\n\n"
        'urlpatterns = [path("api/", api.urls)]\n',
    )
    write(backend / "party" / "__init__.py", "")
    write(backend / "party" / "apps.py", "from django.apps import AppConfig\n")
    write(backend / "party" / "models.py", MODELS)
    write(backend / "party" / "invites.py", INVITES)
    write(backend / "party" / "api.py", API)
    write(backend / "party" / "management" / "__init__.py", "")
    write(backend / "party" / "management" / "commands" / "__init__.py", "")
    write(backend / "party" / "management" / "commands" / "sweep.py", COMMAND)
    write(backend / "party" / "management" / "commands" / "_shared.py", "X = 1\n")
    write(
        backend / "vercel.json",
        json.dumps({"crons": [{"path": "/api/wake", "schedule": "0 12 * * *"}]}, indent=2),
    )
    write(repo / "service" / "main.py", FASTAPI)
    write(repo / "web" / "package.json", json.dumps({"name": "web"}))
    write(repo / "web" / "src" / "api.ts", SCRIPT)


def shape(repo: Path):
    return extract(repo, inventory(repo))


def test_ninja_routes_carry_gate_outcomes_calls_and_summary(repo: Path):
    plant(repo)
    routes = {item.path: item for item in shape(repo) if isinstance(item, Route)}
    api = "backend/party/api.py"
    assert routes["/api/close"] == Route(
        method="POST",
        path="/api/close",
        mounted=True,
        handler="party.api.close",
        before=("party.api.a_host",),
        before_unknown=False,
        outcomes=(200, 403),
        calls=("party.invites.close",),
        summary="Close the party",
        source=Source(api),
    )
    assert routes["/api/close"].source.line == line_of(API, '@api.post("/close"')
    rsvp = routes["/api/rsvp"]
    assert rsvp.before == ("party.api.nobody",), "a route with no auth= gets the API's"
    assert rsvp.outcomes == (200, 400, 409)
    assert rsvp.summary == "Save a guest's answer."
    wake = routes["/api/wake"]
    assert (wake.before, wake.before_unknown) == ((), False), "auth=None: nothing runs before"
    assert wake.outcomes == (200,)
    assert wake.calls == ("party.invites.sweep",)


def test_fastapi_routes_carry_dependencies_and_status_codes(repo: Path):
    plant(repo)
    routes = {item.path: item for item in shape(repo) if isinstance(item, Route)}
    assert routes["/me"].before == ("main.require_user",)
    assert routes["/me"].outcomes == (200, 404)
    assert routes["/me"].calls == ("main.load",)
    assert routes["/me"].summary == "The user who calls."
    assert routes["/items"].before == ("main.require_user",)
    assert routes["/items"].outcomes == (201,)


def test_django_models_give_state_fields_and_their_writes(repo: Path):
    plant(repo)
    items = shape(repo)
    models = Source("backend/party/models.py")
    invites = Source("backend/party/invites.py")
    party, guest = "party.models.Party", "party.models.Guest"
    assert {i for i in items if isinstance(i, Model)} == {
        Model(party, models),
        Model(guest, models),
    }
    fields = {(i.model, i.field): i for i in items if isinstance(i, StateField)}
    assert set(fields) == {
        (party, "stage"),
        (party, "public"),
        (party, "reply_to"),
        (party, "reply_to_code"),
        (party, "reply_to_asked"),
        (guest, "coming"),
    }, "a plain text field and a relation hold no state"
    assert fields[(party, "stage")].kind is FieldKind.CHOICES
    assert fields[(party, "stage")].values == ("open", "closed")
    assert fields[(party, "public")].kind is FieldKind.BOOL
    assert fields[(party, "reply_to")].kind is FieldKind.NULLABLE
    writes = {i for i in items if isinstance(i, Write)}
    sweep = (("reply_to", "None"), ("reply_to_code", "None"))
    assert Write(party, sweep, "party.invites.sweep", invites) in writes
    assert Write(party, (("stage", "'closed'"),), "party.invites.close", invites) in writes
    assert Write(guest, (("coming", "set"),), "party.invites.answer", invites) in writes
    assert Write(party, (("stage", "'open'"),), "party.invites.reopen", invites) in writes
    assert Write(party, (("public", "True"),), "party.invites.reopen", invites) in writes


def test_a_field_joins_a_group_when_it_shares_the_name_and_changes_with_it(repo: Path):
    plant(repo)
    groups = {(g.model, g.name): g for g in state_groups(shape(repo))}
    reply = groups[("party.models.Party", "reply_to*")]
    assert [f.field for f in reply.fields] == ["reply_to", "reply_to_code"]
    assert sorted({w.function for w in reply.writes}) == [
        "party.invites.ask",
        "party.invites.sweep",
    ]
    alone = groups[("party.models.Party", "reply_to_asked")]
    assert [w.function for w in alone.writes] == ["party.invites.count"]


def test_jobs_commands_call_sites_and_state_functions(repo: Path):
    plant(repo)
    items = shape(repo)
    schedules = [i for i in items if isinstance(i, Schedule)]
    assert schedules == [Schedule("0 12 * * *", "/api/wake", Source("backend/vercel.json"))]
    assert schedules[0].source.line == 4
    assert {i for i in items if isinstance(i, Command)} == {
        Command(
            "sweep",
            "Forget old addresses.",
            ("party.invites.sweep",),
            Source("backend/party/management/commands/sweep.py"),
        )
    }
    sites = {(i.route_path, i.source.path, i.source.line) for i in items if isinstance(i, CallSite)}
    assert sites == {
        ("/api/rsvp", "web/src/api.ts", 2),
        ("/api/wake", "web/src/api.ts", 5),
    }, "a literal that names no route is not a call site"
    funcs = {i.function: i.returns for i in items if isinstance(i, StateFunc)}
    assert funcs == {
        "party.invites.state": ("party.invites.Open", "party.invites.Closed"),
        "party.invites.look": ("'open'", "'closed'"),
    }


def test_the_canonical_json_is_the_same_in_any_order(repo: Path):
    plant(repo)
    items = list(shape(repo))
    shuffled = items * 2
    random.Random(7).shuffle(shuffled)
    text = shape_json(tuple(items))
    assert shape_json(tuple(shuffled)) == text
    data = json.loads(text)
    assert len(data) == len(set(items))
    assert [json.dumps(d, sort_keys=True) for d in data] == sorted(
        json.dumps(d, sort_keys=True) for d in data
    )
    close = next(d for d in data if d["kind"] == "Route" and d["path"] == "/api/close")
    assert close["source"] == "backend/party/api.py", "the line is not part of the identity"
    assert close["before"] == ["party.api.a_host"]


def test_the_behavior_page_matches_the_golden_page(mem: Path, repo: Path):
    plant(repo)
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    assert "reads no frontend state" in page and "that they write as a literal" in page
    assert page == GOLDEN.read_text(encoding="utf-8")


def test_the_system_and_component_pages_say_what_the_shape_says(mem: Path, repo: Path):
    plant(repo)
    assert main(["docs"]) == 0
    state = repo / "docs" / "state"
    system = (state / "README.md").read_text(encoding="utf-8")
    line = "3 API routes (a_host 1, nobody 1, nothing runs before 1), 1 command, 2 models"
    row = next(r for r in system.splitlines() if r.startswith("| [backend/party]"))
    assert row.endswith(f"| {line}. |")
    assert "[How it behaves](how-it-behaves.md)" in system
    party = (state / "components" / "backend-party.md").read_text(encoding="utf-8")
    assert f'summary: "Django app: {line}."' in party


def test_check_sees_a_changed_gate(mem: Path, repo: Path, capsys):
    plant(repo)
    assert main(["docs"]) == 0
    assert main(["docs", "--check"]) == 0
    capsys.readouterr()
    write(repo / "backend" / "party" / "api.py", API.replace("auth=a_host", "auth=nobody"))
    assert main(["docs", "--check"]) == 1
    assert "docs/state/how-it-behaves.md" in capsys.readouterr().out.splitlines()


def test_a_project_with_no_shape_gets_no_behavior_page(mem: Path, repo: Path):
    write(repo / "pyproject.toml", '[project]\nname = "plain"\n')
    write(repo / "plain" / "__init__.py", "")
    write(repo / "plain" / "core.py", "def run() -> int:\n    return 1\n")
    assert main(["docs"]) == 0
    assert not (repo / "docs" / "state" / "how-it-behaves.md").exists()
    assert "How it behaves" not in (repo / "docs" / "state" / "README.md").read_text()
