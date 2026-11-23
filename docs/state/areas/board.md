---
id: area-board
title: "Area: board"
kind: service
status: implemented
summary: "The modules of the board area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/board.py
  - src/cairnkit/cards.py
diagramLinks: {}
---

# Area: board

| Module | Imports from other areas |
|---|---|
| `board` | cli, hooks, load, trust, core |
| `cards` | hooks, load, facts, trust, setup, core |
