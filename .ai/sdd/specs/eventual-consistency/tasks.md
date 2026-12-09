# Tasks — Bounded eventual consistency of derived data (NFR-031, MET-105)

**Status:** EC-T1..T4 implemented on branch `claude/admiring-babbage-osnxyq`. The bound values and the go-ahead for EC-T2..T4 came from the answers of 2026-12-09. The spec still needs team review before merge (EC-T1). EC-T5..T7 are proposed follow-ups and are **not** approved.

| ID | Task | Where | Covers | Depends on | Done when |
|---|---|---|---|---|---|
| EC-T1 | **Spec**: requirements, design (flows, observation points, budget, outage table, gaps), tasks. | `.ai/sdd/specs/eventual-consistency/` | EC-01, EC-04, EC-05 | — | Reviewed by the team; D-EC-1 and D-EC-2 approved or changed. |
| EC-T2 | **Occupancy consume-leg tests** on real RabbitMQ and PostgreSQL: normal path, worst-case retry ladder with the production delays, backlog drain after the consumer starts. | `apps/occupancy-service/occupancy/tests/test_nfr031_propagation.py` | EC-02 (F1), EC-03 (F1), EC-06 | — | Tests with `req("NFR-031")` pass in the `test-occupancy` CI job; measured delays are printed and recorded. |
| EC-T3 | **Process-level runner**: the real service roles run with uv on throw-away PostgreSQL and RabbitMQ. Ticketing relay leg (validation → `published_at`); notification normal path (staff disruption → inbox) over several samples; notification recovery (consumer stopped, backlog, consumer started → all visible, once). | `tests/system/run_propagation_delay.py` | EC-02, EC-03 (F2), F1 relay leg | — | Runner exits 0 only when every sample meets its bound; results JSON committed. |
| EC-T4 | **Evidence page** with method, workload, measured values, verdict per bound and limitations. | `docs/testing/nfr-031-propagation-delay.md` | Linear criteria 2–3, NFR-087 | EC-T2, EC-T3 | Page links the tests, results and the spec. |
| EC-T5 | *(proposed)* Retry ladder for the notification consumer. | `apps/notification-service` | G-1 | team approval | — |
| EC-T6 | *(proposed)* Staleness label for consumer lag on occupancy estimates. | `apps/occupancy-service` | G-2 | own requirement | — |
| EC-T7 | *(proposed)* DLQ-depth alert and replay runbook entry; occupancy in the disposable compose stack. | `observability/`, `tests/system/` | G-3, G-4 | team approval | — |
