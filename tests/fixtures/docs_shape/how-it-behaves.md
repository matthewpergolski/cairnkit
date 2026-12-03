---
id: how-it-behaves
title: "How it behaves"
kind: contract
status: implemented
summary: "What a person can do, what runs by itself, and what can change a thing."
parent: party
sources:
  - backend/party/api.py
  - backend/party/invites.py
  - backend/party/management/commands/sweep.py
  - backend/party/models.py
  - backend/vercel.json
  - service/main.py
  - web/src/api.ts
diagramLinks: {}
---

# How it behaves

What the code shows, read by `memory docs` with no model. It says what can happen and what can change a thing. It does not say in what order, or under which conditions: read the code of each handler for that. It does not read Celery tasks, Django signals or django-fsm transitions yet. It reads no frontend state, such as React state or a reducer: from TypeScript and JavaScript files it reads only the API paths that they write as a literal.

5 API routes (require_user 2, a_host 1, nobody 1, 1 more gate 1), 1 schedule, 1 command, 2 models.

## What a person can do

5 API routes, grouped by what the framework runs before each one: `auth=` of the route, its router or its API for Django Ninja, and `dependencies=` and `Depends(...)` parameters for FastAPI. A dependency can do more than check who calls, such as open a database. Middleware is not listed. Nothing runs before means that the code says so, such as `auth=None`. Unknown means that the code which mounts the route or sets its gate is not where the tool can read it. Outcomes are the HTTP status codes that the route declares. Calls are the project functions that the route itself calls, in no order. Called from names the TypeScript or JavaScript files that write the path as a literal. A path that starts with `...` is under a mount that the tool did not find.

### Runs before: `require_user` (2 routes)

| Method | Path | What it does | Outcomes | Calls | Called from | Handler |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/items` | - | 201 | `main.load` | - | `main.make_item` in `service/main.py` |
| GET | `/me` | The user who calls. | 200, 404 | `main.load` | - | `main.me` in `service/main.py` |

### Nothing runs before (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Handler |
| --- | --- | --- | --- | --- | --- | --- |
| GET | `/api/wake` | - | 200 | `invites.sweep` | `web/src/api.ts` | `api.wake` in `backend/party/api.py` |

### Runs before: `a_host` (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Handler |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/api/close` | Close the party | 200, 403 | `invites.close` | - | `api.close` in `backend/party/api.py` |

### Runs before: `nobody` (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Handler |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/api/rsvp` | Save a guest's answer. | 200, 400, 409 | `invites.answer` | `web/src/api.ts` | `api.rsvp` in `backend/party/api.py` |

## What runs by itself

### On a schedule

| When | Runs | Handler | Calls | Config |
| --- | --- | --- | --- | --- |
| `0 12 * * *` | `/api/wake` | `api.wake` | `invites.sweep` | `backend/vercel.json` |

### Commands

Each command runs with `manage.py NAME`, by a person or by a scheduler.

| Command | What it does | Calls | Code |
| --- | --- | --- | --- |
| `sweep` | Forget old addresses. | `invites.sweep` | `backend/party/management/commands/sweep.py` |

## What can change a thing

Each row is a group of model fields that may hold a state: a field with choices, a true-or-false field, or a date or text field that can be empty. A field joins a shorter field of the same model when its name starts with that name and one statement sets both. Changed by lists each function that sets one of them with a literal field name, on a row whose model the code shows: `self` in a model's method, a name bound to a model, or `Model.objects`. It also reads `setattr` with a literal name and `update(**{...})` with literal keys. For a write through any other variable, the row names each module that writes the model through a variable and holds the field name as a string. That module may not write this field.

### `Guest` in `backend/party/models.py`

| Group | Fields | Changed by |
| --- | --- | --- |
| `coming` | `coming` (true or false) | `invites.answer` sets `coming` (`backend/party/invites.py`) |

### `Party` in `backend/party/models.py`

| Group | Fields | Changed by |
| --- | --- | --- |
| `public` | `public` (true or false) | `invites.reopen` sets `public = True` (`backend/party/invites.py`) |
| `reply_to*` | `reply_to` (can be empty), `reply_to_code` (can be empty) | `invites.ask` sets `reply_to`, `reply_to_code = 'x'` (`backend/party/invites.py`); `invites.sweep` sets `reply_to = None`, `reply_to_code = None` (`backend/party/invites.py`) |
| `reply_to_asked` | `reply_to_asked` (can be empty) | `invites.count` sets `reply_to_asked = '1'` (`backend/party/invites.py`) |
| `stage` | `stage` (`open`, `closed`) | `invites.close` sets `stage = 'closed'` (`backend/party/invites.py`); `invites.reopen` sets `stage = 'open'` (`backend/party/invites.py`) |

### Functions that name a state

Each returns one of a closed set of classes or literals, so its return type names the states.

| Function | Returns one of | Code |
| --- | --- | --- |
| `invites.look` | `'open'`, `'closed'` | `backend/party/invites.py` |
| `invites.state` | `Open`, `Closed` | `backend/party/invites.py` |
