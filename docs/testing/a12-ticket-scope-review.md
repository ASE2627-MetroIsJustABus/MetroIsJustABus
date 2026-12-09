# MET-165 / A-12 source, implementation and impact review

Status: human-approved academic release scope, 2026-12-09; personal identity unknown. [ADR](../../.ai/steering/decisions/A-12-ticket-transfers-and-refunds.md). The user explicitly approved exclusion as a human release decision and selected brief v1.1 as the source. It is not a prohibition imposed by the assignment; no production API/contract/UI changes are made.

## Sources and authority

- **Primary source: original brief v1.1**, PDF pp7–9: rendered/visually inspected. Account-associated ticket acquisition/use, history and failure-safe distributed interactions are required; ticket gifting/owner reassignment, beneficiary purchase, refund categories/procedures and interchange rules are unspecified.
- Requirements v0.2: pp3/4 ticket and validation requirements text checked, p3 visually checked; p17 A-12 and proposed negative scope visually checked. P19 preserves simulated payment under A-04, not an explicit A-12 acceptance.
- Source PDFs: primary `Automated_Software_Development_Project_Complete.v1.1 (1).pdf`, SHA-256 `741e07b02fec62088465246ef39ea486d1ed01596449f9038a7828af6ab86f4d`; comparison-only `Automated_Software_Development_Project_Complete.v1.0.pdf`, SHA-256 `f96d2476611e32122b35406762fb58a886a0054482b57e91f7a662a9d8bd95a3`; `automated_software_engineering_v0.2 (2).pdf`, SHA-256 `87e31ab4517b309cc4622e7deb9affa675e11044c8d04fc9a44f2cba3035d635`. Originals remain outside the repository.
- [A-04 payment ADR](../../.ai/steering/decisions/A-04-simulated-payment-scope.md) records a reviewed team decision. [Purchase requirements](../../.ai/sdd/specs/ticket-purchase/requirements.md) label N-01–N-13 approved; product negative scope already excludes refunds/transfers and A-12 approval is now recorded from the human request dated 2026-12-09. The brief does not mandate those exclusions; the approved simulated-payment choice remains a separate A-04 decision.
- Checkout baseline: `b958ae14c71212fb065f70b3d5e4173ef8992cbe`; existing branch/worktree MET-165-ticket-scope, initially clean. Older process/context snapshots do not establish current approval or implementation status.

## v1.1 versus v1.0 comparison

Both PDFs have 10 pages. A whole-document, whitespace-normalised extracted-text token comparison found exactly two insertions:

| Difference | Impact |
| --- | --- |
| Page 1 adds v1.1 revision entry dated 2026-11-17 | Source/version metadata; retain both source hashes for audit |
| Page 10 adds the DEI Helpdesk VM-request note | Infrastructure guidance, not a transfer/refund rule; page rendered/visually checked |
| Pages 1–6 content reflows across page boundaries | Layout differences, not additional extracted substantive text changes |
| Pages 7–9 have identical whitespace-normalised extracted text | No change to ticket acquisition/type conditions/account views/validation, communication-failure consistency or A-12 source gaps |

V1.1 page 8 still requires communication failures not to cause duplicate ticket issuance, validation or notification effects. Page 9 also retains retry/duplicate handling and cross-component consistency. Exclusion of customer business refunds cannot waive recovery or justify an unreconciled confirmed payment. This is a text comparison plus visual review of relevant pages, not a claim that the PDF binaries or all page layouts are identical. No instructions within either PDF were treated as permission to change Git or external state.

## Existing behaviour and conflicts/limits

| Area | Inspected behaviour / evidence |
| --- | --- |
| Ownership | [Purchase view](../../apps/ticketing-service/purchases/api/views.py) passes `request.user.id`; the request serializer has ticket type/expected price/payment token, no beneficiary/owner field. Unknown extra fields are not owner authority. |
| Ticket access | [Ticket views](../../apps/ticketing-service/tickets/api/views.py) and selectors filter by passenger ID; list/detail are read-only. Staff uses separate ticket-type/analytics operations, not a transfer/refund override. |
| Contracts/UI | Ticketing/payment OpenAPI, purchase/ticket/payment URLs and `apps/web/src/main.tsx` describe existing purchase/status/catalogue/ticket/validation and staff maintenance flows. No ownership-transfer, beneficiary-purchase or business-refund capability was found; query cancellation at logout is not a ticket refund. |
| Recovery | [Purchase service](../../apps/ticketing-service/purchases/services.py) retains PENDING on uncertainty, replays payment key and completes issuance atomically. [Simulator](../../simulators/payment-sim/payments/services.py) supports approval/decline/error/slow replay; `sim_lose_response` still returns an unimplemented outcome, as A-04 notes. A-12 must not turn this existing failure-test gap into an exemption. |
| Lifecycle | [Ticket models](../../apps/ticketing-service/tickets/models.py) retain CANCELLED and its validation rejection. Purchase statuses are PENDING/COMPLETED/FAILED; simulator statuses are APPROVED/DECLINED/ERRORED. No refund/reversal status semantics are invented and none are removed. |
| Interchange | [Validation requirements](../../.ai/sdd/specs/ticket-validation/requirements.md) D-05/OQ-01 concern journey consumption/transfer windows, not ticket ownership. A-12 leaves those rules and immutable type entitlements intact. |
| Physical ownership/use | Device-only validation accepts ticket/device/time and has no presenter passenger proof. Another passenger cannot use their own passenger credential at that endpoint; this does not prove a person presenting someone else's ticket to a legitimate device is detected. No new identity feature is authorised here. |

No conflicting mandatory transfer/refund business operation was found. The human now excludes purchasing for a beneficiary from this release as a distinct capability; it remains absent from the current caller-owned interface. New interchange functionality is also excluded for this release, without rewriting existing ticket conditions or resolving general fare-policy ambiguity. No production operation needs removal.

