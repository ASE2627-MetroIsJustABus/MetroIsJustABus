# MET-138 / NFR-090 — Automate full-system build and tests

**NFR-090 (M):** A CI/CDE/CD pipeline shall automatically build and test the complete system from the repository.
Source: Requirements Specification v0.2, section 3.10.

## Acceptance (from MET-138)

| ID | Criterion | How it is checked |
|---|---|---|
| AC-1 | A repository-triggered pipeline builds and tests the complete system | `.github/workflows/ci.yml` runs on pull requests to and pushes to `main`; every component with code has a test job; every deployed image is built; the architecture guards run |
| AC-2 | A failing build or test is reported and blocks progression | No image is built and nothing is deployed unless every quality and test job passed; one aggregate check reports the overall result |
| AC-3 | A run builds the complete system, runs tests and quality checks, produces a deployable containerised version and deploys it to development | Push to `main`: `build-images` pushes `ghcr.io/<repo>/<component>:<sha>`, `deploy-dev` deploys exactly those tags after the gate |

"Complete system" here means every component directory under `apps/`, `simulators/` and `packages/`, the
cross-component guards under `tests/architecture/` and `tests/system/`, and every application image of
`deploy/stack/dev.yml`.

## Out of scope

- Versioned release artefacts, artefact traceability and production gating (NFR-091, MET-139; NFR-094+).
- Failure detection and recovery of deployments (NFR-100, MET-148).
- Enabling branch protection / required checks in GitHub settings: a repository-settings decision for the
  team (working-agreement.md, open point 1). This change provides the single check to require.
- Committing lockfiles for components that have none (reproducibility limitation, see review.md).
