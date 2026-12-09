# NFR-086: Coverage Thresholds & Additional Verification Policy

- **Requirement:** NFR-086 ("Additional verification suited to the requirements shall be applied, such as coverage analysis, mutation testing, performance testing and security testing. Proposed minimum: a line-coverage threshold enforced by the pipeline, to be set by the team.")
- **Priority:** S — Should (`Decision`)
- **Linear Issue:** [MET-135](https://linear.app/metroisjustabus-ase/issue/MET-135)
- **Machine-Readable Policy:** [`docs/testing/nfr-086-policy.json`](nfr-086-policy.json)
- **Policy Checker & Tests:** [`scripts/testing/check_verification_policy.py`](../../scripts/testing/check_verification_policy.py), [`tests/testing/test_verification_policy.py`](../../tests/testing/test_verification_policy.py)

---

## 1. Agreed Line-Coverage Threshold

- **Minimum Threshold:** **80% line coverage** (`--cov-fail-under=80`) across Python services, shared packages, and simulators, excluding test files, migrations, and WSGI/Gunicorn entrypoints (configured in [`.coveragerc`](../../.coveragerc)).
- **Status & Rationale:** **Provisional team target.** The Automated Software Engineering Course Project brief v1.0 (pages 3 and 9) requires automated unit/integration/system tests, static analysis, failure/recovery tests, and appropriate additional verification, but **does not impose** a specific coverage percentage or mandate every listed technique. The team selected 80% as a practical floor to catch untested business-logic branches without encouraging trivial tests just to chase 100%.
- **Pipeline Enforcement:** Enforced in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) via `pytest-cov` (`--cov=. --cov-config=../../.coveragerc --cov-report=term-missing --cov-fail-under=80`) on all Python test jobs, plus the `verification-policy` job running `python -m scripts.testing.check_verification_policy --check`.

---

## 2. Additional Verification Techniques Mapped to Requirements

| Technique | Requirements Addressed | Why It Is Appropriate | Entrypoint / Evidence |
|---|---|---|---|
| **Line coverage enforcement (`pytest-cov`)** | `NFR-080`, `NFR-086` | Detects untested production code paths and prevents silent coverage regressions across PRs. | [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) |
| **Planted-fault / mutation checks** | `FR-041`, `NFR-080`, `NFR-086` | Coverage alone does not prove assertion strength; breaking one business rule per component verifies that tests fail on real regressions. | [`docs/testing/nfr-080-unit-tests.md`](nfr-080-unit-tests.md) |
| **Performance & latency benchmarking** | `NFR-042`, `NFR-086` | Validates p95/p99 latency and throughput for time-sensitive asynchronous notification issuance under nominal load. | [`docs/benchmarks/notification-latency.md`](../benchmarks/notification-latency.md) |
| **Security static analysis, secret scanning & DAST (`bandit`, `Trivy`, `gitleaks`, `OWASP ZAP`)** | `NFR-054`, `NFR-055`, `NFR-086` | Identifies input-validation/injection issues, container CVEs, and leaked credentials across code, images, and running APIs. | [`docs/testing/nfr-055-security.md`](nfr-055-security.md) |
| **Versioned & deployed interface contract verification** | `NFR-006`, `NFR-083`, `NFR-086` | Confirms OpenAPI/AsyncAPI schemas match generated code and independently deployed service boundaries remain compatible. | [`contracts/validate_events.py`](../../contracts/validate_events.py) |
| **Failure, recovery & duplicate-effect system verification** | `NFR-013`, `NFR-022`, `NFR-085`, `NFR-086` | Verifies idempotency, outbox/inbox deduplication, and outage recovery against real PostgreSQL and RabbitMQ containers. | [`tests/system/run_duplicate_effects.py`](../../tests/system/run_duplicate_effects.py) |

---

## 3. Observed Results & Unresolved Limitations

- **Local policy verification:** `python -m scripts.testing.check_verification_policy --check` verifies policy honesty (`course_brief_imposed: false`), CI `--cov-fail-under=80` presence, and existence of all mapped entrypoints.
- **Pending CI run:** Because `uv`, `pytest`, `pytest-cov`, and PostgreSQL/RabbitMQ are absent on the local Windows authoring host, actual per-component line-coverage percentages from CI must be observed on the PR CI run before moving `MET-135` to `Done`.
