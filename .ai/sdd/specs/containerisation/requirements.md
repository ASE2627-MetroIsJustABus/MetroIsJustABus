# Requirements — Containerised components and supporting services (NFR-096)

**Source:** Requirements Specification v0.2 (1 October 2026), section 3.10, page 14. Source column: Deployment.
Priority: **M — Must**. Project brief v1.0 (29 September 2026), Deployment and Infrastructure; Milestone 2 and
Final Delivery (pages 3–5, 9–10).

> **NFR-096** All components and supporting services (database, broker, etc.) shall be containerised.

The acceptance criteria below operationalise NFR-096 for implementation and review. They do not change its
priority and do not approve any open assumption.

| ID | Criterion | Verified by |
|---|---|---|
| CZ-01 | Every application component in `apps/` and `simulators/` has a Dockerfile that builds its image. | `test_every_component_has_a_dockerfile`, CI `build-images` |
| CZ-02 | Every Dockerfile follows conventions.md (Containers): multi-stage, non-root final stage, base images pinned by tag and digest, a declared `HEALTHCHECK` (or `HEALTHCHECK NONE` for one-shot CLIs). | `test_dockerfiles_follow_the_container_conventions` |
| CZ-03 | CI builds an image for every component on every pull request and pushes it (tag = git SHA) on `main`. | `test_ci_builds_an_image_for_every_component` |
| CZ-04 | Every required supporting service — one PostgreSQL per owning service, RabbitMQ, the SMTP sandbox (Mailpit) — runs from a container image pinned by tag and digest. | `test_every_owned_database_is_a_persistent_isolated_container`, `test_the_broker_and_mail_sandbox_are_persistent_containers` |
| CZ-05 | One documented, version-controlled environment definition starts every component role and supporting service with their dependencies (health-gated start order, migrations before roles). | `deploy/compose/compose.yml`, `test_every_backend_role_waits_for_its_migration_job`, runtime checks 1–2 |
| CZ-06 | Networks: each database is reachable only from its owning service's roles, the broker only from relays and consumers; published ports are bound to the local machine. | `test_every_owned_database_...`, `test_published_ports_are_local_only`, runtime isolation checks |
| CZ-07 | Persistence: databases, broker, payment-sim's SQLite file and Mailpit keep their data in named volumes across a restart of the environment. | runtime persistence checks |
| CZ-08 | Configuration and secrets: secret values arrive only as `*_FILE` paths (NFR-054); local values are generated per machine and never committed. | `test_secrets_arrive_as_files_never_as_values`, `test_every_secret_a_service_reads_is_mounted` |
| CZ-09 | The environment starts reproducibly from the repository with one documented procedure, checked in CI with recorded evidence. | CI job `containerisation`, `docs/testing/nfr-096-containerisation.md` |

## Out of scope

- Production deployment, deployment strategy and rollback (NFR-097 to NFR-100) and extending the dev Swarm stack
  (`deploy/stack/dev.yml`) to the services it does not run yet: see the limitations in the evidence document.
- Ingress/TLS (Traefik) and observability services: not implemented in the repository yet.
