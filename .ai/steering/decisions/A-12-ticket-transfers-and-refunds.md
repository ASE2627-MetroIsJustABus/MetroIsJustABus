# ADR A-12 - Exclusion of issued-ticket transfers and business refunds

| Field | Record |
| --- | --- |
| Issue | MET-165 / A-12 |
| Status | Human-approved academic release-scope exclusion |
| Draft date | 2026-12-09 |
| Approver / approval date | Human requester in this task chat (personal identity unknown) / 2026-12-09 |
| Direct requirements | FR-030–037, FR-081, FR-102 |
| Preserved related requirements | FR-040–048, FR-103, NFR-013, NFR-015, NFR-022, NFR-030, NFR-050, NFR-056 |
| Supporting review | [Source, implementation and acceptance review](../../../docs/testing/a12-ticket-scope-review.md) |

## Context and source distinctions

A-12 asks whether passengers can transfer or refund tickets; its working assumption is “Out of scope for now.” The human requester explicitly instructed on 2026-12-09 to record the exclusions as a human-approved academic release-scope decision using brief v1.1. That message, not earlier negative scope or absent endpoints, is the approval evidence. No team-wide or teaching-staff approval is inferred.

The authoritative original brief for this decision is **v1.1**, PDF pp7–9. Page 7 requires ticket acquisition, account-associated ticket views, ticket-type conditions and validation; page 8 retains communication-failure consistency and prevention of duplicate ticket/validation/notification effects. Page 9 additionally requires retries/duplicate handling and multi-component consistency. It does not specify gifting, owner reassignment, purchasing for a beneficiary, refund eligibility or procedure, reimbursement for unused/disrupted tickets, financial reversal APIs or interchange fare rules. Silence is not a teaching-staff exemption or a statement that real-world refund rights do not exist.

Requirements v0.2 PDF p17 explicitly lists A-12 and the negative scope as proposed. Ticket catalogue/purchase/lifecycle requirements FR-030–037 (p3) and validation FR-040–048 (p4) remain intact. [A-04](A-04-simulated-payment-scope.md) records the separately accepted simulated-payment choice and approved purchase retry/recovery rules; it does not by itself approve A-12. Purchase N-01–N-13 are labelled approved in the feature requirements; validation interchange D-05/OQ-01 remains a distinct provisional rule.

## Approved academic release-scope decision

For the current academic course-project release, exclude both passenger-facing and staff-facing **business** operations below:

| Operation | Exact approved release exclusion |
| --- | --- |
| Transfer an issued ticket | Reassign its account owner, gift an already issued ticket, hand it over through an ownership-change workflow, or expose an equivalent staff override/transfer endpoint |
| Buying for another person | Purchase-for-beneficiary or pre-issuance gifting workflow; current purchases remain caller-owned |
| Additional interchange functionality | Adding new connection/transfer-window entitlements or a new interchange rules engine; existing ticket-type conditions and validation behaviour remain intact |
| Voluntary refund | Return all or part of the simulated purchase payment at a passenger/staff request |
| Unused-ticket refund | Return payment because an issued ticket was unused or only partly used |
| Disruption refund | Return payment because a service was delayed, cancelled, diverted or otherwise disrupted |

No refund eligibility engine, monetary reimbursement, credit/voucher substitute, transfer ledger or placeholder endpoint is introduced. This describes release scope, not law, financial rights, operator policy or a teaching-staff waiver. Reconsider scope explicitly before real payment, an external operator commitment or any future business requirement requiring these capabilities.

### Distinctions left separate

- **Interchange/connecting-journey rights:** a passenger changing buses or making a second validation is not changing ticket ownership. This release excludes adding new interchange functionality; it must not remove rights already included in an issued ticket's immutable terms or invent a resolution of the fare-policy ambiguity (D-05/OQ-01). Existing terms and validation rules remain unchanged; later interchange features require a new scope/rule decision.
- **Buying for another person:** the current purchase API issues to the authenticated caller and has no beneficiary input. The human approval now excludes purchase-for-beneficiary/gifting-before-issue from this release as well. This is a separate capability from changing an issued owner, not a prohibition in the assignment. Reconsideration needs an explicit future scope decision and owner/privacy contract.
- **Ticket CANCELLED:** an invalid lifecycle state and validation rejection reason, not proof of a refund or exposed cancellation business operation. Keep its semantics and rejection tests. Trip/disruption cancellation and client request/query cancellation are different again.
- **Payment decline/error:** simulator DECLINED means no approved charge; ERRORED is a retry/recovery state. Purchase FAILED records a definitive unsuccessful purchase, not a refunded completed purchase. No cancellation/reversal/refund operation was found in the inspected simulator contract; do not remove legitimate statuses or future technical correction mechanisms based on their names.

