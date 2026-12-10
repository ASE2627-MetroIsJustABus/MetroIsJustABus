# Version traceability: tasks (NFR-094)

**Status:** Approved by the human on 2026-12-10 (PR #133 review; AGENTS.md: no code without approved tasks).
VT-T7 was added in the same review to meet MET-142 criterion 3 (production).

| Task | Requirement | Done when |
|---|---|---|
| VT-T1 | VT-02, VT-03 | Unit tests per service (`@pytest.mark.req("NFR-094")`): fields present, `unknown` when not built in CI, malformed or secret-like values reported as `unknown`; `build_info` gauge where `/metrics` exists; NFR-050 inventories list `health/version` as public with a reason |
| VT-T2 | VT-01, VT-02, VT-03 | `build_identity`, the views, routes and collectors; Dockerfile `ARG`/`ENV`/`LABEL` |
| VT-T3 | VT-04 | web Dockerfile writes `/usr/share/nginx/html/version.json` |
| VT-T4 | VT-01, VT-05 | `build-images` passes the build args; `deploy-dev` records the deployment and uploads it |
| VT-T5 | VT-05, VT-06 | `record-deployment.sh`, `whats-running.sh` (shellcheck-clean) |
| VT-T6 | all | Live check on the MET-83 stack; evidence in `docs/testing/nfr-094-version-trace/` and `docs/testing/nfr-094-version-trace.md` |
| VT-T7 | VT-05, VT-07 | `promote-prod.yml` `deploy-prod`: after the smoke check, `whats-running.sh --expect "$TAG"` (a mismatch fails the job), `record-deployment.sh --environment prod` and the `deployment-record-prod` artifact (`if: always()`); guarded by `tests/pipeline/test_nfr094_version_trace.py`, which also runs both scripts against a stand-in `docker` |
