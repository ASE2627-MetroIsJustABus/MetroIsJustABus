# MET-148 / NFR-100 requirements

The supplied requirement is to detect failed builds/deployments and recover to the last good version. The original project brief v1.1 supplies general CI/deployment/recovery obligations; it does not prescribe Docker Swarm or a particular rollback technology. Swarm and the GET-only NFR-073 smoke list are existing team choices.

- R1: Failed build is nonzero and blocks promotion/deploy; existing accepted/running version survives.
- R2: Bounded convergence and existing readiness/business smoke checks precede acceptance. Paused/rolled-back updates are failures; task Running alone is insufficient.
- R3: Failed candidate leaves accepted state intact and returns nonzero even after recovery. Restore every accepted application role's image/config, verify convergence and smoke, report recovery separately. Missing prior acceptance and failed recovery are explicit failures.
- R4: A host/stack lock covers prepare, deployment, verification, acceptance and recovery; stale callers cannot replace accepted state. Saved exact application specs and content-addressed images support recovery without rebuilding. No automatic data/migration or infrastructure rollback.
- R5: Preserve bounded command failures and evidence; real isolated Swarm exercise is required for runtime acceptance, unit simulations alone are insufficient.
