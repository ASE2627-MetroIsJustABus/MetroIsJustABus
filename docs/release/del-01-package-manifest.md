# Final Source Code & Engineering Artefacts Package Manifest (DEL-01)

- **Linear Issue:** [MET-188](https://linear.app/metroisjustabus-ase/issue/MET-188)
- **Version Identifier:** `7e1c7d1`
- **Total Packaged Files:** 918
- **Archive:** Not generated (manifest-only run)
- **Archive SHA-256:** N/A

---

## 1. Deliverable Categories Included

| Category | Files | Status |
|---|---|---|
| `AGENTS.md` | 1 | Present |
| `README.md` | 1 | Present |
| `apps/` | 486 | Present |
| `packages/` | 14 | Present |
| `simulators/` | 57 | Present |
| `scripts/` | 20 | Present |
| `contracts/` | 26 | Present |
| `deploy/` | 6 | Present |
| `.github/workflows/` | 2 | Present |
| `.ai/` | 89 | Present |
| `docs/` | 158 | Present |

---

## 2. Build, Test, Model & Operational Entrypoints

- **Build & CI Gates:** `scripts/ci-check.sh`, `.github/workflows/ci.yml`, `.github/workflows/promote-prod.yml`, `deploy/promotion-gates.yml`
- **Deployment & Host Setup:** `deploy/compose/compose.yml`, `deploy/stack/dev.yml`, `deploy/stack/prod.override.yml`, `scripts/infra/setup-dev-host.sh`, `docs/deploy/dev-host-setup.md`, `docs/deploy/dev-environment.md`, `docs/deploy/production-promotion.md`
- **Architecture & Behaviour Models:** `docs/architecture/behaviour-models.md`, `docs/architecture/data-lifecycles.json`, `docs/architecture/entity-ownership.json`
- **Interface Contracts:** `contracts/` (OpenAPI & AsyncAPI schemas)
- **Evidence & Traceability:** `docs/ai-evidence/README.md`, `docs/ai-evidence/log.csv`, `docs/ai-evidence/analysis-01.md`, `docs/traceability/matrix.md`, `docs/release/rel-01-release-candidate-review.md`
- **Missing Documented Entrypoints:** 0

---

## 3. Credential, Secret Path & Personal Data (PII) Check

- **Forbidden credential/secret paths detected:** 0
  - None (all `.env.example` templates preserved; no `.env`, `.pem`, `.key`, or `secrets/` paths included).
- **Sensitive content / PII findings detected:** 0
  - None (no non-synthetic personal emails, private key headers, or hardcoded cloud/GitHub tokens found).

---

## 4. External Deliverables & Production Reconciliation

- **Production Version Reconciliation:** `Pending` — DEL-02 production deployment is pending (no deployed production version supplied).

| Deliverable | Status | Reference |
|---|---|---|
| DEL-03 Final Report | Pending | Pending |
| DEL-04 10-Minute Demo Video | Pending | Pending |
| DEL-02 Production Deployed Version | Pending | Pending |
| DEL-01 Course Submission Receipt | Pending | Pending |
