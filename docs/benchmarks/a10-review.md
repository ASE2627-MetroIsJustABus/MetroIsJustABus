# MET-163 / A-10 source review and impact assessment

Dataset and offered-load profile approved on 2026-12-08 by the human requester acting for the team (personal identity unknown). The [ADR](../../.ai/steering/decisions/A-10-network-size-and-performance-load.md) records the exact limited approval; [a10-profile.json](a10-profile.json) is the authoritative numerical configuration. Latency/error thresholds, real-world demand and performance compliance were explicitly excluded.

## Sources actually inspected

| Source | Evidence / authority |
| --- | --- |
| Course brief v1.0 | Local `Automated_Software_Development_Project_Complete.v1.0.pdf`, pages 7–9 visually checked; SHA-256 `f96d2476611e32122b35406762fb58a886a0054482b57e91f7a662a9d8bd95a3`. Functional/distribution/test expectations, no numerical scale/load or performance threshold. |
| Team requirements v0.2 | Local `automated_software_engineering_v0.2 (2).pdf`, section 3.5 p11, A-10 p16, team review p20 visually checked; SHA-256 `87e31ab4517b309cc4622e7deb9affa675e11044c8d04fc9a44f2cba3035d635`. Should/proposed targets, not teaching-staff numerical requirements. |
| Repository baseline | `b958ae14c71212fb065f70b3d5e4173ef8992cbe`; existing MET-163 worktree. |
| Steering | Product success metrics proposed; principle 11 requires human resolution. A-04 approves simulated payment; A-06 covers IN_APP/sandbox EMAIL. Neither approves A-10 load. |
| Functional fixtures | [DATA-01](../../tests/fixtures/data01/README.md): small deterministic owner-native fixtures, not a scalable network generator; preserve their clock/UUIDs/reset safeguards. |
| Performance material | [Notification benchmark](notification-latency.md), `apps/notification-service/notifications/benchmarks.py`, its tests and `measure_notification_delay`. No complete distributed load script found; k6 is named in the stack. |
| Infrastructure | `deploy/stack/dev.yml` and `tests/system/distributed-architecture.compose.yml`; no established VM CPU/RAM or resource budget. |

PDF originals remain outside the repository; hashes identify versions without copying course documents or unrelated files.

## Existing measurements and limits

The notification document reports historical handler timings: 100 subscribers / five events, p95 approximately 58.7 ms; 200 subscribers / three events, p95 approximately 115.3 ms. These are **reported historical results**, not measurements made in MET-163. No reproducible machine specification or raw end-to-end trace accompanies them.

The code directly times `handle_event_message`, bypassing producer transaction, relay, broker and HTTP inbox visibility. Three/five event samples and logging-only EMAIL cannot establish all-recipient producer-commit-to-delivery delay or SMTP acceptance. Existing below-30-second handler tests are narrow checks, not full NFR-042 evidence. The document now carries an explicit limitation and no longer claims the end-to-end target was confirmed; historical handler observations remain available. No target was lowered.

## Affected references and remaining implementation prerequisites

| Area | Follow-through |
| --- | --- |
| Requirements | ADR quotes actual NFR-040–043; product steering links the approved dataset/load while leaving targets proposed. No new timing interpretation is approved. |
| Assumption register | A-10 now links the observed approval/status/date; unrelated assumptions remain open. |
| Validation spec | Requirements OQ-06, design and deferred performance task link the decision. TV-NFR-01 remains provisional; threshold/peak scope were not approved. |
| Ticketing acceptance | MET-109 links the load decision, stays Planned and explicitly awaits metric/threshold confirmation. |
| Core backend | Network/calendar/history conditioning; real staff changes and producer commit timestamps; no new calendar overlap policies. |
| Ticketing/payment | Fresh validation draws, simulated purchases, owner-native history and idempotency/correctness reconciliation; no new purchase SLO. |
| Notification | Expected recipients/channels and complete delay instrumentation; real SMTP sender remains an implementation prerequisite. |
| Occupancy | Existing TicketValidated consumer adds background load; keep its established attribution, with no A-03 decision invented. |
| Web/infrastructure | Record actual ingress, resource/replica/worker configuration and co-location; no deployment change or production-capacity claim. |
| DATA-01 | README links the separate performance profile; fixtures, IDs, clock and isolation safeguards are unchanged. |
| Tests/configuration | One JSON profile and eight focused pytest cases check arithmetic, cardinalities, phase integrals and approval scope. No load or latency assertion. Full generator/k6/SMTP implementation remains outside this ticket. |
| Delivery evidence | Revision/dataset hash, machine/container metadata, full phase distributions, dropped arrivals, all expected effects/channels, backlog/recovery and raw result links before any pass claim. |