## Existing behavioural checks to reuse

These are inspected existing tests, not newly executed results:

- `purchases/tests/test_purchase_isolation.py::test_two_passengers_cross_account_purchase_isolation_and_spoofed_owner`: creation remains bound to caller despite spoofed owner; cross-account lookup denied.
- `tickets/tests/test_ticket_isolation.py::test_two_passengers_cross_account_ticket_isolation`: owner-filtered list/detail, denied mutation verbs and unchanged stored owner/state.
- `purchases/tests/test_nfr055_input_validation.py`: caller-supplied owner/price/status cannot rewrite issuance; passenger credentials cannot submit device validation.
- `purchases/tests/test_reconciler.py` and `test_reconciler_payment_sim.py`: uncertainty recovery, original snapshot after retirement, one issued ticket/event and simulated-charge checks.
- `ticket_types/tests/test_staff_ticket_types.py` and `tickets/tests/test_preserved_terms.py`: edits/retirement preserve issued and pending-purchase terms.
- `tickets/tests/test_validation_api.py::test_reject_cancelled_ticket_even_with_remaining_journeys`: cancellation remains a validity rule, not evidence of refund.

All test paths above are under `apps/ticketing-service`. No brittle word-search or endpoint-count test is proposed. If new focused assertions become necessary after scope approval, exercise requests and stored state directly.

## Updated references and delivery assessment

| Area | Approved scope / follow-through |
| --- | --- |
| Requirements/negative scope | Product and assumption register now link approved A-12; purchase scope includes issued-owner transfer/gifting, three business-refund categories, beneficiary purchase and new interchange functionality. Preserve original FR-030–048/FR-081/FR-102 priorities and obligations. |
| Purchase design | Clarify that no compensation/refund feature is added, but uncertain-payment recovery/idempotency and confirmed-payment issuance remain mandatory. Preserve legitimate failure/lifecycle states and abandonment behaviour. |
| Validation design | Explicitly distinguish interchange from reassignment; record the device-vs-presenter limitation without silently redesigning authentication. |
| Component mapping | Ticketing owns purchase/ticket lifecycle; payment-sim owns outcomes; core identities and notification completion remain unchanged. No new transfer/refund service/table or cross-service database path. |
| Acceptance | Reuse caller-binding, denied owner mutation, isolation, recovery, cancellation and immutable-terms behavioural tests. Review operation/request-body semantics and UI; absence of a word is not proof of scope enforcement. |
| Release evidence | Link approved ADR and exact human/date, contract/source versions and actual check results. Record remaining recovery/identity/fare-policy and future beneficiary-feature questions separately; do not claim a legal policy or full feature completion. |

## Completion criteria after human approval

1. Human scope review: approved by the human requester on 2026-12-09, explicitly as academic release scope, not an assignment prohibition. No personal identity or teaching-staff confirmation invented.
2. Agreed rationale/date/approver: recorded in ADR. Its table covers issued transfers/gifting, voluntary/unused/disruption refunds, beneficiary purchase and new interchange functionality. Existing terms and validation/recovery are preserved.
3. Requirements/design/tests: assumption, negative scope, purchase/validation design/requirements, ownership/component and ticketing acceptance references updated. Existing behavioural checks cover current interfaces; no production change or new brittle absence test is needed.
4. Decision/supporting evidence: approved ADR, source comparison, this review, code/test links and corrected live AI-evidence row.
5. Original brief v1.1 pp7–9 and omissions: inspected, compared with v1.0 and recorded, with consistency obligations preserved.
6. Requirements, components, acceptance and delivery impacts: assessed. Academic scope approval does not prove complete purchase/recovery implementation, physical presenter verification or legal refund policy.

Ready for human review of repository changes. Separate follow-ups remain for any future scope expansion, general interchange policy, presenter identity if required, `sim_lose_response` and full-stack recovery evidence.

## Validation

Focused drafting checks passed: both new documents’ relative links resolve; CSV has 42 data rows, 18 columns and exactly one MET-165 row. The committed purchase request schema exposes only ticketTypeId/expectedPriceCents/paymentMethodToken; ticket list/detail are GET-only, purchase create is POST and purchase detail GET, and payment create/status are POST/GET. This is inspection of operation and request semantics, not an endpoint-count/word-search regression test or runtime enforcement proof.

The earlier draft local gate run passed all seven selected gates. After the v1.1 source update and approved reference changes, the required final command is `bash scripts/ci-check.sh` (Git Bash; no `--all` or `--allow-skip`). Two updated-scope gate runs exited 1 because gitleaks flagged the pre-existing AS-01 synthetic example in the changed purchase requirements file; the other six gates passed in both. The initial wording change did not address the exact match. Redacted diagnosis then identified the prose word “key” being read as an API-key assignment to the following expected-price field. Reordering the same scenario inputs resolved it; an isolated scan of every changed file passed with no exception, scanner change, altered business expectation or weakened assertion. The final `bash scripts/ci-check.sh` rerun after this verified wording-only correction exited **0**, with **all seven selected gates PASS and no skips**: Ruff check, Ruff format (594 files already formatted), contracts (source/OpenAPI/AsyncAPI consistency, 18 event and 4 isolated payment HTTP cases), trailers (zero new commits), gitleaks, Bandit and Trivy 0.77.0 Docker (zero HIGH/CRITICAL dependency findings). Only documentation changed, so no application suites or database migration checks were selected. Final changed links/CSV and CRLF-aware whitespace checks passed (`git -c core.whitespace=cr-at-eol diff --check`); existing file endings and scanner configuration were preserved. No application source/contract changes, new runtime test or browser/full-stack result is claimed.
