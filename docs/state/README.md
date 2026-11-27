---
id: cairnkit
title: cairnkit
kind: system
status: implemented
summary: "A private, dated memory for any project. It lives outside the repo and is linked in."
parent: null
sourceRevision: "7d9af1102965eab54fa63610eaa7ce4e5c32036d"
sources:
  - README.md
  - pyproject.toml
diagramLinks:
  p_agent_session: agent-session
  p_fact_lifecycle: fact-lifecycle
  p_card_lifecycle: card-lifecycle
  p_architecture: architecture
---

# cairnkit

A private, dated memory for any project. It lives outside the repo and is linked in.

This atlas was written by `memory docs`. Open the project folder in [Nessa Docs](https://github.com/nessalabs/nessa-docs) to browse the diagrams. Boxes with a + open a deeper page.

The root `sourceRevision` is the git commit inventoried for this system map. It is not a claim that every child page was behavior-reviewed at that commit. Child template pages omit `sourceRevision`.

```mermaid
flowchart LR
    p_agent_session[Hook flow]
    p_fact_lifecycle[Fact lifecycle]
    p_card_lifecycle[Card lifecycle]
    p_architecture[Package architecture]
    subgraph Layout[Top-level layout]
        benchmarks[benchmarks]
        evals[evals]
        scripts[scripts]
        src[src]
        tests[tests]
    end
```
