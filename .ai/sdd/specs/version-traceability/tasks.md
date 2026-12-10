# Version traceability: tasks (NFR-094)

Status: proposed with MET-142 (approval in PR review).

| Task | Requirement | Done when |
|---|---|---|
| VT-T1 | VT-02, VT-03 | Unit tests per service (`@pytest.mark.req("NFR-094")`): fields present, `unknown` when not built in CI, malformed or secret-like values reported as `unknown`; `build_info` gauge where `/metrics` exists; NFR-050 inventories list `health/version` as public with a reason |
| VT-T2 | VT-01, VT-02, VT-03 | `build_identity`, the views, routes and collectors; Dockerfile `ARG`/`ENV`/`LABEL` |
| VT-T3 | VT-04 | web Dockerfile writes `/usr/share/nginx/html/version.json` |
| VT-T4 | VT-01, VT-05 | `build-images` passes the build args; `deploy-dev` records the deployment and uploads it |
| VT-T5 | VT-05, VT-06 | `record-deployment.sh`, `whats-running.sh` (shellcheck-clean) |
| VT-T6 | all | Live check on the MET-83 stack; evidence in `docs/testing/nfr-094-version-trace/` and `docs/testing/nfr-094-version-trace.md` |
