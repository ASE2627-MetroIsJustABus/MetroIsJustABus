# Requirements — Horizontal scaling of stateless components (NFR-044)

**Component:** cross-cutting (`apps/core-backend`, `apps/ticketing-service`, `apps/notification-service`,
`apps/occupancy-service`, `apps/web`, `deploy/stack/dev.yml`)
**Status:** DRAFT for team review (MET-112)
**Baseline:** Requirements Specification v0.2, section 3.5, NFR-044 (Could, source (A)): "Stateless components shall be
horizontally scalable."
**Linear:** [MET-112](https://linear.app/metroisjustabus-ase/issue/MET-112), blocked by
[MET-144](https://linear.app/metroisjustabus-ase/issue/MET-144) (NFR-096, containerisation)

---

## 1. Acceptance criteria (Linear, proposed)

1. Stateless components can run with multiple instances using the documented deployment configuration.
2. Demonstrate routing across instances without relying on instance-local authoritative state or breaking
   correctness.

Evidence required: implementation or documented decision, tests or review results, deployment evidence where
applicable (NFR-087); observed results and unresolved limitations recorded before the issue is completed.

## 2. Requirements

| ID | Requirement | Priority | Source |
|---|---|---|---|
| **HS-01** | The design names which roles are stateless and may run several instances, and which are not, with the reason. | Could | NFR-044 |
| **HS-02** | A stateless role keeps no authoritative state in its process or local disk: no in-process sessions, caches, rate-limit counters or files that another instance would need for a correct answer. Authoritative state lives in the owning service's PostgreSQL database (principle 4). | Could | NFR-044, principles 1, 2, 4 |
| **HS-03** | `deploy/stack/dev.yml` can run the stateless HTTP roles with more than one replica without editing the file (`API_REPLICAS`), and its default stays one replica. | Could | NFR-044, acceptance criterion 1 |
| **HS-04** | The deployment check after a deploy verifies `/health/ready` on every replica of an HTTP service, not on one. | Could | NFR-044, NFR-073 |
| **HS-05** | A system demonstration runs each scaled API with two instances behind the passenger app's proxy configuration (`apps/web/nginx.conf`) and shows: requests reach every instance and each request is served once; an authentication token from one instance works on all; a session ended on one instance is ended on all; one purchase idempotency key sent to two instances concurrently gives one purchase, one ticket and one payment charge; concurrent validations of a one-journey ticket on two instances accept exactly one; stopping one instance loses no state. | Could | NFR-044, acceptance criterion 2; principles 1–3 |
| **HS-06** | The demonstration records the behaviour of concurrent start-up migrations (the dev stack runs `migrate` in the API command of core, notification and occupancy). | Could | NFR-044, NFR-099 |

## 3. Out of scope

- A replica count, throughput or latency target. No NFR-044 number is approved; the brief fixes none (Linear MET-112,
  principle 11). Two instances are a demonstration value, not a target.
- Several replicas of workers (outbox relays, consumers, purchase reconciler). They are not "stateless request
  handlers" and need verified concurrent processing per role (tech-stack.md, rolling deployment); not claimed here.
- Scaling databases, RabbitMQ or payment-sim (SQLite volume): stateful by design.
- Autoscaling. Swarm scaling is manual (tech-stack.md).
- Production. There is no production stack yet (MET-141, MET-143).
