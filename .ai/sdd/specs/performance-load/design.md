# Peak-load behaviour (NFR-043) — Design

**Status:** draft for team review (MET-111, 2026-12-09). Written with an AI assistant. Follows [requirements.md](requirements.md). Nothing here is implemented.

## 1. Overview

```text
            seed (owner-native, per service)          a10-profile.json
                       │                                     │
                       ▼                                     ▼
  isolated stack ◄── k6 open-model scenarios ──► ledger (JSONL per logical write)
  (all services,         │  raw metrics                       │
   workers, broker)      ▼                                    │
                    sampler: outbox / queue / DLQ depth       │
                         │                                    │
                         ▼                                    ▼
                after drain + settle ──► reconcile.py (read-only, per owning DB + broker API)
                                                │
                                                ▼
                         docs/benchmarks/runs/<run-id>/report.md + results.json
```

Nothing here changes service code, contracts, schemas or deployment. All components are test tooling under `tests/performance/`.

## 2. Components

| Component | Path (proposed) | Responsibility |
|---|---|---|
| Profile loader | `tests/performance/a10.py` | Reads `a10-profile.json`, expands phases into per-operation arrival schedules (accumulated fractional arrivals, A-10), derives expected totals. Already partly covered by `test_a10_profile.py` |
| Dataset seeder | `tests/performance/seed/` | Generates the A-10 dataset with UUIDv5 under `a10-v1`, seed 163, and loads it into each owning service through that service's own management command or fixtures (principle 4: no cross-service DB writes). Writes `dataset-manifest.json` with namespace, digest, service dates and T0. **Timetable part blocked by OQ-01** |
| Ticket draw allocator | `tests/performance/draws.py` | Deterministically partitions fresh single tickets, exhausted ten-journey tickets and random unknown UUIDs across validator actors and phases with no reuse (PL-REQ-03). k6 reads a pre-built draw file; it does not choose tickets at run time |
| k6 script | `tests/performance/k6/a10.js` | One `ramping-arrival-rate` scenario per operation, with stages from the profile. Authenticates with real tokens and records refreshes separately. Sends `Idempotency-Key` and `X-Correlation-Id`, retries writes with the same key (D-06), writes ledger lines and tags metrics with `op`, `phase` and `outcome` |
| Backlog sampler | `tests/performance/sample_backlog.py` | Every 5 s: RabbitMQ management API queue ready/unacked counts (business, retry, DLQ) and per-service outbox PENDING counts through a read-only benchmark DB role. Writes a time series |
| Reconciler | `tests/performance/reconcile.py` | Read-only checks of INV-01 to INV-12 against the ledger. One read-only connection per owning database (operator tooling, not application coupling, as A-10 allows). Refuses unless every target carries the benchmark marker (PL-REQ-08) |
| Report writer | `tests/performance/report.py` | Combines k6 summary, ledger, sampler series, reconciliation and environment metadata into `report.md` and `results.json`. Writes the verdict per requirements section 1 |

## 3. Key design choices

### 3.1 Known-answer validations
Every validation request uses a pre-assigned ticket whose correct outcome is known before the run:
- accepted: a fresh single ticket (1 journey) used once only, so the expected result is `ACCEPTED` and the final state is `USED_UP` with 0 journeys left;
- `NO_JOURNEYS_LEFT`: an exhausted ten-journey ticket from the historical conditioning;
- `UNKNOWN_TICKET`: a UUIDv5 from a reserved name range that is never seeded.

This turns "incorrect validation result" into an exact per-request comparison (INV-01). It also means overspending shows up directly as a second `ACCEPTED` row on a ticket (INV-03/04). Concurrency on the *same* ticket is not part of the A-10 mix. It is covered by TV-V04 and MET-180 (E2E-03). An optional contention variant (several validators drawing the same ticket) is listed as a follow-up, not part of the A-10 profile.

### 3.2 Ledger as the source of expected totals
The reconciler never infers expectations from the services' own data. The ledger, written by the generator before each request is sent, is the independent record. A key that appears in the ledger but has no stored row is data loss. A stored row with no ledger key is an unexpected effect. Lost responses (timeout with no reply) stay in the ledger with `final_response: null`. INV-02 / INV-06 still require exactly one stored effect, because the key was retried, or the server may have committed before the connection dropped.

### 3.3 Settle phase instead of a recovery deadline
A-10 approved no backlog deadline. After drain the reconciler polls the "pending" counts (outbox PENDING, queue ready + unacked, purchases PENDING) until they reach zero or the operator-set settle limit (OQ-03) runs out. The report records the time taken to settle. If the limit runs out, the still-pending items are listed and the affected invariants fail. The report says whether the cause is "unsettled" or "missing".

### 3.4 Isolation and safety
The seeder and reconciler reuse the DATA-01 safety approach (`tests/system/tests/test_data01_safety.py`): explicit environment marker, database names checked against an allowlist, and refusal on shared dev/prod hosts. Reconciler DB roles are read-only (`SELECT` on the run's tables only). No secret is printed. Credentials come from `*_FILE` paths.

### 3.5 Measurement boundaries
- HTTP latency comes from the k6 client (monotonic) at the recorded ingress path. Server-side histograms from `/metrics` are recorded too, if present, labelled as a second boundary.
- Notification delay (for NFR-042 context only): producer outbox commit `created_at` → consumer `inbox_notifications.created_at`, after clock-offset correction. Sampled inbox HTTP reads are recorded but not used as all-recipient evidence (A-10).
- Every figure is labelled "observed, no threshold approved".

## 4. Run procedure

1. Record environment metadata (PL-REQ-07). Bring up the isolated stack.
2. Seed the dataset and record the manifest and digest.
3. Run the **baseline** profile (16 min), drain, settle, reconcile.
4. Reset, re-seed, run the **peak** profile (22 min: warm-up, ramp, nominal, ramp to ×3, peak, recovery, drain), settle, reconcile.
5. Write the report. Commit it under `docs/benchmarks/runs/<run-id>/` (no secrets, no personal data, only synthetic IDs).

The repeat count is a planning suggestion (A-10). One run per profile is enough for a correctness verdict. Latency comparison across runs needs the same environment.

## 5. What this design does not do

- No changes to service code, migrations, contracts or Compose and Swarm files. If a run shows a violation, that becomes a separate bug issue against the owning component. It is not fixed inside MET-111.
- No pass/fail on latency, error rate or recovery time.
- No CI job: a 22-minute load run is not a PR gate. The reconciler self-test (AC-06) and the profile tests can run in CI as fast unit tests.

## 6. Traceability

| Requirement | Design element | Verified by |
|---|---|---|
| PL-REQ-01 | k6 script, profile loader | k6 summary: offered vs started per phase |
| PL-REQ-02 | k6 ledger writer | Ledger completeness check in reconciler |
| PL-REQ-03 | Draw allocator | Unit test: no draw reused, mix within ±1 request per phase |
| PL-REQ-04 | Reconciler | AC-01, AC-06 |
| PL-REQ-05 | k6 tags, report writer | AC-04 |
| PL-REQ-06 | Backlog sampler | AC-04 |
| PL-REQ-07 | Report writer metadata section | AC-04 |
| PL-REQ-08 | Safety guards | AC-05 |
| PL-REQ-09 | Report writer | AC-01, AC-02 |
