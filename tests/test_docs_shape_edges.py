"""The behavior shape must not crash, must not claim more than the code shows, and must not move
when an edit leaves the behavior the same."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_docs_shape import plant, shape, write

from cairnkit.cli import main
from cairnkit.docs_inventory import inventory
from cairnkit.docs_shape import (
    CallSite,
    CodeIndex,
    FieldKind,
    Model,
    Route,
    Schedule,
    StateField,
    Verb,
    Write,
    extract,
    shape_json,
)

URLS = """\
from django.urls import path

from shop.api import api

urlpatterns = [path("v1/", api.urls)]
"""

NINJA = """\
from ninja import NinjaAPI
from ninja.security import django_auth

from .routers import keyed, odd, open_router, secret

RESPONSES = {200: dict, 404: dict}


def a_key(request):
    return True


api = NinjaAPI(auth=django_auth)
api.add_router("/secret", secret)
api.add_router("/open", open_router, auth=None)
api.add_router("/keyed", keyed, auth=a_key)
api.add_router("/odd", odd, auth=CHOSEN if DEBUG else None)


@api.get("/found", response=RESPONSES)
def found(request):
    return {}
"""

ROUTERS = """\
from ninja import Router

secret = Router()
open_router = Router()
keyed = Router(auth=None)
odd = Router()
loose = Router()


@secret.get("/list")
def secret_list(request):
    return []


@open_router.get("/")
def ping(request):
    return {}


@keyed.get("/data")
def data(request):
    return {}


@odd.get("/odd")
def odd_one(request):
    return {}


@loose.get("/")
def stray(request):
    return {}


@loose.get("/public", auth=None)
def public(request):
    return {}
"""

FASTAPI = """\
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Security


def verify_key():
    return True


def current_user():
    return {}


def get_db():
    return None


def run():
    return None


CurrentUser = Annotated[dict, Depends(current_user)]

app = FastAPI(dependencies=[Depends(verify_key)])
users = APIRouter(prefix="/users")
lost = APIRouter()


@app.get("/health")
def health():
    return {}


@app.get("/items/{item_id}")
def item(item_id: int, db=Depends(get_db)):
    return {}


@users.get("/me")
def me(user: CurrentUser):
    return user


@users.post("/scoped")
def scoped(user: Annotated[dict, Security(current_user, scopes=["x"])]):
    return user


@lost.get("/lost/thing")
def lost_thing():
    return {}


@app.get("/api/job")
def job_get():
    return run()


@app.post("/api/job")
def job_post():
    return 2


