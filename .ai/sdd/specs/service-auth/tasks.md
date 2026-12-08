# MET-116 implementation tasks

Authorisation: the human explicitly requested implementation and verification of
NFR-053 on 2026-12-07. This task list records that supplied scope; human review is
pending. Follow spec → tests → code → review.

| Task | Requirement | Validation |
|---|---|---|
| SA-T1 Audit actual communications and existing decisions | SA-1..5 | Interface inventory and explicit exceptions |
| SA-T2 Add negative/positive authentication and outbound boundary tests before code | SA-1..3 | NFR-053 pytest cases, no effects on rejection |
| SA-T3 Harden existing token checks and payment client; fail closed for broker connections | SA-1..3 | Focused tests and relevant component regressions |
| SA-T4 Extend existing deployed probe/runner and visible contract descriptions | SA-4..5 | Real HTTP/AMQP positive, auth failure and restoration; contract drift |
| SA-T5 Record evidence, provisioning limits and review/direction | SA-5 | Report and live AI-evidence row; no invented approval/effort |
