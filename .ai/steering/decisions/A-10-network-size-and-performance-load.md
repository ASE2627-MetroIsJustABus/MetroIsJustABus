# ADR A-10 - Network size and performance-test load

| Field | Record |
| --- | --- |
| Issue | MET-163 / A-10 |
| Status | Approved dataset and offered-load profile only; acceptance targets unresolved |
| Draft date | 2026-12-08 |
| Approver / approval date | Human requester acting for the team (personal identity unknown) / 2026-12-08 |
| Affected requirements | NFR-040, NFR-041, NFR-042, NFR-043 |
| Supporting review | [Source audit and impacts](../../../docs/benchmarks/a10-review.md) |

## Authority and source distinctions

The former working assumption was “Mid-size city network; load targets to be fixed before performance testing.” On 2026-12-08 the human requester explicitly approved the proposed dataset and offered-load profile as the team’s academic benchmark baseline. This is observed team approval in this chat, not teaching-staff approval. Personal name/handle is unknown. Approval explicitly excludes latency/error thresholds, real-world demand and performance compliance.

The [machine-readable profile](../../../docs/benchmarks/a10-profile.json) is the authoritative numerical configuration. It includes the approved dataset, per-operation arrival mix, fan-out and phase windows. Derived quantities below explain relationships, not independent configuration. This bounded academic scenario exercises shared-stop joins, history reads, transactions and asynchronous work without claiming representative city demand.

The original brief v1.0, PDF pages 7–9, requires network information, tickets, validation, occupancy, notifications, distributed interfaces, failure handling and verification. It specifies **no numerical** network size, timetable/history volume, users/subscriptions, arrival rates, concurrency, think time, operation mix, fan-out, peak multiplier, phase durations, latency percentiles, error budget or machine resources.

Requirements v0.2 section 3.5 (PDF p11) labels all four **Should / proposed targets**:

- NFR-040: “Read requests for lines, stops, schedules and departures shall respond in under 500 ms for the 95th percentile under nominal load (proposed value, to be confirmed after the first performance test).”
- NFR-041: “A ticket validation shall return its result in under 1 s for the 95th percentile, since it happens while a passenger boards.”
- NFR-042: “Notifications for an event should be issued within 30 s of the event under nominal load.”
- NFR-043: “The system shall handle a load peak (for example rush hour, with many concurrent validations and consultations) without data loss or incorrect validation results. Target load figures shall be set and verified by a performance test.”

A-10 (p16) leaves load open; the team review (p20) explicitly keeps performance targets proposed pending the first performance test because the statement supplies no numbers. A-04 approves simulated payment and A-06 covers IN_APP/sandboxed EMAIL; neither approves A-10. Existing timeout settings are not latency SLOs. Only the dataset and offered-load profile have been approved. The original latency proposals and their unresolved interpretations remain unchanged; no threshold has been accepted or performance requirement verified.

## Approved dataset

See `dataset` in the authoritative profile. Shared-stop construction: shared stops (group, base) belong to lines base, base+1 and base+2 modulo the line count; every line has five exclusive and fifteen shared memberships. The weekly variants do not overlap. The calendar spans Monday four weeks before the run week through Sunday eight weeks after it. Trip templates and stop-time rows are stored; dated occurrences are derived, not additional core rows.

**Detected prerequisite:** the proposed one-minute offsets make the final weekday trip arrive at its twentieth stop at 00:01 the following day (weekend 23:52). The earlier draft incorrectly implied no overnight issue. Preserve approved departures/counts; confirm the A-01/model representation before implementing a generator. This record does not decide overnight/DST policy.

The profile implies 400 memberships, 40 variants, 2,000 trip templates and 40,000 stored stop times. Across 13 weeks it represents 98,800 dated trips / 1,976,000 stop visits. Historical conditioning implies 200,000 validation attempts, 120,000 ticket lifecycle changes, 200 disruption change events, 120,000 IN_APP notifications and 4,000 EMAIL intents. Exactly 100 distinct followers per line receive changes, with 20 EMAIL-enabled followers among them; timed purchase accounts are outside follower cohorts.

