# MET-82 / FR-105 agent verification

Human review/approval: pending. Human intervention and measured effort: unknown.

| Criterion | Evidence | Result (local, agent-run) |
|---|---|---|
| FR-105-AC1 model and interfaces distinguish stable from operational | `docs/architecture/data-lifecycles.json`; `tests/architecture/test_fr105_data_lifecycles.py` (R1–R4, 3 negative controls); routing-key check in the core test | pass |
| FR-105-AC2 routine operational changes do not overwrite stable definitions or history | `apps/core-backend/common/tests/test_fr105_lifecycle_separation.py` (4 tests, R5–R8) | pass |

Observed results:
- `uv run --with pytest --with pyyaml pytest tests/architecture -q`: 39 passed (includes NFR-004/NFR-032 guards).
- core-backend `uv run --group dev pytest -m "not integration and not system"`: 260 passed.
- Mutation check: injecting `Line.objects.update(version=99)` into `close_disruption` made the FR-105
  lifecycle test fail (1 failed, 3 passed); the file was restored.
- First guard run found `ticket_types/services.py` importing `tickets.terms` / `tickets.validity`. Both are pure
  helpers without DB writes, so R4 was narrowed to write services and pure-operational models. No code changed.
- `uvx ruff check .` and `uvx ruff format --check .` pass.
- `bash scripts/ci-check.sh --allow-skip`: ruff, commit trailers and bandit PASS; gitleaks and Trivy SKIP (not
  installed). Contracts, deployed-contracts and component test gates could not run: the script's clean uv
  environments failed TLS to PyPI through the sandbox proxy, and Docker was not running. These are environment
  failures, not test results; GitHub CI has to provide them.

Unresolved limitations:
- `tests/architecture` is not run by `.github/workflows/ci.yml` or `scripts/ci-check.sh` (same gap for the NFR-004
  and NFR-032 guards). Until it is wired in, the R1–R4 guards are local evidence only.
- Classifying ScheduledTrip/StopTime as stable (timetable baseline) and Validator/TripCapacity/identity as stable
  follows DES-01 section 6 but needs team confirmation.
- Mixed apps (`accounts`, `tickets`, `occupancy`) are not checked by R4; their split is checked only at model level.
- Behavioural lifecycle tests cover core-backend only; ticketing relies on the existing FR-081/FR-103 tests, and
  notification/occupancy on the NFR-004/NFR-032 guards. Tests run on SQLite, not PostgreSQL.
- Retention (A-09) and historical query functions are not addressed. TripOccurrence, SubscriptionRevision and
  DeliveryAttempt are classified but not stored entities yet.
- No deployment evidence: no schema, API, event contract or deployment change.