app.include_router(users, prefix="/v2", dependencies=[Depends(get_db)])
"""

SCRIPT = """\
const parts = url.split("/");
navigate("/");
fetch("/health");
fetch("/lost/thing");
fetch("/v1/secret/list");
fetch("/v1/open/");
"""


def plant_gates(repo: Path) -> None:
    write(repo / "pyproject.toml", '[project]\nname = "gates"\n')
    backend = repo / "backend"
    write(backend / "manage.py", 'import os\nos.environ.setdefault("X", "y")\n')
    write(backend / "config" / "__init__.py", "")
    write(backend / "config" / "settings.py", 'ROOT_URLCONF = "config.urls"\n')
    write(backend / "config" / "urls.py", URLS)
    write(backend / "shop" / "__init__.py", "")
    write(backend / "shop" / "api.py", NINJA)
    write(backend / "shop" / "routers.py", ROUTERS)
    write(repo / "service" / "app.py", FASTAPI)
    crons = [
        {"path": "/api/café", "schedule": "0 1 * * *"},
        {"path": "/api/job", "schedule": "0 2 * * *"},
    ]
    write(
        repo / "service" / "vercel.json",
        json.dumps({"crons": crons}, indent=2, ensure_ascii=False) + "\n",
    )
    write(repo / "web" / "package.json", json.dumps({"name": "web"}))
    write(repo / "web" / "src" / "calls.ts", SCRIPT)


def routes_by(items, *keys: str) -> dict:
    found = [item for item in items if isinstance(item, Route)]
    return {tuple(getattr(r, key) for key in keys): r for r in found}


def before(route: Route) -> tuple[tuple[str, ...], bool]:
    return route.before, route.before_unknown


def test_a_ninja_route_takes_its_gate_from_its_router_and_api(repo: Path):
    plant_gates(repo)
    routes = routes_by(shape(repo), "method", "path")
    secret = routes[("GET", "/v1/secret/list")]
    assert secret.mounted
    assert before(secret) == (("ninja.security.django_auth",), False), "from the API"
    assert before(routes[("GET", "/v1/open/")]) == ((), False), "add_router(auth=None)"
    keyed = routes[("GET", "/v1/keyed/data")]
    assert before(keyed) == (("shop.api.a_key",), False), (
        "add_router(auth=) wins over Router(auth=)"
    )
    assert before(routes[("GET", "/v1/odd/odd")]) == ((), True), "auth= that is not a literal"
    stray = routes[("GET", "/")]
    assert not stray.mounted, "no code mounts the router"
    assert before(stray) == ((), True), "a router that no code mounts: unknown, not open"
    public = routes[("GET", "/public")]
    assert (public.mounted, before(public)) == (False, ((), False)), "its own auth=None"


def test_a_fastapi_route_lists_each_dependency_that_runs_before_it(repo: Path):
    plant_gates(repo)
    routes = routes_by(shape(repo), "method", "path")
    assert before(routes[("GET", "/health")]) == (("app.verify_key",), False)
    assert before(routes[("GET", "/items/{item_id}")]) == (("app.verify_key", "app.get_db"), False)
    chain = ("app.verify_key", "app.get_db", "app.current_user")
    assert before(routes[("GET", "/v2/users/me")]) == (chain, False), "an Annotated alias"
    assert before(routes[("POST", "/v2/users/scoped")]) == (chain, False), "Security(...)"
    lost = routes[("GET", "/lost/thing")]
    assert (lost.mounted, before(lost)) == (False, ((), True))


def test_the_page_never_says_no_gate_when_it_cannot_know(mem: Path, repo: Path):
    plant_gates(repo)
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    assert "No gate" not in page
    sections = {
        title: body
        for title, body in re.findall(
            r"^### (.+?) \(\d+ routes?\)\n\n(.*?)(?=\n### |\n## |\Z)", page, re.S | re.M
        )
    }
    assert "`.../`" in sections["Unknown what runs before"]
    assert "`/v1/odd/odd`" in sections["Unknown what runs before"]
    assert "`/v1/open/`" in sections["Nothing runs before"]
    assert "`.../public`" in sections["Nothing runs before"]
    assert "`/health`" in sections["Runs before: `verify_key`"]


def test_a_call_site_names_only_a_mounted_route_of_two_or_more_parts(repo: Path):
    plant_gates(repo)
    sites = {item.route_path for item in shape(repo) if isinstance(item, CallSite)}
    assert sites == {"/v1/secret/list", "/v1/open/"}


def test_a_schedule_runs_the_get_handler_of_its_path(mem: Path, repo: Path):
    plant_gates(repo)
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    row = next(line for line in page.splitlines() if line.startswith("| `0 2 * * *`"))
    assert "`app.job_get`" in row and "`app.run`" in row


def test_a_schedule_knows_the_line_of_a_path_that_is_not_ascii(repo: Path):
    plant_gates(repo)
    text = (repo / "service" / "vercel.json").read_text(encoding="utf-8")
    lines = {item.target: item.source.line for item in shape(repo) if isinstance(item, Schedule)}
    assert lines["/api/café"] == text[: text.index("café")].count("\n") + 1
    assert lines["/api/job"] == text[: text.index("/api/job")].count("\n") + 1


def test_a_response_dict_in_a_module_constant_gives_its_codes(repo: Path):
    plant_gates(repo)
    routes = routes_by(shape(repo), "path")
    assert routes[("/v1/found",)].outcomes == (200, 404)


DEEP_UNION = "class A:\n    pass\n\n\ndef f() -> " + " | ".join(["A"] * 3000) + ":\n    pass\n"
DEEP_GATE = (
    "from ninja import NinjaAPI\n\napi = NinjaAPI(auth="
    + " | ".join(["x"] * 3000)
    + ")\n\n\n@api.get('/z')\ndef z(request):\n    pass\n"
)


def test_code_too_deep_to_walk_never_stops_docs(mem: Path, repo: Path):
    plant(repo)
    write(repo / "backend" / "party" / "deep.py", DEEP_UNION)
    write(repo / "backend" / "party" / "gate.py", DEEP_GATE)
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    assert "`/api/rsvp`" in page, "the rest of the shape stays"
    z = routes_by(shape(repo), "path")[("/z",)]
    assert before(z) == ((), True)


def shift(text: str, comment: str) -> str:
    """The same code, with a comment and a blank line above the file and above each
    top-level statement that starts a definition."""
    return f"{comment}\n\n" + re.sub(r"^(?=@|def |class )", f"{comment}\n\n", text, flags=re.M)


def test_moving_code_down_leaves_the_shape_and_the_page_the_same(mem: Path, repo: Path):
    plant(repo)
    before_json = shape_json(shape(repo))
    assert main(["docs"]) == 0
    for path in sorted(repo.rglob("*")):
        if ".git" in path.parts or "docs" in path.parts or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".py":
            path.write_text(shift(text, "# a note"), encoding="utf-8")
        elif path.suffix == ".ts":
            path.write_text("\n\n" + text.replace("\nexport", "\n\nexport"), encoding="utf-8")
        elif path.name == "vercel.json":
            path.write_text("\n\n" + text, encoding="utf-8")
    assert shape_json(shape(repo)) == before_json
    assert main(["docs", "--check"]) == 0


CHOICES = """\
from django.db import models


