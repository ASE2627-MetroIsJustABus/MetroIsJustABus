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

---

# MET-80 / FR-103 agent verification

Human review/approval: pending. Human intervention and measured effort: unknown. Plan approved by the requester on
2026-12-10 (retention only; add `SubscriptionHistory`).

| Criterion | Evidence | Result (local, agent-run) |
|---|---|---|
| FR-103-AC1 retained set and A-09 policy recorded | `docs/architecture/data-lifecycles.json` (`retention`); `tests/architecture/test_fr103_history_retention.py` (record, coverage) | pass |
| FR-103-AC2 no hard delete / cascade of retained history | same guard: AST scan of all non-test modules, CASCADE check, allowlist staleness check, 3 negative controls | pass |
| FR-103-AC3 subscription periods survive cancel and re-activation | `apps/notification-service/subscriptions/tests/test_fr103_subscription_history.py` (9 tests incl. DB constraints and migration backfill) | pass |
| FR-103-AC4 historical reads after lifecycle changes | core `common/tests/test_fr103_history_retention.py` (superseded schedule, closed disruption + deactivated line, staff-only); ticketing `tickets/tests/test_fr103_history_retention.py` (retired ticket type); notification inbox after cancel | pass |

Observed results:
- `uvx ruff@0.16.9 check .` and `format --check .`: pass.
- `tests/architecture`: 105 passed. NFR-032 failed as expected until the `SubscriptionHistory` model existed.
- New subscription tests failed before the service change (7 failed, 1 passed), then passed.
- Mutation check: replacing `_close_period` in the cancel path with `pass` made 4 FR-103 subscription tests fail;
  the file was restored.
- notification-service `makemigrations --check --dry-run`: no changes.
- `bash scripts/ci-check.sh --allow-skip`: all gates that ran passed. core-backend 277 passed, notification-service 200
  passed, ticketing-service 358 passed, 2 skipped (existing RabbitMQ and SKIP LOCKED skips, on the throw-away PostgreSQL
  17). gitleaks SKIP (not installed).
- After the spec review fixes, `bash scripts/ci-check.sh --allow-skip` again passed every gate that ran (core-backend
  277, notification-service 200, ticketing-service 358 passed / 2 skipped); gitleaks SKIP.

Unresolved limitations:
- No expiry: history is kept indefinitely, which meets A-09's 12-month minimum. Disposal after the window, account
  deletion (FR-023, NFR-056) and backup expiry need follow-up issues.
- FR-068 event-time matching still uses `Subscription.created_at`/`cancelled_at`. After a re-activation, an event
  between the earlier cancel and the re-activation can still match. Switching the matcher to `SubscriptionHistory`
  is follow-up work.
- The backfill cannot recover periods already overwritten before this change. For a subscription cancelled before
  `cancelled_at` existed, the end is `updated_at`.
- Subscription services still take time from `datetime.now(UTC)`, not an injectable clock (existing code, kept).
- DATA-01 subscriptions are loaded by `seed_data01` after migration `0003`, so they have no history period. The
  fixture is the versioned `data01-v1` dataset checked by the full-stack DATA-01 run; adding periods means a dataset
  change and that run, so it is follow-up work.
- The delete guard resolves `<Model>.objects…delete()` only. Instance `obj.delete()` is left to review (none today).
- Core and notification tests run on SQLite. PostgreSQL partial-unique behaviour of `uq_subscription_history_open`
  is not exercised locally. No deployment evidence yet.