### Obligations explicitly preserved

1. A confirmed simulated payment must reconcile to exactly one issued ticket and its confirmation/outbox intent. Timeouts, lost responses and ambiguous outcomes remain pending and recover with the same purchase-derived payment key; never convert an uncertain charge to FAILED just because refunds are excluded.
2. Prevent duplicate charges, ticket issuance, validations and other logical effects on retries/redelivery. Excluding a customer refund workflow does not excuse a consistency defect or prevent a separately designed technical repair if one is needed.
3. An abandoned client request can still complete through reconciliation. No voluntary refund capability is implied, but recovery/notification obligations remain.
4. Purchase owner comes from verified authentication, not body/query input. Retain owner-filtered ticket/purchase/history access, immutable issued terms and lifecycle history. A passenger must not gain access to another person's ticket or acquire a use/transfer entitlement through owner spoofing.
5. The existing validation API authenticates a **validator device**, not the human presenting the ticket. It receives ticket/device/time, with no passenger identity proof. Existing tests can prove passenger API isolation and refusal of passenger credentials at validation; they cannot establish physical presenter-to-owner identity. This is a separate limitation requiring a scoped identity/validation decision if that assurance is required. A-12 neither weakens nor invents it, and does not authorise ticket sharing.
6. Staff ticket-type edit/retirement must preserve previously issued terms, prices and historical records, including purchases that finish after retirement. No ownership, payment or lifecycle migration is needed for this decision.

## Impacts, approval evidence and future reconsideration

No exposed transfer/refund operation or mandatory requirement demanding one was found in the inspected implementation/contracts/UI. Existing lifecycle/recovery capabilities are preserved; nothing is proposed for removal. Ticketing retains purchase/ticket ownership and reconciliation, payment-sim owns simulated outcomes/idempotency, core owns identities, web presents existing caller-owned purchase/list flows, and notification carries genuine purchase completion. No cross-service database access or new service is needed.

On 2026-12-09 the human requester stated that transfers, gifting, refunds, purchase for another person and interchange rules are unspecified in v1.1 and instructed: **“Record their exclusion as a human-approved academic release-scope decision, not a prohibition imposed by the assignment.”** Approval is recorded for the precise current-release exclusions above, with existing ticket-type conditions, validation, payment recovery and data isolation preserved. Personal identity is unknown. This record neither establishes legal refund rights nor invents a teaching-staff exemption.

Affected references now link this decision: product negative scope, A-12 assumption register, purchase requirements/design, validation scope clarification, ownership/component mapping and ticketing acceptance planning. Existing behavioural isolation/owner-spoofing, retirement, cancellation and reconciliation tests remain relevant; no test or legitimate capability is removed and no production implementation/contract changes are required.

Reopen A-12 before real payments, beneficiary purchases, ownership reassignment, refund/credit operations, new interchange entitlements or an external operator requirement. Separate limitations remain: physical presenter identity is not verified by the device API; the lost-response simulator case and end-to-end recovery evidence require their own work. Scope approval is not proof of full purchase/recovery feature completion.

## v1.1 source update and differences from v1.0

The inspected v1.1 file is `Automated_Software_Development_Project_Complete.v1.1 (1).pdf`, SHA-256 `741e07b02fec62088465246ef39ea486d1ed01596449f9038a7828af6ab86f4d`. Pages 7–9 were rendered/visually inspected and have identical extracted text to v1.0 after whitespace normalisation. The whole-document token comparison finds two additions only: the v1.1 revision entry dated 2026-11-17 on page 1 and the DEI Helpdesk VM-request note on page 10. Earlier pages reflow, but no additional extracted substantive text changes were found. Neither addition changes A-12 or weakens page 8 consistency. The linked review retains both hashes and comparison limits.
