---
name: standup
description: >-
  Read-only start-of-session standup. Checks local git/worktree/remote sync,
  open GitHub PRs, and active Linear issues, then recommends the top 1-2 tasks
  to work on next. Use when the user asks for a standup or asks what to work on
  next.
---

# Standup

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
- Rank tasks by delivery value: PRs closest to merge first, then work on the demo path. Say what to cut.


Do a fast, read-only standup before picking a task. Never edit files, commit, push, merge, or update Linear. If the Bash sandbox blocks `git fetch` or `gh` (network), rerun that command with `dangerouslyDisableSandbox: true`.

## Steps

1. **Git, worktrees & remote sync:**
   - Run `git status -sb` and `git worktree list` to spot uncommitted work, active worktrees, or leftover branches (e.g. `../review-<PR>` worktrees from `/review-pr full`).
   - Run `git fetch origin`, then check `git rev-list --left-right --count HEAD...@{u}` and divergence against `origin/main` (`git rev-list --left-right --count HEAD...origin/main`).
2. **Open PRs (GitHub):**
   - Derive `<REPO>` from `git remote get-url origin` and run `gh pr list -R <REPO> --state open --json number,title,headRefName,isDraft,reviewDecision,author --limit 20`. Flag any open PR needing review fixes or rebase/merge with `main`.
3. **Linear active issues:**
   - Use the Linear MCP tools (load them with `ToolSearch` if they are deferred): `mcp__claude_ai_Linear__list_issues` with `assignee: "me"` (states `In Progress`, `In Review`, `Todo`), `mcp__claude_ai_Linear__list_cycles` for the current cycle, and `mcp__claude_ai_Linear__get_issue` for priorities and blocking relations of the top candidates. Follow `hasNextPage` cursors if needed.
4. **Spec readiness check (for top candidates):**
   - Check whether the corresponding feature under `.ai/sdd/specs/<feature>/` has approved `tasks.md` items and whether any open assumption (`A-xx` / principle 11) blocks coding.
5. **Recommend next tasks:**
   - Present a concise status snapshot (git/worktrees, open PRs, active Linear issues).
   - Recommend the top **1–2 tasks** to tackle next, explaining why (priority, unblocked, PR waiting) and naming the concrete next step: plan mode (Shift+Tab) for open-ended design, `/implement-issue MET-XX`, `/fix-pr <PR>`, or `/review-pr <PR>`.
