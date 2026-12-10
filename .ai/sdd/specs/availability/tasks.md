# Tasks — availability target and measurement (NFR-026)

Linear: MET-102. Requirement: NFR-026 (Should, Source (A)). Design, parameters and open decisions:
[docs/decisions/nfr-026-availability-target.md](../../../docs/decisions/nfr-026-availability-target.md).
Status: proposed with the implementation in the MET-102 PR; approval is the code-owner review of that PR. The 99.5 %
target itself stays **proposed** until the team records its confirmation in the decision record (principle 11);
these tasks do not approve it.

| ID | Task | Done when |
|---|---|---|
| T-01 | Decision record: target status, SLI scope, numerator/denominator, probe classification, observation interval, maintenance exclusions, labels, limitations and open team decisions | `docs/decisions/nfr-026-availability-target.md` exists with status "Proposed" |
| T-02 | Probe and calculation, standard library only: consultation probe, synthetic validation probe (never-issued ticket, no idempotency key), slot-based availability with coverage and planned-maintenance exclusion, exercise vs monthly labels | `tests/system/availability.py`; a window that is not a complete, ended, covered calendar month is never compared with the target |
| T-03 | Unit tests with `@pytest.mark.req("NFR-026")`, run in CI with the deployed-contracts guards and in `scripts/ci-check.sh` | `tests/system/tests/test_nfr026_availability.py` passes in both |
| T-04 | Short monitoring exercise on a disposable local stack: declared maintenance excluded, unplanned outages counted against the right SLI only, failure detected within one interval plus the timeout | `tests/system/run_availability_exercise.py`; results under `docs/testing/nfr-026-availability/`, labelled as an exercise |
| T-05 | Evidence page and traceability: `docs/testing/nfr-026-availability.md`, `ticketing-tests.md` row, `docs/ai-evidence/log.csv` row | pages exist; limitations and unmeasured items stated |

Not in these tasks (need the team's decisions 1-5 in the decision record and the production host, MET-143/MET-189):
deploying the probe off the production host, the maintenance-windows file, and any monthly result.