class T(models.Model):
    s = models.CharField(
        max_length=99,
        choices=[("a|b", "x"), ("c\\n## Injected heading\\n<img src=x onerror=alert(1)>", "y")],
    )
"""


def test_repo_text_cannot_break_the_page_or_render_html(mem: Path, repo: Path):
    plant(repo)
    write(repo / "backend" / "party" / "odd_models.py", CHOICES)
    long = "word " * 400 + "<script>alert(1)</script>"
    api = (repo / "backend" / "party" / "api.py").read_text(encoding="utf-8")
    api = api.replace('summary="Close the party"', f'summary="{long}"')
    api = api.replace(
        '"""Save a guest\'s answer. More words here."""', '"""<b>Bold</b> | not a cell."""'
    )
    write(repo / "backend" / "party" / "api.py", api)
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    lines = page.splitlines()
    assert not any(line.startswith("## Injected") for line in lines)
    outside_code = re.sub(r"`[^`]*`", "", page)
    assert not re.search(r"(?<!\\)<", outside_code), "raw HTML outside a code span"
    for table in re.findall(r"(?:^\|.*\n)+", page, re.M):
        widths = {len(re.findall(r"(?<!\\)\|", row)) for row in table.splitlines()}
        assert len(widths) == 1, f"a row has more or fewer cells: {table}"
    close = next(line for line in lines if "`/api/close`" in line)
    assert len(close) < 400, "a long summary is cut to its first sentence"


ONLY_MODELS = """\
from django.db import models


class Tag(models.Model):
    name = models.CharField(max_length=5)
"""


def test_no_page_links_to_a_behavior_page_that_is_not_written(mem: Path, repo: Path):
    write(repo / "pyproject.toml", '[project]\nname = "tags"\n')
    write(repo / "shop" / "__init__.py", "")
    write(repo / "shop" / "models.py", ONLY_MODELS)
    write(repo / "how_it_behaves" / "__init__.py", "from shop import models\n")
    assert main(["docs"]) == 0
    state = repo / "docs" / "state"
    assert not (state / "how-it-behaves.md").exists()
    pages = {p.relative_to(state).as_posix(): p.read_text() for p in state.rglob("*.md")}
    assert "](how-it-behaves.md)" not in pages["README.md"]
    assert not [name for name, text in pages.items() if "](../how-it-behaves.md)" in text]
    assert "components/how-it-behaves.md" in pages, "the id is free for a component"


STAMPED = """\
from django.db import models


class Stamped(models.Model):
    made = models.DateTimeField(null=True)

    class Meta:
        abstract = True


class Level(models.IntegerChoices):
    LOW = 1, "Low"
    HIGH = 2, "High"
"""

