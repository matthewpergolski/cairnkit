# How to open a cairnkit pull request

Short STE flow. Do these steps in order.

## Why bodies get duplicated

Cloud agent `gh` often returns HTTP 403 on PR body edits. Threads then use
ManagePullRequest. That tool wraps the description once:

```text
<!-- CURSOR_AGENT_PR_BODY_BEGIN -->
…the body…
<!-- CURSOR_AGENT_PR_BODY_END -->
<div>…cursor.com Open in Web / Open in Cursor footer…</div>
```

If someone pastes the body again outside that wrap, GitHub shows two
copies. That is the failure mode this workflow prevents.

## Option A (chosen): one canonical copy inside the markers

`scripts/check_pr_body.py` and `scripts/pr_body.py` treat the text between a
single `CURSOR_AGENT_PR_BODY_BEGIN` / `END` pair as the body. A cursor.com
footer after `END` is packaging. It is not a second copy.

The check fails when:

- a second-level heading appears outside the markers
- more than one BEGIN/END pair wraps the body

Markers alone do not fail. A single footer alone does not fail.

On any later replace, strip markers and footer first. Validate the clean
text. Set that clean text once. If ManagePullRequest wraps it
again, you still have one copy inside the markers.

## 1. Write the full body first

Use the nine second-level headings below, in this order. Write text under each
one. Comments and headings in code samples do not count. CI checks the title and the full
description for explicit authorship credits, including text after the
markers. Commit subjects and messages use the same check. You can name a
product to explain what the change does.

Write all sections before you open the PR:

1. **TL;DR**: what a person can see or do after the merge.
2. **Why**: the goal, and the problem that the change solves.
3. **How it works**: a mermaid diagram, and one sentence that says what to notice.
4. **Summary**: what changed, and what was left alone on purpose.
5. **Subjective calls**: each choice that a person could make another way, with its reason.
6. **Files changed**: the files, grouped by purpose.
7. **How to test**: one line each for `Unit:`, `Smoke:` and `End-to-end:`.
8. **Review**: each finding and its answer, and the head sha.
9. **Not verified, and what needs a yes**: what no check covered, and what the owner must
   approve first.

Where there is little to say, `None.` or one sentence is enough. How it works, How to test
and Review always need the parts named above.

The repository is public. Give the reason under Why in general words. Do not write private
quotes, names or paths.

Do not leave Pending, TBD, TODO, or "paste the body" notes.

Save the body in a file. Keep a copy at `docs/pr-<n>-clean-body.md` in the
Project store after the number is known.

## 2. Open or set the body once

Prefer:

```bash
PR_HEAD_SHA=$(git rev-parse HEAD) python3 scripts/pr_body.py set --pr N --file PATH
```

That runs `gh pr edit N --body-file` for a full replace.

If `gh` returns 403, paste the clean body once through
ManagePullRequest. Do not paste a second copy. The tool will add markers and
the cursor.com footer around that one body.

## 3. Check locally

```bash
PR_HEAD_SHA=$(git rev-parse HEAD) python3 scripts/pr_body.py check PATH
# or against a live dump:
PR_HEAD_SHA=$(git rev-parse HEAD) python3 scripts/check_pr_body.py PATH
```

## 4. Start independent review before you wait on CI

Start the independent review as soon as the PR exists.

Do not wait for the CI matrix before review.

A new commit stops the CI run of the older commit. An edit of the title or text
does not stop it. Edits skip the test matrix, even when the base branch changes.

Linux tests run on Python 3.12 and 3.15. On macOS, pull requests into `dev`
run only Python 3.12. Pull requests into other branches and pushes to `dev`
and `main` run both versions on macOS.

Do not call the PR ready until review finishes.

## 5. Replace only the Review section

After review, keep the other sections.

Replace only `## Review` with fixed / accepted / rejected findings.

Name the current head sha (short form is ok).

Set the body again with `scripts/pr_body.py set` (or one ManagePullRequest
paste of the clean file if `gh` is 403).

## 6. Ready means the gates pass

Copyable gate: `.github/workflows/pr-standards.yml` runs
`scripts/check_pr_body.py`.

Cairnkit-only gates: identity and review-gate in `.github/workflows/ci.yml`.

review-gate requires a Review at the current head sha.

Do not merge from the agent. Matthew lands by fast-forward.