These are target cardinalities for a future owner-native generator, not claims that DATA-01 generates them. Lifecycle/event history must satisfy actual model and event invariants; a mismatch is a prerequisite blocker, not permission to change business rules. EMAIL intents do not prove SMTP delivery. Occupancy projections must use existing supported feeds and attribution rules without deciding A-03 here.

Keep DATA-01 unchanged. Use separate UUIDv5 names under `a10-v1` with a recorded namespace UUID, RNG seed 163, dataset digest, concrete service dates and T0. Reset only an isolated owned environment. Historical conditioning may use native fixtures; timed writes must use real APIs and actual transactions. Real wall/monotonic clocks measure delay; do not freeze JWT validity or use DATA-01's historical fixed clock as a latency timer.

## Approved offered-load profiles

An operation means one external HTTP request below, not one user, connection or broker message. Rates are offered open-model arrivals independent of response time. Select line/stop IDs uniformly; use the recorded current weekday/date and round-robin changes over lines. Record the ingress path used for all comparisons.

See `operations`, `validation_mix`, `workload` and `profiles` in the authoritative JSON. The approved normal offered business rates are 20 reads/s, 10 validations/s, 1 purchase/s and 0.05 staff changes/s. Every peak rate is three times normal. The four read endpoints split 4/4/6/6 requests/s. Business totals are 31.05 / 93.15 operations/s; including declared inbox observer requests gives 32.10 / 96.30 external requests/s, plus separately recorded authentication. These are offered requests, not measured throughput.

Validation mix: 80% accepted, consuming distinct fresh tickets; 10% UNKNOWN_TICKET and 10% NO_JOURNEYS_LEFT. Expected rejected outcomes are checked, not reported as transport failures or accepted throughput. Rejections produce no TicketValidated. Use at least 10 / 30 validator actors. Allocate fresh ticket draws deterministically without reuse; the 90,000 pool exceeds a full run's accepted draws. Purchases use separate non-subscriber accounts and fresh idempotency keys; intentional retries count as additional requests but one logical effect. Payments add 1 / 3 internal requests/s, not external operations. Normal authentication remains enabled; record token refresh requests separately.

Each change creates one relevant event and reaches 100 unique IN_APP recipients plus 20 EMAIL intents. No active stop/trip subscription expands this bounded profile; DATA-01 separately covers overlapping-subscription correctness. Each completed purchase creates one personal IN_APP confirmation. Baseline / peak implications:

- Accepted validation events 8 / 24 per second; purchase events 1 / 3; change events 0.05 / 0.15. Total producer events **9.05 / 27.15 per second**. Consumer projections are not new producer events.
- IN_APP deliveries: 1 + 100 × 0.05 = **6/s**, peak **18/s**. EMAIL intents **1/s**, peak **3/s**. Combined channel intents **7/s**, peak **21/s**.
- One authenticated inbox sample per notification-producing event gives 1.05 / 3.15 reads/s. Capture committed timestamps for **all** expected recipients; sampled HTTP visibility alone cannot establish all-recipient delay.

Phase durations and linear rate multipliers are configured only in the JSON: baseline warm-up/ramp/steady/drain totals 16 minutes; peak warm-up/ramp/nominal/ramp-to-peak/peak/recovery/drain totals 22 minutes. Recovery and drain are **observation windows**, not approved backlog or latency deadlines.

Multipliers apply to every rate, including observers. Schedule fractional rates using accumulated arrivals; record actual integer starts. Report phase windows separately. The baseline steady window offers 12,000 business reads, 6,000 validations (4,800 accepted), 600 purchases and 30 changes; the peak steady window offers 18,000 reads, 9,000 validations (7,200 accepted), 900 purchases and 45 changes. Producer events are 5,430 / 8,145, IN_APP deliveries 3,600 / 5,400, EMAIL intents 600 / 900.

## Measurement guidance and explicitly unresolved acceptance