SHOP_MODELS = """\
from django.db import models

from core.models import Level, Stamped


class Status(models.TextChoices):
    OPEN = "open"
    DONE = "done", "Done"


class Ticket(models.Model):
    status = models.CharField(max_length=9, choices=Status.choices)
    note = models.TextField(null=True)
    email = models.EmailField(null=True)
    closed: bool = models.BooleanField(default=False)
    level = models.IntegerField(choices=Level.choices, default=Level.LOW)

    def reopen(self):
        self.status = "open"


class Order(Stamped):
    status = models.CharField(max_length=9, choices=[("new", "New"), ("paid", "Paid")])
    paid = models.BooleanField(default=False)


class Item(models.Model):
    state = models.CharField(max_length=9, choices=[("a", "A"), ("b", "B")])
"""

BLOG_MODELS = """\
from django.db import models


class Item(models.Model):
    published = models.BooleanField(default=False)
"""

SHOP_VIEWS = """\
from django.shortcuts import get_object_or_404

from shop.models import Item, Order, Ticket


def make_context(form, cfg):
    ctx = {}
    ctx.update(status="open", note=None)
    form.status = "x"
    form.note = "x"
    cfg.update(published=True)
    return ctx


def close(t: Ticket):
    t.status = "done"
    t.closed = True


def pay(pk):
    order = get_object_or_404(Order, pk=pk)
    order.status = "paid"


def sweep():
    Order.objects.filter(paid=False).update(status="new")


def reuse(pk):
    row = Ticket.objects.get(pk=pk)
    row = {}
    row.status = "x"


def pick(item: Item):
    item.state = "b"
"""

BLOG_VIEWS = """\
from blog.models import Item


def pick(item: Item):
    item.published = False
"""


def plant_shop(repo: Path) -> None:
    write(repo / "pyproject.toml", '[project]\nname = "shop"\n')
    for app, models, views in (
        ("core", STAMPED, None),
        ("shop", SHOP_MODELS, SHOP_VIEWS),
        ("blog", BLOG_MODELS, BLOG_VIEWS),
    ):
        write(repo / app / "__init__.py", "")
        write(repo / app / "models.py", models)
        if views:
            write(repo / app / "views.py", views)


def test_a_write_counts_only_on_a_receiver_whose_model_the_code_shows(repo: Path):
    plant_shop(repo)
    writes = {(w.model, w.fields, w.function) for w in shape(repo) if isinstance(w, Write)}
    ticket, order = "shop.models.Ticket", "shop.models.Order"
    assert writes == {
        (ticket, (("status", "'done'"),), "shop.views.close"),
        (ticket, (("closed", "True"),), "shop.views.close"),
        (ticket, (("status", "'open'"),), "shop.models.Ticket.reopen"),
        (order, (("status", "'paid'"),), "shop.views.pay"),
        (order, (("status", "'new'"),), "shop.views.sweep"),
        ("shop.models.Item", (("state", "'b'"),), "shop.views.pick"),
        ("blog.models.Item", (("published", "False"),), "blog.views.pick"),
    }, "a dict, a form, and a name bound to two things are not models"


@pytest.mark.parametrize("prefix", ["", "a"])
def test_a_save_in_async_code_counts_as_one_in_plain_code(repo: Path, prefix: str):
    write(repo / "pyproject.toml", '[project]\nname = "shop"\n')
    write(repo / "shop" / "__init__.py", "")
    write(
        repo / "shop" / "models.py",
        "from django.db import models\n\n\nclass Order(models.Model):\n"
        "    paid = models.BooleanField(default=False)\n",
    )
    calls = {
        "change": "filter(pk=pk).{}update(paid=True)",
        "make": "{}create(paid=True)",
        "find": "{}get_or_create(pk=pk, defaults={{'paid': True}})",
        "keep": "{}update_or_create(pk=pk, defaults={{'paid': True}})",
        "drop": "filter(pk=pk).{}delete()",
    }
    start, wait = ("async def", "await ") if prefix else ("def", "")
    write(
        repo / "shop" / "jobs.py",
        "from .models import Order\n"
        + "".join(
            f"\n\n{start} {name}(pk):\n    {wait}Order.objects.{call.format(prefix)}\n"
            for name, call in calls.items()
        ),
    )
    inv = inventory(repo)
    items = extract(repo, inv)
    writes = {w.function: w.fields for w in items if isinstance(w, Write)}
    paid = (("paid", "True"),)
    assert writes == {f"shop.jobs.{name}": paid for name in calls if name != "drop"}
    index = CodeIndex(inv, items)
    for name in calls:
        steps = index.reach(f"shop.jobs.{name}").steps
        assert [step.verb for step in steps].count(Verb.SAVES) == 1, name


