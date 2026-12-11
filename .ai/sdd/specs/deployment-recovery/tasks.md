# MET-148 / NFR-100 approved task scope

Authorisation: the human request on 2026-12-10 directs implementation of automatic failure detection/recovery, focused tests and isolated local failures. Human review remains pending. MET-128 explicitly reserved automatic recovery for this ticket.

1. Audit build/promotion dependencies, Swarm policy, smoke checks, previous last-good records and migration limits.
2. Write requirement tests before implementing a bounded release coordinator: accept only after convergence/readiness/smoke; retain failure after successful recovery; expose failed/no-prior recovery; serialize deployments and manual recovery.
3. Reuse Docker Swarm and existing readiness/business smoke checks. Pin candidate images and save accepted application-role specifications only after checks pass. Recover application roles/configuration, never database/broker images or volumes.
4. Integrate in existing dev/prod deployment jobs; keep build gates and unprivileged PR boundaries. Protect accepted state from stale/concurrent runs.
5. Demonstrate real build/deploy failures in one disposable nested daemon where supported; mocks are unit evidence only. Run required gates and pinned secret scans, record actual results/limits and one AI row.
