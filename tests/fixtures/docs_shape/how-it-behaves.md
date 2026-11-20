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

What the code shows, read by `memory docs` with no model. It says what can happen and what can change a thing. It does not say in what order, or under which conditions: read the code at each `Code` line for that.

5 API routes (require_user 2, a_host 1, no gate 1, 1 more gate 1), 1 schedule, 1 command, 2 models.

## What a person can do

5 API routes, grouped by the gate that runs before each one. Outcomes are the HTTP status codes that the route declares. Calls are the project functions that the route itself calls, in no order. Called from names the TypeScript or JavaScript files that write the path as a literal.

### `require_user` (2 routes)

| Method | Path | What it does | Outcomes | Calls | Called from | Code |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/items` | - | 201 | `main.load` | - | `service/main.py:21` |
| GET | `/me` | The user who calls. | 200, 404 | `main.load` | - | `service/main.py:15` |

### `a_host` (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Code |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/api/close` | Close the party | 200, 403 | `invites.close` | - | `backend/party/api.py:17` |

### No gate (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Code |
| --- | --- | --- | --- | --- | --- | --- |
| GET | `/api/wake` | - | 200 | `invites.sweep` | `web/src/api.ts` | `backend/party/api.py:28` |

### `nobody` (1 route)

| Method | Path | What it does | Outcomes | Calls | Called from | Code |
| --- | --- | --- | --- | --- | --- | --- |
| POST | `/api/rsvp` | Save a guest's answer. | 200, 400, 409 | `invites.answer` | `web/src/api.ts` | `backend/party/api.py:22` |

## What runs by itself

### On a schedule

| When | Runs | Handler | Calls | Code |
| --- | --- | --- | --- | --- |
| `0 12 * * *` | `/api/wake` | `api.wake` | `invites.sweep` | `backend/vercel.json:4` |

### Commands

Each command runs with `manage.py NAME`, by a person or by a scheduler.

| Command | What it does | Calls | Code |
| --- | --- | --- | --- |
| `sweep` | Forget old addresses. | `invites.sweep` | `backend/party/management/commands/sweep.py:6` |

## What can change a thing

Each row is a group of model fields that may hold a state: a field with choices, a true-or-false field, or a date or text field that can be empty. A field joins a shorter field of the same model when its name starts with that name and one statement sets both. Changed by lists each function that sets one of them with a literal field name. A write through a variable, such as `setattr` or `update(**fields)`, is not seen.

### Guest (`backend/party/models.py:17`)

| Group | Fields | Changed by |
| --- | --- | --- |
| `coming` | `coming` (true or false) | `invites.answer` sets coming (`backend/party/invites.py:44`) |

### Party (`backend/party/models.py:4`)

| Group | Fields | Changed by |
| --- | --- | --- |
| `public` | `public` (true or false) | `invites.reopen` sets public = True (`backend/party/invites.py:52`) |
| `reply_to*` | `reply_to` (can be empty), `reply_to_code` (can be empty) | `invites.ask` sets reply_to, reply_to_code = 'x' (`backend/party/invites.py:31`); `invites.sweep` sets reply_to = None, reply_to_code = None (`backend/party/invites.py:48`) |
| `reply_to_asked` | `reply_to_asked` (can be empty) | `invites.count` sets reply_to_asked = '1' (`backend/party/invites.py:35`) |
| `stage` | `stage` (open, closed) | `invites.close` sets stage = 'closed' (`backend/party/invites.py:39`); `invites.reopen` sets stage = 'open' (`backend/party/invites.py:52`) |

### Functions that name a state

Each returns one of a closed set of classes or literals, so its return type names the states.

| Function | Returns one of | Code |
| --- | --- | --- |
| `invites.state` | `Open`, `Closed` | `backend/party/invites.py:22` |
| `invites.look` | `'open'`, `'closed'` | `backend/party/invites.py:26` |
