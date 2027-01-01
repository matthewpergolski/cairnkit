---
id: area-tidy
title: "Area: tidy"
kind: service
status: implemented
summary: "The modules of the tidy area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/autotidy.py
  - src/cairnkit/followups.py
  - src/cairnkit/landed.py
  - src/cairnkit/legacy.py
  - src/cairnkit/not_landed.py
  - src/cairnkit/repair.py
  - src/cairnkit/tidy.py
diagramLinks: {}
---

# Area: tidy

| Module | Imports from other areas |
|---|---|
| `autotidy` | load, facts, setup, core |
| `followups` | load, facts, rules, core |
| `landed` | load, trust, core |
| `legacy` | core |
| `not_landed` | core |
| `repair` | load, facts, trust, core |
| `tidy` | load, facts, trust, setup, core |
