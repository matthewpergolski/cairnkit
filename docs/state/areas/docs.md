---
id: area-docs
title: "Area: docs"
kind: service
status: implemented
summary: "The modules of the docs area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/docs_asks.py
  - src/cairnkit/docs_cmd.py
  - src/cairnkit/docs_inventory.py
  - src/cairnkit/docs_maps.py
  - src/cairnkit/docs_pages_behavior.py
  - src/cairnkit/docs_pages_cairnkit.py
  - src/cairnkit/docs_pages_generic.py
  - src/cairnkit/docs_python.py
  - src/cairnkit/docs_script.py
  - src/cairnkit/docs_shape.py
  - src/cairnkit/docs_stop.py
  - src/cairnkit/docs_story.py
  - src/cairnkit/docs_story_page.py
  - src/cairnkit/docs_subjects.py
  - src/cairnkit/docs_view.py
diagramLinks: {}
---

# Area: docs

| Module | Imports from other areas |
|---|---|
| `docs_asks` | load, board, core |
| `docs_cmd` | load, facts, core |
| `docs_inventory` | load, core |
| `docs_maps` | none |
| `docs_pages_behavior` | none |
| `docs_pages_cairnkit` | none |
| `docs_pages_generic` | none |
| `docs_python` | none |
| `docs_script` | none |
| `docs_shape` | none |
| `docs_stop` | hooks, board, core |
| `docs_story` | load, facts, setup, core |
| `docs_story_page` | none |
| `docs_subjects` | none |
| `docs_view` | load, facts, core |