def test_two_apps_with_the_same_names_stay_apart(mem: Path, repo: Path):
    plant_shop(repo)
    items = shape(repo)
    assert {"shop.models.Item", "blog.models.Item"} <= {
        m.name for m in items if isinstance(m, Model)
    }
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    assert "### `shop.models.Item`" in page and "### `blog.models.Item`" in page
    assert "`shop.views.pick` sets `state = 'b'`" in page
    assert "`blog.views.pick` sets `published = False`" in page
    assert "### `Ticket`" in page, "a name that only one model has stays short"


def test_models_read_bases_choice_classes_and_text_fields(repo: Path):
    plant_shop(repo)
    items = shape(repo)
    names = {m.name for m in items if isinstance(m, Model)}
    assert "shop.models.Order" in names and "core.models.Stamped" not in names
    fields = {(f.model, f.field): f for f in items if isinstance(f, StateField)}
    made = fields[("shop.models.Order", "made")]
    assert made.kind is FieldKind.NULLABLE, "a field of an abstract base in another module"
    status = fields[("shop.models.Ticket", "status")]
    assert (status.kind, status.values) == (FieldKind.CHOICES, ("open", "done"))
    assert fields[("shop.models.Ticket", "level")].values == ("1", "2")
    assert fields[("shop.models.Ticket", "note")].kind is FieldKind.NULLABLE
    assert fields[("shop.models.Ticket", "email")].kind is FieldKind.NULLABLE
    assert fields[("shop.models.Ticket", "closed")].kind is FieldKind.BOOL


SPLAT_FASTAPI = """\
from fastapi import APIRouter, Depends, FastAPI

CFG = {}


def user():
    return {}


app = FastAPI(**CFG)
plain = FastAPI()
inner = APIRouter()
plain.include_router(inner, **CFG)


@app.get("/a/one")
def one():
    return {}


@plain.get("/b/two", **CFG)
def two():
    return {}


@plain.get("/b/three", dependencies=[Depends(user)], **CFG)
def three():
    return {}


@inner.get("/c/four")
def four():
    return {}
"""

SPLAT_NINJA = """\
from ninja import NinjaAPI

CFG = {}

api = NinjaAPI(**CFG)
other = NinjaAPI(auth=None)


@api.get("/d/five")
def five(request):
    return {}


@other.get("/e/six", **CFG)
def six(request):
    return {}
"""


def test_a_mapping_spread_into_a_gate_call_makes_the_gate_unknown(repo: Path):
    write(repo / "pyproject.toml", '[project]\nname = "splat"\n')
    write(repo / "fast.py", SPLAT_FASTAPI)
    write(repo / "ninj.py", SPLAT_NINJA)
    routes = {
        route.handler.rsplit(".", 1)[-1]: route for route in shape(repo) if isinstance(route, Route)
    }
    assert before(routes["one"]) == ((), True), "FastAPI(**cfg) may set dependencies"
    assert before(routes["two"]) == ((), True), "a route decorator with **cfg"
    assert before(routes["three"]) == (("fast.user",), False), "dependencies= named wins"
    assert before(routes["four"]) == ((), True), "include_router(r, **cfg)"
    assert before(routes["five"]) == ((), True), "NinjaAPI(**cfg) may set auth"
    assert before(routes["six"]) == ((), True), "a Ninja route decorator with **cfg"


SHADOW_MODELS = """\
from django.db import models


class T(models.Model):
    s = models.BooleanField(default=False)
"""

SHADOW_VIEWS = """\
from app.models import T


def get_t() -> T:
    return T.objects.get()


def by_name(get_t):
    t = get_t()
    t.s = True


def by_function():
    t = get_t()
    t.s = False
"""


def test_a_parameter_named_like_a_project_function_does_not_bind_a_model(repo: Path):
    write(repo / "pyproject.toml", '[project]\nname = "shadow"\n')
    write(repo / "app" / "__init__.py", "")
    write(repo / "app" / "models.py", SHADOW_MODELS)
    write(repo / "app" / "views.py", SHADOW_VIEWS)
    writers = {w.function for w in shape(repo) if isinstance(w, Write)}
    assert writers == {"app.views.by_function"}


