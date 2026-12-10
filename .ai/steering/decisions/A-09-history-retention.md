# ADR A-09 — History retention and account deletion

| Field | Record |
| --- | --- |
| Issue | [MET-162](https://linear.app/metroisjustabus-ase/issue/MET-162) |
| Status | Approved for the academic project |
| Approval | Human requester confirmed team agreement and approved the documentation plan in the task conversation on 2026-12-10 |
| Direct requirements | FR-023, FR-103, NFR-056 |
| Related requirements | FR-081, FR-104, FR-105, NFR-027, NFR-057 |

## Context

Requirements Specification v0.2 (section 5, p. 16) leaves the retention period to the team. FR-103 requires
history for schedules, trips, disruptions, tickets, validations, subscriptions and notifications. The course-brief
summary in [MET-80](https://linear.app/metroisjustabus-ase/issue/MET-80) identifies different information
lifecycles and the relevance of historical activity on pp. 7–8. The team's
[review of the original brief](https://linear.app/metroisjustabus-ase/document/original-brief-review-acceptance-and-delivery-checklist-ec2d843827a4)
records that the brief leaves both retention duration and account-deletion policy to the team. A direct check
of pp. 7–9 of the original v1.0 PDF remains pending because the PDF was unavailable during this task.

## Decision

- Keep closed operational history for **12 months after closure**. This gives staff a full annual service cycle
  for historical checks. Current schedules and active records still support live operations. The retention clock
  applies to history, such as a superseded schedule, a completed trip, a closed disruption, or an expired ticket.
  Keep the references and retry records that live operations, in-flight work, or supported replay still need.
- Keep backup copies for **30 days from creation**, including copies held off-host. This preserves a shorter
  recovery window for full snapshots that can contain passenger data. A restore must account for deletions already
  completed since the snapshot before exposing restored data or resuming delivery.
- On approved account deletion, revoke passenger access and remove the passenger's profile and contact data. Preserve
  issued-ticket terms and operational audit history. Remove unnecessary passenger links from retained ticket,
  validation and notification records. Any remaining link that can identify the passenger stays restricted as
  personal data. Account deletion must preserve the references needed for required operational history.

The team chose separate history and backup windows because staff use operational history for a different purpose than
operators use recovery copies. A single short window would limit historical checks. A single long window would extend
retention of full copies with account data.

## Component ownership and follow-up verification

| Owner | Policy impact | Acceptance evidence for follow-up work |
| --- | --- | --- |
| Core backend | Superseded schedules, completed trips and closed disruptions remain interpretable. Core owns account access, sessions and removal of profile and contact data. | FR-103 checks historical reads after a schedule changes or a disruption closes. FR-023 checks that one passenger can delete only their own account and that access ends after deletion. |
| Ticketing | Preserve issued terms, closed ticket and validation history, and references needed for purchase reconciliation and replay. Remove unnecessary passenger links after account deletion. | FR-103 and FR-081 checks confirm retired ticket types and account deletion preserve issued terms and required history. NFR-056 checks inspect remaining links and verify owner isolation. |
| Notifications | Retain ended subscription and notification history under the policy. Stop delivery to deleted accounts and remove unnecessary contact data and passenger links. | FR-103 checks retained history after a subscription ends. NFR-056 checks that a deletion followed by delayed delivery or replay does not restore contact data or send a notification to the deleted account. |
| Occupancy | Keep trip history usable where required by derived records and retain only the identifiers needed for attribution, deduplication and replay. | Verify that expiry preserves needed references and replay does not count a retained validation twice. |
| Operations | Apply the same 30-day window to local and off-host copies. Reconcile completed deletions before a restored service returns to use. | NFR-027 and NFR-056 checks verify a backup expiry boundary and rehearse a restore from a snapshot taken before deletion. |

Verify immediately before, at and after each cutoff. Include an active record, an old record with a live reference,
and in-flight or replayable work in the fixtures. Before implementing, the owning services need approved tasks that
pin the lifecycle timestamps for each record type, the disposition of eligible expired rows and identifiers,
the coordination of deletions, and the restore procedure for applying completed deletions. Use each service's own
interface and storage boundary.

This decision supplies the policy for [MET-80 / FR-103](https://linear.app/metroisjustabus-ase/issue/MET-80),
[MET-22 / FR-023](https://linear.app/metroisjustabus-ase/issue/MET-22) and
[MET-119 / NFR-056](https://linear.app/metroisjustabus-ase/issue/MET-119). Automated expiry, account deletion,
and restore reconciliation require implementation and verification under the follow-up work. When those checks run,
link their results, source revision and deployment evidence to the corresponding issues. The
[backup runbook](../../../docs/operations/backup-and-recovery.md) records the current operational procedure.
