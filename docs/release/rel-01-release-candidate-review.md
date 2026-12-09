# Final Release Candidate & Requirement Coverage Review (REL-01)

- **Linear Issue:** [MET-187](https://linear.app/metroisjustabus-ase/issue/MET-187)
- **Candidate Commit:** `fa325ee`
- **Gate Verdict:** **BLOCKED**

---

## 1. Requirement & Evidence Coverage Snapshot

- **Requirements with `@pytest.mark.req(...)` tests:** 90
- **Requirements referenced in verification/benchmark/deploy docs:** 69
- **Assumption decisions with repository records:** 10 / 14
- **Pending Must (M) requirements in traceability matrix:** Pending (`docs/traceability/matrix.csv` not yet merged from MET-173)

---

## 2. Assumption Decisions (`A-01` to `A-14`)

| Decision | Repo Record | Files |
|---|---|---|
| A-01 | Recorded | `.ai/steering/decisions/A-01-schedule-variants.md` |
| A-02 | Recorded | `.ai/steering/decisions/A-02-disruption-sources.md` |
| A-03 | Recorded | `.ai/steering/decisions/A-03-boarding-attribution.md` |
| A-04 | Recorded | `.ai/steering/decisions/A-04-simulated-payment-scope.md` |
| A-05 | Recorded | `docs/decisions/a05-a13-validation-input-context.md` |
| A-06 | Recorded | `.ai/steering/decisions/A-06-notification-channels.md` |
| A-07 | Recorded | `.ai/steering/decisions/A-07-staff-roles.md` |
| A-08 | Pending | — |
| A-09 | Pending | — |
| A-10 | Pending | — |
| A-11 | Pending | — |
| A-12 | Recorded | `.ai/steering/decisions/A-12-ticket-transfers-and-refunds.md` |
| A-13 | Recorded | `docs/decisions/a05-a13-validation-input-context.md` |
| A-14 | Recorded | `.ai/steering/decisions/A-14-identity-edit-limits.md` |

---

## 3. Integrated Journeys & Verification Evidence

- `docs/testing/a12-ticket-scope-review.md`
- `docs/testing/data01-deterministic-fixtures.md`
- `docs/testing/e2e-05-subscriptions-disruptions-notifications.md`
- `docs/testing/e2e-06-notification-outage-recovery.md`
- `docs/testing/e2e-07-staff-auth-and-passenger-isolation.md`
- `docs/testing/fr-004-published-schedules.md`
- `docs/testing/fr-093-disruption-propagation.md`
- `docs/testing/nfr-001-distributed-architecture.md`
- `docs/testing/nfr-002-component-boundaries.md`
- `docs/testing/nfr-003-independent-components.md`
- `docs/testing/nfr-004-private-interfaces.md`
- `docs/testing/nfr-010-sync-async.md`
- `docs/testing/nfr-012-timeouts.md`
- `docs/testing/nfr-013-retry-safety.md`
- `docs/testing/nfr-022-duplicate-effects.md`
- `docs/testing/nfr-032-entity-ownership.md`
- `docs/testing/nfr-050-authz-matrix.md`
- `docs/testing/nfr-053-service-authentication.md`
- `docs/testing/nfr-055-security.md`
- `docs/testing/nfr-063-errors.md`
- `docs/testing/nfr-070-correlated-logs.md`
- `docs/testing/nfr-071-health-metrics.md`
- `docs/testing/nfr-080-unit-tests.md`
- `docs/testing/nfr-083-interface-contracts.md`

---

## 4. Open Blockers & Release Outcome

- **BLOCKER:** Traceability matrix (`docs/traceability/matrix.csv`, MET-173 / NFR-087) is not yet merged on this branch.
- **BLOCKER:** Unrecorded assumption decisions in repo: A-08, A-09, A-10, A-11.