## Completion criteria

1. Human/team review: completed by explicit human approval in this chat on 2026-12-08, limited to dataset/offered load. Staff clarification is not required for this bounded academic profile; seek it if external representativeness or mandated acceptance interpretation becomes necessary.
2. Agreed decision/rationale/date: recorded in ADR and manifest; personal identity remains unknown. No teaching-staff sign-off invented.
3. Affected requirements/design/tests: linked and updated within approval scope. Acceptance targets and performance implementation remain unresolved/unverified, as expressly required by the approval.
4. Decision/supporting evidence: ADR, profile, this audit, approved follow-through tasks and consistency checks are linked. CI results are recorded below.
5. Brief pages 7–9 and numerical omissions: checked and recorded; source hashes above identify the inspected PDFs.
6. Requirement, component, acceptance and delivery impacts: assessed above; dataset approval is not satisfaction of NFR-040–043.

## Focused checks

Command: `uv run --no-project --python 3.13 --with pytest python -m pytest tests/performance/test_a10_profile.py -q -o 'markers=req: Requirement traceability'`.

Initial result: seven passed, one failed. The new calendar check exposed a defect in the draft's no-overnight implication: final weekday arrival is 00:01 next day. The check incorrectly asserted a pre-midnight end, which was not an approved constraint. It now verifies the actual rollover and requires an explicit unresolved infrastructure/model prerequisite; approved departure times/counts were preserved. Generator implementation must resolve representation against A-01 before use. Weekend final arrival is 23:52.

Final focused result: **8 passed in 0.08 s**. Integrated fresh-ticket draws are 6,000 baseline / 14,160 peak, within the approved pool. These are configuration calculations, not measured system throughput. No performance benchmark ran.

Run the focused checks explicitly: the existing local CI script does not automatically select `tests/performance`. This decision task does not modify pipeline jobs or add a new load platform.

## Local CI gates

Command: `bash scripts/ci-check.sh` (Git Bash on Windows; no `--all` or `--allow-skip`). **All seven selected gates passed**, exit 0:

| Gate | Actual result |
| --- | --- |
| Ruff check | PASS |
| Ruff format check | PASS; 596 files already formatted |
| Contracts | PASS; generated artifacts match, event/HTTP/AsyncAPI checks passed |
| Commit trailers | PASS; zero new commits in origin/main..HEAD |
| Gitleaks | PASS; no leaks in the commit range or uncommitted changes |
| Bandit | PASS at the configured high-severity/high-confidence gate |
| Trivy 0.77.0 (Docker) | PASS; no HIGH/CRITICAL dependency findings |

No scanner was skipped. No service code changed, so the script did not select application suites or database migration checks. Full-stack Compose, image build, deployment and performance tests were not run. The separate eight-case consistency suite above covers the new profile tests.

New/changed relative Markdown links and the CSV structure passed validation. Existing tracked-file endings are preserved. Plain `git diff --check` flags carriage returns on newly changed lines in files already committed with CRLF; `git -c core.whitespace=cr-at-eol diff --check` checks the same diff with CRLF recognised as line endings, without changing repository configuration or normalising unrelated lines.

Remaining benchmark prerequisites: an owner-native scalable generator, explicit overnight representation for the 00:01 final arrival, real SMTP delivery, isolated measured machine/resource configuration, latency/statistic/error/recovery acceptance decisions and actual end-to-end runs. No performance requirement is marked satisfied.
