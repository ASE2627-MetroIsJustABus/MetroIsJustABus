# Requirements — Bounded eventual consistency of derived data (NFR-031)

**Component:** cross-cutting (`apps/ticketing-service` → `apps/occupancy-service`; `apps/core-backend` → `apps/notification-service`)
**Status:** Approved (MET-105). Team-approved on 2026-12-10 (`D-EC-1`, `D-EC-2`, and observation points `EC-04`, confirming the 2026-12-09 proposals in §3).
**Baseline:** Requirements Specification v0.2, NFR-031 (Must, source (A)): "Cross-component data (for example occupancy derived from validations, notifications derived from disruptions) may be eventually consistent, with a documented and bounded delay."
**Linear:** [MET-105](https://linear.app/metroisjustabus-ase/issue/MET-105)

The brief (v1.0, pages 8–9) asks for appropriate consistency across component operations. It prescribes **no**
consistency mechanism and **no** delay value. NFR-031 and every number below are team refinements.

---

## 1. Acceptance criteria (Linear)

1. Cross-component derived data has documented consistency semantics and an agreed maximum propagation delay.
2. Occupancy and notification propagation are measured against that bound, and outage and recovery behaviour is documented.
3. The bound and the observation points are agreed, and the normal and outage/recovery paths are measured separately. No bound is presented as prescribed by the brief.

## 2. Requirements

| ID | Requirement | Priority | Source |
|---|---|---|---|
| **EC-01** | The consistency model of each cross-component derived-data flow is documented: owner of the source entity, owner of the derived data, transport, ordering and duplicate semantics, and what a reader sees while the derived data lags (design.md §2). | Must | NFR-031 |
| **EC-02** | **Normal-path bound.** With producer, relay, broker and consumer running, derived data becomes visible at most **30 s** after the commit of the source transaction. This holds for (a) an accepted validation → the occupancy estimate of its attributed trips, and (b) a disruption or network/schedule change → the affected passenger's in-app inbox item. | Must | NFR-031; decision D-EC-1 |
| **EC-03** | **Recovery-path bound.** After a consumer outage, once the recovered consumer is running, every event retained during the outage is processed and its derived data is visible within **60 s**, for the backlog size stated with the measurement. The bound is counted from consumer start, not from the source commit, because a commit-based delay grows with the length of the outage. | Must | NFR-031, NFR-021; decision D-EC-2 |
| **EC-04** | The observation points are fixed (design.md §3). The start point is the source transaction's commit, observed as the producer's `outbox_event.created_at` or, for an external observer, the start of the HTTP request that commits it. The end point is the first moment a reader can see the derived data. Both bounds are measured from these points and the two paths are reported separately. | Must | NFR-031 (criterion 3) |
| **EC-05** | Outage behaviour is documented: source operations keep working (NFR-020), events are retained (NFR-021), duplicates have no second effect (NFR-013, FR-055, FR-066), and the cases where **no** bound holds (dead-lettered events, broker or storage loss) are listed with their recovery path. | Must | NFR-031, NFR-020, NFR-021, principle 5 |
| **EC-06** | A measured result that exceeds a bound is reported as a failure, never hidden. | Must | principle 10, AGENTS.md hard rules |

## 3. Decisions taken for this spec (proposed 2026-12-09, team-approved 2026-12-10)

| ID | Decision | Why | Rejected alternatives |
|---|---|---|---|
| D-EC-1 | One normal-path bound of **30 s** for both flows. | Same value as the notification target already proposed in product.md (Success Metrics) and NFR-042. It covers the 1 s relay poll plus the occupancy retry ladder (1 s + 5 s + 15 s = 21 s) with margin (design.md §4). | Occupancy 60 s or 5 min: easier to meet, weaker evidence, and two numbers to explain. |
| D-EC-2 | Recovery bound: retained backlog drained within **60 s** of the recovered consumer starting. | Gives a testable number without tying it to outage length. | The normal bound counted from restart (does not scale with backlog); no recovery number (does not meet criterion 2). |
| D-EC-3 | Scope of this change: this spec, measurement tests and evidence. No change to consumer, relay or retry behaviour. | The gaps found (design.md §6) need their own requirements and owners. | Fixing the gaps here (scope creep, principle 12). |

## 4. Out of scope

- Strong consistency of ticket state and validation records: NFR-030, [decision record](../../../docs/decisions/nfr-030-ticket-validation-consistency.md).
- Purchase `PENDING` resolution bound: PUR-NFR-12 in the ticket-purchase spec (5 min after payment-sim is reachable).
- E-mail delivery time to a mailbox. SMTP acceptance does not measure recipient delivery (product.md).
- Load and capacity targets. The 30 s / 60 s values are measured on the workloads stated in the evidence, not on an approved nominal load (product.md, Success Metrics).
