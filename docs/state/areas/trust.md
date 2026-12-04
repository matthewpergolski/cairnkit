---
id: area-trust
title: "Area: trust"
kind: service
status: implemented
summary: "The modules of the trust area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/envsecrets.py
  - src/cairnkit/owner_evidence.py
  - src/cairnkit/pending_asks.py
  - src/cairnkit/secretscan.py
  - src/cairnkit/told_match.py
  - src/cairnkit/transcripts.py
diagramLinks: {}
---

# Area: trust

| Module | Imports from other areas |
|---|---|
| `envsecrets` | core |
| `owner_evidence` | hooks, load, facts, rules, setup, core |
| `pending_asks` | hooks, load, facts, setup, core |
| `secretscan` | none |
| `told_match` | none |
| `transcripts` | hooks, core |
