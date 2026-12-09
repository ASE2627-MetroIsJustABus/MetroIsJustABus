# MET-164 / A-11 source, implementation and impact review

Status: access/data policy approved by the human requester on 2026-12-09; personal identity unknown. Approval does not extend to an algorithm or FR-053 completion. [Draft decision](../../.ai/steering/decisions/A-11-public-expected-crowding.md). No API, permission, algorithm, fixture or production UI changes are made in this decision task.

## Source distinctions

| Evidence | What it establishes |
| --- | --- |
| Original brief v1.0, PDF pp7–9 | Staff occupancy/capacity and conditional passenger use; no anonymous policy, field split, mapping thresholds, historical/sampling/freshness parameters or public route. Pages rendered and visually inspected. |
| Requirements v0.2, PDF p5 | FR-053 is Should, a historical same-line/time/day-type expected crowding level. FR-052 staff analytics, FR-054 staff capacity configuration and FR-056 estimation honesty remain distinct. Page visually inspected. |
| Requirements v0.2, PDF pp2/16 | FR-009 trip-detail estimate (p2 text checked); A-11 visitors/passengers working assumption (p16 rendered/visually checked). This starting assumption is not approved public policy. |
| A-03 / A-07 records and occupancy specs | ADR headings still say Proposed; bodies and later spec/review language say confirmed/adopted. This inconsistency is recorded, not silently resolved or used to invent approval. |
| Existing implementation | Staff APIs, aggregates and attribute-weight refresh exist; they do not prove FR-053 public forecasts or an approved exposure policy. |
| Approved A-11 policy | The human selected “Approve this access/data policy only” in this chat on 2026-12-09: same public view for visitors/passengers; no numerical operational or personal records; separate staff surface; explicit UNKNOWN/STALE and historical-estimate labelling. Numerical algorithm/reliability rules and A-03 provenance remain prerequisites. |

Source versions: `Automated_Software_Development_Project_Complete.v1.0.pdf`, SHA-256 `f96d2476611e32122b35406762fb58a886a0054482b57e91f7a662a9d8bd95a3`; `automated_software_engineering_v0.2 (2).pdf`, SHA-256 `87e31ab4517b309cc4622e7deb9affa675e11044c8d04fc9a44f2cba3035d635`. Original PDFs remain outside the repository. Checkout baseline: `b958ae14c71212fb065f70b3d5e4173ef8992cbe`.

## Actual implementation inspected

- [Occupancy URLs](../../apps/occupancy-service/occupancy/api/urls.py) expose domain data only under `staff/`; [views](../../apps/occupancy-service/occupancy/api/views.py) all declare `IsStaff`, implemented in [permissions](../../apps/occupancy-service/common/permissions.py). Health/schema routes are not a public crowding feature.
- [Response serializers](../../apps/occupancy-service/occupancy/api/serializers.py) include numeric capacity, estimatedBoardings/estimatedAvailableCapacity and attribution counts/confidence. Their existence does not authorise public exposure. The [OpenAPI contract](../../contracts/openapi/occupancy.v1.json) describes staff operations; no expected-crowding public operation was found.
- [Selectors](../../apps/occupancy-service/occupancy/selectors.py) pair trip/date estimates with projection completeness and attribution uncertainty. [Services](../../apps/occupancy-service/occupancy/services.py) implement estimation and `refresh_historical_demand_weights`: optional since/until filters and stop/line/UTC-hour weights. This is attribution input, not a same-day-type public forecast, reliability filter or approved historical window.
- [Web app](../../apps/web/src/main.tsx) currently covers account, purchase/catalogue and inbox flows. No trip-crowding screen, occupancy client or generated occupancy types were found in `apps/web/src`. AGENTS/older working-agreement statements that the web app or occupancy code do not exist are stale; source files take precedence for implementation facts.
- [Ownership design](../../.ai/sdd/specs/domain-data-ownership/design.md) names HistoricalCrowding conceptually, and [ownership evidence](nfr-032-entity-ownership.md) says it is not implemented. DATA-01 is a small functional fixture set, not a historical forecasting dataset. No public historical-crowding factory/approved class mapping was found.
- [Occupancy specs](../../.ai/sdd/specs/occupancy/requirements.md) and [tasks](../../.ai/sdd/specs/occupancy/tasks.md) previously gated OCC-07/MET-44 on A-11. The policy links now record approval separately from pending feature work; OCC-08 identifies E2E-04/MET-181 deployment/trip integration work. No completed E2E-04 evidence report or executable FR-053 public test was found in the inspected checkout. Tracker status was not accessed or changed.

## Updated artifacts and remaining acceptance/delivery work

