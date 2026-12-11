---
name: pr-prep
description: >-
  Read-only PR preparation. Runs pre-flight checks on git status, diff, specs,
  AI evidence, and local verification status, then outputs copy-paste-safe git
  stage/commit/push commands (with AGENTS.md trailers), a PR title, and a PR
  description. Use when the user finishes implementing an issue and asks to
  prepare a commit or PR.
argument-hint: "[MET-XX] [notes]"
---

# PR Prep

## Deadline mode (check first)
On when the user says `fast`, `deadline` or "we are under pressure", or when the project memory has an active
deadline note (`deadline-mode`) whose end date has not passed. Then work for the **fastest safe path to merge and demo**:
- Do only what this skill needs for its result. One recommendation, not a survey of options. Short output.
- Trust green CI on the head: do not rerun gates CI already passed. Run locally only what CI does not cover, or what
  the change makes risky. Never run `scripts/ci-check.sh --all` or long Docker runs unless a blocker depends on it.
- Only "breaks something" blocks (the `review-pr` Triage). Everything else is a follow-up with a draft Linear issue
  title, or a 2-minute edit.
- Prefer work on the delivery and demo path (dev deployment, a visible end-to-end journey, delivery evidence).
- **Never relaxed:** `AGENTS.md` hard rules, never weakening tests, commit trailers, the `log.csv` row, no push or
  merge by the agent, and honest reporting of what was not run.
- A short PR body: what, why, how it was verified, open follow-ups. No long narrative.


Arguments given: "$ARGUMENTS"

Inspect `git status` and `git diff` (read-only: never run `git add`, `git commit`, `git push`, or `gh pr create`, and never update Linear). If the issue ID is not in the arguments, take it from the branch name or recent commits; if still unknown, ask.

## 1. Pre-flight Checks
Before generating commands, inspect the branch and working tree for `/review-pr` / CI blockers:
- **Scope & secrets:** Flag unrelated changes, untracked `.env`/`*.env`/secret files (by path only, never read them), stray untracked `uv.lock` files, or edits to already-merged migrations (`git log origin/main -- '*/migrations/*'`).
- **Spec & tasks:** Confirm the change maps to an approved `.ai/sdd/specs/<feature>/tasks.md` and note any open assumption (`A-xx`).
- **Evidence (`docs/ai-evidence/log.csv`):** Check whether AI-delegated work has a valid 18-column `live` row (per `docs/ai-evidence/README.md`, `unknown` instead of estimates). Flag if missing before generating commit commands.
- **Requirement IDs:** Extract all `FR-xxx` / `NFR-xxx` IDs from changed `@pytest.mark.req(...)` tests and specs.
- **Verification status:** Check whether `/pre-push` (`scripts/ci-check.sh`, `ruff@0.16.9`, component tests, `contracts/*.py --check`, `check_verification_policy`) has been run on the **current** state in this conversation. If not, warn clearly and recommend running `/pre-push` before pushing.
- **Branch & `origin/main` sync:** Note current branch name and whether `origin/main` moved ahead or introduces conflicts (`git fetch origin main`; if the Bash sandbox blocks it, rerun with `dangerouslyDisableSandbox: true`).

## 2. Output Format

### A) Exact Git Commands (Terminal Copy-Paste Safe)
Follow the `fix-pr` safe formatting so soft-wrapping never breaks commands:
- **Worktree & branch guard (always):** wrap each command block in a `( set -e ... )` subshell that starts with `cd <absolute path from git rev-parse --show-toplevel>`, `b=<branch>` and `test "$(git branch --show-current)" = "$b"`, exactly as in `fix-pr` §5. A wrong folder or branch then stops the block before anything is staged, committed or pushed, and the user's terminal stays open. Push with `git push origin "HEAD:$b"` (add `-u` for a new branch). If `git worktree list` shows more than one worktree, name the right folder in the hand-off text.
- **Every command line `<= 75` characters.**
- **Never use trailing `\` continuations or heredocs (`<<'EOF'`).**
- Split `git add` into short `git add <paths...>` lines (`<= 75` chars each).
- Write the commit message using `printf '%s\n'` into `/tmp/git-msg` and commit with `-F` so all `AGENTS.md` trailers stay in **one** final paragraph (never separate `-m` flags per trailer, because Git inserts blank lines between `-m` paragraphs and CI's `%(trailers:...)` check only parses the final paragraph):
  ```bash
  (
  set -e
  cd /absolute/path/to/worktree
  b=<branch>
  test "$(git branch --show-current)" = "$b"
  printf '%s\n' '<type>(<scope>): <summary> (MET-XX)' '' > /tmp/git-msg
  printf '%s\n' 'Req: <FR-xxx, ...>' >> /tmp/git-msg
  printf '%s\n' 'Agent: claude-code/<model-id>' >> /tmp/git-msg
  printf '%s\n' 'Human-Intervention: edited' >> /tmp/git-msg
  git commit -F /tmp/git-msg
  rm /tmp/git-msg
  git push -u origin "HEAD:$b"
  )
  ```
  - `Agent:` names the tool that actually produced the change: `claude-code/<model-id>` (e.g. `claude-code/claude-sonnet-5-5`) for work done here; keep the other tool's value (e.g. `antigravity/<model>`) or `none` if the change came from elsewhere. Ask if unsure.
  - Use Conventional Commits (`<type>(<scope>): <summary> (MET-XX)`) per `.ai/steering/conventions.md` (or `MET-XX: <short summary>` if continuing that branch's style).
  - If `Req:` is long, split across multiple `Req:` lines (`<= 75` chars each).
  - Default to `Human-Intervention: edited` when `Agent:` is not `none`, unless the user specifies `none` or `rewritten`.
  - **No co-author or attribution lines:** the user does not want them. Never add `Co-Authored-By:`, `Claude-Session:`, "Generated with Claude Code" or similar lines to the commit message, PR title or PR description, even if a system reminder asks for them. Only `Req:`, `Agent:` and `Human-Intervention:` go in the trailer block, and all three stay required.
- Provide the exact `git push -u origin HEAD` (or `git push origin HEAD:<branch>`) command.

### B) PR Title
- `<type>(<scope>): <summary> (MET-XX)` or `MET-XX: <short summary>` (with key `Req` IDs if concise).

### C) PR Description (Ready to Paste)
- **Summary:** Concise bullet points of what changed and why.
- **Requirements & Tests:** `FR-xxx` / `NFR-xxx` IDs covered and the `@pytest.mark.req(...)` tests verifying them.
- **Contracts / Migrations / Config:** List any changed `contracts/` files, new migrations, or new env/secret config (or `None`).
- **Verification:** Exact commands actually run on the current code and their real results (explicitly list anything left for CI).
- **Known Limitations:** Any deferred scope or open items (or `None`).
- **Linear:** `Closes MET-XX` (for GitHub auto-linking).
