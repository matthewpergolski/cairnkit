---
id: area-guards
title: "Area: guards"
kind: service
status: implemented
summary: "The modules of the guards area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/beforeshell.py
  - src/cairnkit/branchgate.py
  - src/cairnkit/forgery.py
  - src/cairnkit/loopbreak.py
  - src/cairnkit/rule_notices.py
diagramLinks: {}
---

# Area: guards

| Module | Imports from other areas |
|---|---|
| `beforeshell` | load, core |
| `branchgate` | setup, core |
| `forgery` | trust, setup |
| `loopbreak` | trust, core |
| `rule_notices` | hooks, load, trust, setup, core |