The existing product steering defines HTTP latency from ingress receipt to complete response including synchronous dependencies, and notifications from producer transaction commit to inbox visibility or sandbox SMTP acceptance, separately per channel. SMTP acceptance is not recipient mailbox arrival. Preserve these boundaries; approval has not selected further percentile/channel/load interpretations.

- Report read endpoint and validation accepted/rejected distributions separately (p50/p95/p99), plus failures and missing responses. Keep the existing 500 ms read / 1 s validation / 30 s notification figures **provisional**. Whether NFR-041 applies at peak and which statistic NFR-042 uses remain unresolved. No purchase SLO is introduced.
- The draft’s <1% unexpected-error budget and all-recipient 30-second interpretation were **not approved**. No machine-readable acceptance threshold or pass/fail assertion is configured. Record timeouts, missing responses, 5xx, unexpected 4xx/auth errors and wrong outcomes. Expected rejected validations are business outcomes, not successful validations or unexpected transport failures.
- NFR-043 already requires no data loss or incorrect validation results; duplicate-effect rules come from existing requirements/principles. Reconcile requests, idempotency keys, purchases, ticket transitions and consumed events; distinguish intentional retries/redeliveries. Dataset approval does not prove correctness.
- Record offered/started/completed operations/s, accepted/rejected throughput, unscheduled arrivals, dropped iterations, actual connections/workers and generator CPU/RAM. A generator unable to offer the profile yields an inconclusive load result, not a pass at lower throughput.
- Observe ready/unacknowledged broker counts, retries, DLQ and outbox/consumer lag before/during/after peak and throughout recovery/drain. The phase lengths are approved workload windows; **no backlog recovery deadline was approved**. Report residual backlog honestly.
- Use producer commit and consumer post-commit timestamps with correlation/event IDs; `occurredAt` or pre-commit `created_at` is not a substitute. Record clock offset/uncertainty and use monotonic HTTP durations. Operator observations must not introduce application cross-service DB coupling. Sampled inbox reads do not prove all-recipient delivery.
- k6 remains the stack’s selected tool for future implementation. The five-second reading think time describes logical session equivalents, not sleeps in open-arrival iterations. Generator worker budgets, mean-service-time/concurrency estimates, cache procedure and repeat count from the draft remain planning suggestions requiring a recorded test environment; they are not accepted capacity or thresholds.

## Infrastructure and approval prerequisites

The dev stack has single replicas and no declared CPU/RAM reservations or limits. Actual VM resources are **unknown**. Before benchmarking, record CPU model/vCPU, RAM, OS, storage/network; generator host/location; image/source revisions, dependency versions, replicas/workers and effective container resource limits; database/broker configuration/cardinalities; ingress/TLS; background runner jobs, clock offsets and cache preparation. Select and record actual resource budgets before comparing runs. Missing metadata blocks capacity claims.

Local Compose co-locates generators, services, databases and broker and can demonstrate only that environment, not production capacity. Shared dev/prod load needs explicit authorisation. Isolated PostgreSQL, RabbitMQ, payment simulation, all required workers, authentication and an actual SMTP sandbox/sender are prerequisites for full coverage.

## Approval evidence and remaining work

The human requester explicitly approved “the proposed A-10 dataset and workload as the team’s academic benchmark baseline,” listing the headline normal/peak rates, and limited approval to “the dataset and offered-load profile only.” The same message explicitly excluded unspecified latency/error thresholds, real-world demand and meeting performance targets. Recorded date: 2026-12-08. No personal identity or teaching-staff approval is inferred.

Numerical dataset/load configuration is in the linked JSON; [focused consistency checks](../../../tests/performance/test_a10_profile.py) validate its relationships and limited approval scope without performing load. See the [tasks](../../sdd/specs/performance-load/tasks.md) and source/impact review for traceability and actual verification results.

Latency/statistic/load-scope decisions, error budget, recovery acceptance, effective machine resources and full-channel delivery prerequisites remain open. Teaching-staff clarification is appropriate if externally representative city size, hardware or a mandatory interpretation is expected; the inspected brief does not specify those numbers. No new acceptance assertions, generator, deployment changes or sustained load are implemented here. NFR-040–043 are **not verified by this approval**.
