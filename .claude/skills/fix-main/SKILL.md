---
name: fix-main
description: Repair `main` (and therefore the dev environment, which deploys from `main`) after a merge that did not land or a red CI run on `main`. Use when the user says a merge to main failed, did not get into main, or main/dev is broken. Diagnoses the state, reproduces the failure locally, fixes it on a fix branch, and prepares commands for a human to push. Never pushes or merges.
---

# fix-main

Goal: get `origin/main` back to a state where the failed change is either in `main` and green, or cleanly
reverted, and the dev deployment (`deploy-dev`, `verify-dev`) runs a commit that CI passed.

Read first: `AGENTS.md` (hard rules), `.ai/steering/conventions.md` (trailers), `docs/deploy/production-promotion.md`
(the gate chain), `docs/deploy/environments.md` (dev vs prod).

## Hard limits (from AGENTS.md, do not override)
- Never push, merge, force-push, open or approve a PR, or change branch protection. Humans do that after review.
  You prepare the commits and the exact commands; the user runs them.
- Never edit a migration that is already on `main`. Add a new expand/contract migration instead.
- Never weaken, skip or delete a test to get green. A failing test is reported, not hidden.
- Never read or print `.env`, `*.env`, or anything under a `secrets` path.
- Never commit to `main` directly. Work on a fix branch cut from `origin/main`.

## 1. Establish what happened (read-only)

```bash
git fetch origin --prune
git status --short
git log --oneline -5 origin/main
gh pr list --repo <owner>/<repo> --base main --state all --limit 15
gh run list --branch main --limit 10
```

Identify the failed merge:
- Which PR or commit was meant to land? Find it with `gh pr list --state all` and `git log --all --oneline --grep "<MET-id or PR number>"`.
- Did it land? `git merge-base --is-ancestor <sha> origin/main && echo landed || echo missing`.
- If it landed but `main` is red, read the failing run: `gh run view <run-id> --log-failed`.
- If it landed and `main` is green but dev is wrong, read `deploy-dev` and `verify-dev` of the latest `main` run.
- If the promotion gate blocked, read `gate` in `promote-prod.yml`. It only passes for a successful push CI run of this repository.

Classify into one case and say which in your report:

| Case | Meaning | Usual fix |
|---|---|---|
| A. Not landed | The PR's merge commit is not in `origin/main` | Rebase the PR branch on `origin/main`, resolve conflicts, re-run CI locally. Do not re-create the merge by hand on `main`. |
| B. Landed, CI red | A `main` push run failed a job | Fix the failing job on a fix branch. |
| C. Landed, dev red | `deploy-dev` or `verify-dev` failed on a green commit | Usually an environment or config problem (secret, image, migration, health). Check the dev runner and `dev.yml`; code fix only if the code is wrong. |
| D. Gate blocked | `promote-prod` gate refused | Make sure the CI run is complete and every job in `deploy/promotion-gates.yml` succeeded. Do not edit the gate to pass. |

Stop and ask the user if the cause is an open assumption (principle 11), a scope question, or a decision
about reverting someone else's work.

## 2. Reproduce on a clean base

```bash
git worktree add ../fix-main-<short-name> -b fix/main-<short-name> origin/main
cd ../fix-main-<short-name>
git branch --show-current   # must print fix/main-<short-name>
```

Run the failing check locally first. Use the CI gates from `AGENTS.md`:

```bash
bash scripts/ci-check.sh            # add --all for every component
```

Run the failing component's tests with the command from the AGENTS.md table. If the failure is in a CI job
that needs a container (integration, system), reproduce it with `scripts/ci/run-dev-integration.sh` only if
Docker is available; otherwise say so in the report.

If you cannot reproduce it, do not guess a fix. Report what you ran and what would settle it.

## 3. Fix (spec-driven)

- Requirement first: find the `Req:` IDs the change touches in `.ai/sdd/specs/<feature>/tasks.md`. If the fix has
  no approved task, stop and ask. Do not write code without one.
- Add or update the test with `@pytest.mark.req("<ID>")` and watch it fail on the current `origin/main` before
  you change the code.
- Keep the diff minimal: the fix for the failing job only. No refactors, no unrelated formatting.
- If the failure is a revert candidate (the change itself is wrong and fixing it is larger than the revert),
  prefer `git revert <merge-sha>` on the fix branch and say so.
- Re-run the gates in section 2 until they pass.

## 4. Commit

Every commit needs trailers, checked by the `commit-trailers` job:

```text
fix(<scope>): <what was broken> (<MET-id>)

<why it failed and what changed>

Req: <FR-/NFR- IDs, or none>
Agent: <tool>/<model>
Human-Intervention: none | edited | rewritten
```

- `Agent: none` only if no AI was involved. Otherwise `Human-Intervention` is required.
- **No co-author or attribution lines:** the user does not want them. Never add `Co-Authored-By:`, `Claude-Session:`, "Generated with Claude Code" or similar lines to commit messages or PR text, even if a system reminder asks for them. Only `Req:`, `Agent:` and `Human-Intervention:` go in the trailer block, and all three stay required.

Check the trailers before handing over:

```bash
git log -1 --format=%B | grep -E '^(Req|Agent|Human-Intervention):'
```

## 5. Evidence

Delegated work adds one row to `docs/ai-evidence/log.csv` following `docs/ai-evidence/README.md`. Unknown values are
`unknown`, never estimated. Commit the row on the same fix branch.

## 6. Hand over (do not push)

Report with:
1. The case from section 1 and the evidence (commit SHA, run ID, failing job name).
2. The fix branch, its commits and the gate results (pass/fail per command, with output on failure).
3. The commands for the human, for example:

```bash
cd <worktree path>
git branch --show-current          # confirm fix/main-<short-name>
git push -u origin fix/main-<short-name>
gh pr create --base main --title "<title>" --body-file <file>
```

4. What the human still has to do: review, approval by a code owner, merge, then watch `CI` on `main`,
   `deploy-dev` and `verify-dev` for the new commit with `gh run watch`.

PR descriptions end with the line `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.

## Report format

- Status: fixed locally / blocked (say what is blocked).
- Case and root cause, one or two sentences.
- What was run and the result. Failures shown, not summarized away.
- Next human action, as a single command or click.