def test_a_backslash_before_a_pipe_in_a_choice_stays_on_the_page(mem: Path, repo: Path):
    write(repo / "pyproject.toml", '[project]\nname = "pipes"\n')
    write(repo / "app" / "__init__.py", "")
    write(
        repo / "app" / "models.py",
        "from django.db import models\n\n\nclass P(models.Model):\n"
        "    kind = models.CharField(choices=[('d\\\\|e', 'x')])\n",
    )
    assert main(["docs"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    assert "`d\\\\|e`" in page


EV_MODELS = """\
from django.db import models


class Event(models.Model):
    MEALS = (("dinner", "Dinner"), ("none", "None"))
    meal = models.CharField(max_length=10, choices=MEALS, default="dinner")
    mail_day = models.DateTimeField(null=True)
    closed = models.BooleanField(default=False)
    paused = models.BooleanField(default=False)
    hidden = models.BooleanField(default=False)


class SiteMail(models.Model):
    mail_day = models.DateTimeField(null=True)
"""

EV_PLAIN = """\
from .models import Event

FLAGS = ("closed", "paused")


def close(event: Event) -> None:
    setattr(event, "closed", True)


def stop(event: Event) -> None:
    for name in FLAGS:
        setattr(event, name, False)


def hide(event: Event) -> None:
    Event.objects.filter(pk=event.pk).update(**{"hidden": True})


def host_practice(event: Event) -> None:
    event.meal = "none"
"""

EV_PARAMETER = """\
from .models import Event

AUDITED = ("closed", "paused")


def apply(event: Event, name: str, value: object) -> None:
    setattr(event, name, value)
    for name in AUDITED:
        print(getattr(event, name))
"""

EV_LIMITS = """\
from dataclasses import dataclass

from .models import Event, SiteMail


@dataclass(frozen=True)
class Limit:
    site_wide: bool
    start: str


LIMITS = (Limit(True, "mail_day"), Limit(False, "mail_day"))


def count(event: Event, changed: dict) -> None:
    Event.objects.filter(pk=event.pk).update(**changed)
    SiteMail.objects.filter(pk=1).update(**changed)
"""

EV_RECORD = """\
from .models import Event


def _checked(form: dict) -> dict:
    new = {}
    new["meal"] = form["meal"]
    return new


def change(event: Event, form: dict) -> None:
    now = Event.objects.get(pk=event.pk)
    for field, value in _checked(form).items():
        setattr(now, field, value)
"""


def plant_ev(repo: Path, **modules: str) -> None:
    write(repo / "pyproject.toml", '[project]\nname = "ev"\n')
    backend = repo / "backend"
    write(backend / "manage.py", "import os\n")
    write(backend / "config" / "__init__.py", "")
    write(backend / "config" / "settings.py", 'ROOT_URLCONF = "config.urls"\n')
    write(backend / "ev" / "__init__.py", "")
    write(backend / "ev" / "models.py", EV_MODELS)
    for name, text in modules.items():
        write(backend / "ev" / f"{name}.py", text)


def writes_in(repo: Path, path: str) -> set[tuple[str, tuple[tuple[str, str], ...]]]:
    found = [w for w in shape(repo) if isinstance(w, Write) and w.source.path == path]
    return {(w.function, w.fields) for w in found}


def changed_by(repo: Path) -> dict[tuple[str, str], str]:
    """The Changed by cell of each row of the behavior page, by (model, group)."""
    assert main(["docs", "--force"]) == 0
    page = (repo / "docs" / "state" / "how-it-behaves.md").read_text(encoding="utf-8")
    found, model = {}, ""
    for line in page.splitlines():
        if line.startswith("### "):
            model = line.split("`")[1]
        elif line.startswith("| `"):
            cells = [cell.strip() for cell in line.strip("|").split(" | ")]
            found[(model, cells[0].strip("`"))] = cells[2]
    return found


def test_setattr_with_a_literal_name_is_a_write(repo: Path):
    plant_ev(repo, plain=EV_PLAIN)
    assert ("ev.plain.close", (("closed", "True"),)) in writes_in(repo, "backend/ev/plain.py")


def test_update_with_a_literal_dict_splat_is_a_write(repo: Path):
    plant_ev(repo, plain=EV_PLAIN)
    assert ("ev.plain.hide", (("hidden", "True"),)) in writes_in(repo, "backend/ev/plain.py")


def test_a_setattr_over_a_loop_or_a_parameter_is_no_certain_write(repo: Path):
    plant_ev(repo, plain=EV_PLAIN, fp=EV_PARAMETER)
    assert writes_in(repo, "backend/ev/fp.py") == set()
    assert "ev.plain.stop" not in {f for f, _ in writes_in(repo, "backend/ev/plain.py")}
    rows = changed_by(repo)
    assert rows[("Event", "paused")] == (
        "No literal write. `backend/ev/fp.py`, `backend/ev/plain.py` write the model through a "
        "variable and name this field as a string."
    )
    assert rows[("Event", "closed")] == (
        "`plain.close` sets `closed = True` (`backend/ev/plain.py`); "
        "maybe through a variable: `backend/ev/fp.py`"
    )


def test_a_write_through_a_variable_names_the_module(repo: Path):
    plant_ev(repo, limits=EV_LIMITS)
    rows = changed_by(repo)
    said = (
        "No literal write. `backend/ev/limits.py` writes the model through a variable and "
        "names this field as a string."
    )
    assert rows[("Event", "mail_day")] == said
    assert rows[("SiteMail", "mail_day")] == said


def test_a_dict_built_elsewhere_names_the_module_beside_the_literal_writer(repo: Path):
    plant_ev(repo, plain=EV_PLAIN, record=EV_RECORD)
    assert changed_by(repo)[("Event", "meal")] == (
        "`plain.host_practice` sets `meal = 'none'` (`backend/ev/plain.py`); "
        "maybe through a variable: `backend/ev/record.py`"
    )


def test_a_setattr_on_a_row_of_unknown_model_names_nothing(repo: Path):
    unknown = (
        "def mark(rows: dict, key: str, name: str) -> None:\n"
        "    row = rows[key]\n"
        '    setattr(row, name, "paused")\n'
    )
    plant_ev(repo, unknown=unknown)
    assert changed_by(repo)[("Event", "paused")] == "No write with a literal field name found."


def test_a_module_that_only_reads_the_field_name_is_not_named(repo: Path):
    reader = (
        "from .models import Event\n\n\n"
        "def show(event: Event) -> dict:\n"
        '    return {"paused": event.paused}\n'
    )
    plant_ev(repo, reader=reader)
    assert changed_by(repo)[("Event", "paused")] == "No write with a literal field name found."


def test_a_module_that_defines_setattr_gives_no_write(repo: Path):
    # A guard: it passes before and after `setattr` is read.
    shadow = (
        "from .models import Event\n\n\n"
        "def setattr(row, name, value):\n    pass\n\n\n"
        "def keep(event: Event) -> None:\n"
        '    setattr(event, "paused", True)\n'
    )
    plant_ev(repo, shadow=shadow)
    assert writes_in(repo, "backend/ev/shadow.py") == set()


@pytest.mark.parametrize(
    "body",
    [
        '    fix = lambda event: setattr(event, "paused", True)\n',
        '    [setattr(event, "paused", True) for event in others]\n',
    ],
    ids=["lambda", "comprehension"],
)
def test_a_setattr_on_a_name_bound_inside_the_call_is_no_certain_write(repo: Path, body: str):
    inner = "from .models import Event\n\n\ndef go(event: Event, others) -> None:\n" + body
    plant_ev(repo, inner=inner)
    assert writes_in(repo, "backend/ev/inner.py") == set()


@pytest.mark.parametrize(
    "shadow",
    [
        "def outer(event, setattr):\n    def inner(event: Event) -> None:\n"
        '        setattr(event, "paused", True)\n',
        "try:\n    from .compat import setattr\nexcept ImportError:\n    pass\n\n\n"
        'def keep(event: Event) -> None:\n    setattr(event, "paused", True)\n',
        "if True:\n    setattr = print\n\n\n"
        'def keep(event: Event) -> None:\n    setattr(event, "paused", True)\n',
    ],
    ids=["outer-parameter", "import-in-try", "assigned-in-if"],
)
def test_a_module_that_binds_setattr_anywhere_gives_no_write(repo: Path, shadow: str):
    plant_ev(repo, shadow="from .models import Event\n\n\n" + shadow)
    assert writes_in(repo, "backend/ev/shadow.py") == set()
