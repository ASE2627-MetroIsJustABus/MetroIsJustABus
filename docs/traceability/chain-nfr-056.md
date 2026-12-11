# Representative traceability chain: NFR-056 / FR-023 (account deletion), changed by decision A-09

NFR-087 asks that one changed requirement be followed from its source clause to the deployed version. NFR-056
(Must, [MET-119](https://linear.app/metroisjustabus-ase/issue/MET-119), Done) and FR-023 (Should,
[MET-22](https://linear.app/metroisjustabus-ase/issue/MET-22), In Progress in the 2026-12-11 Linear export) changed
when decision A-09 settled history retention and account deletion. Before A-09, the release-candidate review
deferred FR-023 ("A-09 remains open; no deletion endpoint or automated test exists").

All facts are read from the repository at `origin/main` `d851f5b` (2026-12-11) and from
[matrix.csv](matrix.csv). Nothing here was read from GitHub or the VMs.

| Link | Evidence |
|---|---|
| **Source clause** | Requirements Specification v0.2, §3.6 p. 11 and §2.3 p. 3, as cited for this chain. A-09 adds §5 p. 16, which leaves the retention period to the team. The specification PDF is not in the repository, so these page references were not re-checked here. |
| **Design and decisions** | [A-09](../../.ai/steering/decisions/A-09-history-retention.md) (MET-162, approved 2026-12-10): on deletion, revoke access, remove profile and contact data, keep issued-ticket terms and operational history, keep the references that history needs. [A-14](../../.ai/steering/decisions/A-14-identity-edit-limits.md) (MET-167): identity is not freely editable. The new event is in the [NFR-011 interaction table](../decisions/nfr-011-communication-protocols.md). |
| **Tasks** | [passenger-profile/tasks.md](../../.ai/sdd/specs/passenger-profile/tasks.md) PP-T5 to PP-T11: the delete route, the `PassengerAccountDeleted` v1 event, the notification consumer, ticketing's pseudonymous reference, tests, web, the personal-data inventory |
| **Commits** (`Req:` trailer) | [`1bb2030`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/1bb2030ea54d9327808eac457d46d09949d5ebce) "docs(policy): record A-09 retention policy (MET-162)", `Req: FR-023, FR-103, NFR-056`, 2026-12-10<br>[`da4345d`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/da4345d86c2e919058bc05467a5433896c140d7e) "feat(accounts): let a passenger delete their own account and handle personal data per A-09", `Req: FR-023, NFR-056`, `Agent: claude-code/claude-opus-5-5`, 2026-12-10 |
| **Reached `main`** | merge [`f4ae595`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/f4ae5951173d1095b4042f1464ac1f024e8ef23f) "feat(accounts): let a passenger delete their account per A-09 (MET-119)", parents `6900b55` (main) and `5cb4b10` (branch). The message was edited and names no PR number. |
| **Verification** (tests, `req` markers) | `test-core`: [`accounts/tests/test_fr023_account_deletion.py`](../../apps/core-backend/accounts/tests/test_fr023_account_deletion.py), 8 tests: access ends, profile removed and id kept, one event without PII, wrong password, roles, owner isolation<br>`test-notification`: [`notifications/tests/test_nfr056_account_deleted.py`](../../apps/notification-service/notifications/tests/test_nfr056_account_deleted.py), 8 tests: subscriptions ended and history kept, duplicate harmless, delayed and replayed delivery suppressed, unexpired token refused<br>`contracts` job: `generate_events.py --event passenger-account-deleted --check` and `validate_events.py`<br>Evidence: [`docs/testing/nfr-056-personal-data.md`](../testing/nfr-056-personal-data.md) |
| **CI run that built it** | **Not recorded in-repo.** Neither git notes nor a committed record holds the run id of the push of `f4ae595`. CI runs `build-images` on every push to `main` ([CI runs](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions/workflows/ci.yml)). |
| **Artefacts** | `ghcr.io/ase2627-metroisjustabus/metroisjustabus/core-backend:f4ae5951173d1095b4042f1464ac1f024e8ef23f` and `…/notification-service:f4ae5951…`: the tags `build-images` gives the push of `f4ae595`. The registry was not checked. Every later push to `main` contains the change too. |
| **Deployment configuration** | [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml): core-backend, core-relay, notification-service, notification-consumer; [`prod.override.yml`](../../deploy/stack/prod.override.yml): the same services; `ci.yml` `deploy-dev` and `promote-prod.yml` `deploy-prod` |
| **Deployed version** | **Pending.** No dev or prod NFR-094 deployment record is committed; the only one, `docs/testing/nfr-094-version-trace/deployment-record.json`, is a local Compose run. Production cannot be reached yet: no self-hosted `prod` runner is online, so `deploy-prod` has never run. |

**For the final report:** NFR-056 and FR-023 show the chain for a requirement that changed during the project.
1. **Decision:** the specification left history retention and account deletion to the team. Decision A-09 (MET-162,
   commit `1bb2030`, 2026-12-10) fixed them: revoke access, remove profile and contact data, and keep ticket and
   notification history behind the pseudonymous passenger id. A-14 already limited identity edits.
2. **Tasks and implementation:** tasks PP-T5 to PP-T11 turned the decision into work. Commit `da4345d`
   (`Req: FR-023, NFR-056`) implemented it: a password-confirmed `DELETE /api/core/v1/me/account`, a
   `PassengerAccountDeleted` v1 event carrying no personal data, and a notification consumer that ends
   subscriptions and suppresses later delivery. It reached `main` through merge `f4ae595`.
3. **Verification:** 16 tests in two CI jobs (`test-core`, `test-notification`) and the contract checks in the
   `contracts` job cover it, with the inventory in `docs/testing/nfr-056-personal-data.md`.
4. **Artefacts and deployment:** the change ships in the core-backend and notification-service images tagged with
   the commit SHA, deployed by the dev and prod stack files.
5. **What is missing:** the CI run id and the deployed version are not recorded in the repository. The deployed
   version stays Pending until a dev deployment record is committed and the production runner is online.
