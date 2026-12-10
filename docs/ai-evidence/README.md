# AI evidence log

`log.csv` records every task delegated to an AI tool or agent, so AI use in this project is auditable (NFR-110 to NFR-114, "AI-Assisted and Agentic Engineering" in the project statement). One row per delegated task. Commit trailers (`Agent:`, `Human-Intervention:`, see `.ai/steering/conventions.md`) link individual commits to this log.

When human intervention is required, and the interventions recorded so far: [human-intervention.md](human-intervention.md).

AI use per lifecycle phase (requirements to deployment), its validation and how delegation changed: [lifecycle.md](lifecycle.md).

Per-member contributions snapshot and the recording, review and redaction practice: [contributions.md](contributions.md), [recording-practice.md](recording-practice.md).

Independent validation controls and the register of validated AI artefacts with their defects (NFR-112): [validation-register.md](validation-register.md).

Quantitative process evidence from log.csv, commit trailers, CI runs and PR reviews, with a critical analysis (NFR-114): [process-evidence.md](process-evidence.md).

## Format

- UTF-8, comma-separated, first line is the header. Quote a field with `"` when it contains a comma, a quote or a line break.
- Inside a field, separate multiple values with `;` (for example `FR-041;FR-042`).
- A value that is not known is written as `unknown`. Never leave a field empty and never estimate.

## Columns

| Column | Meaning | Allowed values |
|---|---|---|
| `date` | Day the task was delegated | `YYYY-MM-DD` |
| `member` | Team member who delegated and owns the result | GitHub handle |
| `task_id` | Tracker issue the task belongs to | Issue key (for example `MET-31`) or `unknown` |
| `req_ids` | Requirement IDs the task addresses | IDs separated by `;` (for example `FR-041;NFR-030`) |
| `activity` | Kind of work | `requirements`, `design`, `code`, `test`, `infra`, `docs`, `review`; combine with `+` (for example `infra+docs`) |
| `tool` | AI tool used | Tool name (for example `claude-code`, `copilot`) |
| `model` | Model used | Model ID as reported by the tool, or `unknown` |
| `delegated_task` | What the AI was asked to do | Short free text |
| `autonomy` | How much the AI did | `L1` AI suggested, human wrote; `L2` AI produced, human edited; `L3` AI produced end to end, human only reviewed |
| `human_intervention` | What the human did to the AI output | `none`, `edited`, `rewritten` |
| `validation` | How the result was checked | `tests`, `ci`, `review`, `manual`; combine with `+` (for example `tests+review`) |
| `validation_result` | Outcome of that validation | `pass`, `fail`, `partial` |
| `defects_found` | Defects found in the AI output during validation | Integer `>= 0` |
| `rework_iterations` | Extra rounds needed after the first output | Integer `>= 0` |
| `human_minutes` | Human time spent on prompting, review and rework, measured | Integer minutes |
| `pr_or_commit` | Where the result lives | PR URL or number, or commit SHA |
| `recorded` | When the row was written | `live` (during or right after the task), `retroactive` (later) |
| `notes` | Anything a reviewer needs to interpret the row | Free text |

Every column accepts `unknown` when the value is genuinely not known.

## Rules

- Write the row `live` whenever possible, and update it when review or rework changes a value (for example `human_intervention`, `defects_found`).
- A `retroactive` row must link to a real artifact in `pr_or_commit` or `notes`: a commit, a PR, a spec review or a transcript. A retroactive row without such a link is not allowed.
- Retroactive rows must not present estimated numbers as measured. If a number (minutes, defects, iterations) was not measured at the time, write `unknown`.
- The log is append-only in spirit: correct a value by editing the row in a commit whose message explains the correction, never by deleting rows.