| Area | After access-policy approval / remaining feature work |
| --- | --- |
| Requirements | Assumption register, product and occupancy OCC-REQ-07 now link the approved A-11 policy. FR-053 remains Should; FR-009/FR-056 distinctions and unimplemented forecast status are preserved. |
| A-03 / historical model | Preserve attribution/uncertainty; resolve approval provenance separately. Define historical window, same-line/time/day-type grouping, sufficiency, privacy suppression, freshness and class boundaries in approved FR-053 tasks. |
| Ownership/component mapping | Domain-data-ownership and component-boundaries now link A-11: occupancy owns aggregates/public DTO; core owns trip identity/calendar; web consumes a safe contract. Ownership remains unchanged. |
| API / contract | Occupancy design/tasks/review link a separate future public allowlisted serializer/route. Visitor and passenger responses must match for the same public trip/date; staff numeric routes keep staff auth. Exact fields/naming remain contract review work. |
| UI | Add upcoming-trip historical label plus explanation, date/time basis and unknown/stale/unavailable states; no fake empty/LOW state or live-capacity wording. No public operational totals. |
| Existing regression evidence | Reuse `test_capacity_and_estimates.py`, `test_estimate_presentation.py`, `test_staff_analytics.py` and `test_capacity_configuration.py` for staff access/estimate honesty. Their current tests do not establish FR-053. |
| New role/serialization checks | Anonymous and passenger get the same safe public DTO; passenger/anonymous cannot access staff counts or writes; staff keeps authorised detail; no identity/event/validation/journey/count fields in public body, nested payloads or errors. |
| Historical acceptance | Same line/time/day type examples and differing cohorts; missing/insufficient/cold-start/capacity-absent inputs -> UNKNOWN; stale/unavailable -> explicitly labelled, never zero; class boundaries only after approved mapping. Synthetic fixtures need no actual personal data. |
| E2E-04 / MET-181 | Verify validation event -> deduplicated attribution -> historical forecast -> safe visitor/passenger UI, plus stale/outage and staff isolation, after actual feature/deployment prerequisites exist. Capture commit/image/contract revisions, safe payloads and UI evidence, not invented screenshots/results. |

## Completion criteria after policy approval

1. Human review: complete for the access/data policy. The human requester explicitly selected “Approve this access/data policy only” on 2026-12-09; no personal identity or team-wide/teaching-staff confirmation is inferred. External clarification remains appropriate if the conditional brief must mean a different disclosure policy.
2. Agreed decision/rationale/date: recorded in ADR. History/sample/freshness/classification and unresolved A-03 approval remain open, not silently adopted.
3. Requirements/design/tests: assumption register, product, occupancy requirements/design/tasks/review and component/data ownership references updated within the approved scope. Existing role/serialization code and tests unchanged; future public role/privacy/unknown/stale cases are specified above, not claimed executed.
4. Decision/supporting evidence: ADR and this audit linked, with code/contract/test references and AI-evidence row.
5. Brief pp7–9 and omissions: inspected and recorded with source hashes.
6. Requirements, components, acceptance and delivery impacts: assessed above; A-11 policy closure does not complete FR-053 or E2E-04.

A-11 access/data decision is recorded and ready for human review of these repository changes. FR-053/MET-44 algorithm, historical dataset/reliability, safe public contract, trip consultation UI and tests remain follow-up. E2E-04/MET-181 requires actual deployment and interaction evidence; no substitute result is invented here.

## Validation

Focused source checks passed: all nine occupancy domain view classes declare `IsStaff`; the committed occupancy contract contains only staff domain paths plus schema, and no public expected-crowding operation. These AST/contract inspections are not newly executed runtime RBAC tests. Draft local links and CSV structure passed (42 data rows, 18 columns, exactly one MET-164 row). No production source, serializer, permission, contract or fixture changed.

Required local command: `bash scripts/ci-check.sh` (Git Bash on Windows; no `--all` or `--allow-skip`). Result: **exit 0; all seven selected gates passed, no skips**.

| Gate | Actual result |
| --- | --- |
| Ruff check | PASS |
| Ruff format check | PASS; 594 files already formatted |
| Contracts | PASS; source/schema/OpenAPI/AsyncAPI drift checks, 18 event cases, 4 isolated payment HTTP cases and producer probes |
| Commit trailers | PASS; zero new commits in origin/main..HEAD |
| Gitleaks | PASS; no leaks in range or uncommitted changes |
| Bandit | PASS at configured high severity/confidence |
| Trivy 0.77.0, Docker | PASS; zero HIGH/CRITICAL dependency findings |

Only documentation changed, so the script selected no application suites or database migration checks. No runtime role tests are claimed. Final changed-link/CSV/source checks and a changed-file gitleaks rescan cover subsequent approval/evidence annotations. Existing tracked-file line endings are preserved; the whitespace check uses `git -c core.whitespace=cr-at-eol diff --check` to recognise existing committed CRLF without altering Git configuration. No deployment, full-stack benchmark or new API feature was run.
