# Authorised DATA-01 tasks

The human's MET-172 request explicitly authorises implementation and local real
dependency verification. Human review remains pending; no proposed ADR is approved here.

1. Audit seeds, factories, clocks, decisions and deployment isolation.
2. Write guarded-seed/reset tests before implementing adapters/commands.
3. Add native versioned service fixtures and separate expected outcomes.
4. Add per-service inspection/scenario operations using existing application services.
5. Reuse deployment setup for concurrent PostgreSQL/RabbitMQ environments and guarded
   replacement, with positive integrated flow, repeated seed and mutation refusal.
6. Add focused CI coverage, actual scanner/lint/contract/regression evidence and
   explicit occupancy/proposed-assumption limitations. No commit/push.
