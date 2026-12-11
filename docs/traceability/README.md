# Requirement-to-release traceability (TRACE-01)

[`matrix.md`](matrix.md) and [`matrix.csv`](matrix.csv) trace every original requirement (FR, NFR) and every
decision (A-xx) through a fixed chain:
- the Linear issue;
- design and decision documents;
- planned and implemented tests;
- commits and PRs;
- evidence documents;
- build artefacts;
- the deployment configuration;
- the deployed version.

Both files are **generated** by [`scripts/traceability/build_matrix.py`](../../scripts/traceability/build_matrix.py).
Do not edit them by hand. Nothing in them is invented: a link exists only where the source shows it, and anything
missing is written **Pending**.

## Sources

| Source | Gives | Read from |
|---|---|---|
| [`linear-issues.json`](linear-issues.json) | the requirement list: Linear id, title, status, labels (priority `M`/`S`/`C`, component), assignee handle, URL | working tree (snapshot exported 2026-12-11, 193 issues: 78 FR, 72 NFR, 14 A-xx, 29 other issues not traced) |
| The repository at the **source commit** | everything else | `git grep`, `git show`, `git log` at that commit, so the result depends only on the commit and the snapshot |

## Regenerate

1. **Re-export Linear when issues changed.**
   - Overwrite `linear-issues.json` with the same shape: `{"exported": "YYYY-MM-DD", "issues": [{"id", "title",
     "status", "labels", "assignee", "url"}]}`.
   - Titles must start with the requirement id (`FR-033 · …`).
   - Assignees are GitHub handles; no e-mail addresses.
   - The tool used for the 2026-12-08 and 2026-12-11 exports is **not recorded** in the file. Any Linear API or MCP export that
     produces this shape works.
2. **Rebuild against `main`:**

   ```bash
   git fetch origin
   uv run --no-project python scripts/traceability/build_matrix.py            # source = origin/main
   uv run --no-project python scripts/traceability/build_matrix.py --commit <sha>   # or a given commit
   ```

3. **Check the committed matrix:**

   ```bash
   uv run --no-project python scripts/traceability/build_matrix.py --check
   ```

   - It rebuilds the matrix for the source commit named in `matrix.md`, and fails if `matrix.md` or `matrix.csv`
     differs: a hand edit, a changed snapshot or a changed generator.
   - It also prints how many commits HEAD is ahead of that source. Every new commit adds facts, so "ahead" is
     expected; regenerate before each milestone or delivery.
   - This check is **not** in `scripts/ci-check.sh`. That runner "mirrors `.github/workflows/ci.yml`; CI stays the
     authority" ([ci-local-check tasks](../../.ai/sdd/specs/ci-local-check/tasks.md)), and CI does not run this
     check, so it stays a documented command.
   - It is not a CI step either (MET-136). It reads `git log` and `git grep` at the source commit, which needs the full
     history (`fetch-depth: 0`) rather than CI's shallow checkout. And the committed source commit is replaced by every
     regeneration, so the step would have to change two things in a job, not add one cheap step. It does not depend
     on Linear, since it reads the committed snapshot.

## Columns

| Column | Meaning |
|---|---|
| ID, Linear, Title, Priority, Components, Linear status | From the snapshot. Priority: `M` Must, `S` Should, `C` Could. Decisions carry no priority label ("not labelled"). Components are the Linear component labels mapped to repository components. |
| Design / decision | Files under `.ai/sdd/specs/`, `.ai/steering/decisions/` and `docs/decisions/` that mention the ID |
| Planned verification | The subset of those that are a spec's `requirements.md` (acceptance criteria) or `tasks.md` (planned tests) |
| Tests in CI | Python test files with `@pytest.mark.req("<ID>")` whose CI job runs them. The job and marker rules come from `ci.yml`: `test-core`, `test-notification`, `test-metro-common`, `test-disruption-sim` and `test-validator-sim` run `-m "not integration and not system"`; `test-ticketing`, `test-occupancy` and `test-payment-sim` run `-m "not system"`; `deployed-contracts` runs `contracts/deployed/tests` and `tests/system/tests/test_data01_safety.py`. A file counts as in CI unless its module-level `pytestmark` carries a marker its job excludes; per-test markers are not split out. |
| Tests not in CI | Marked files that no CI job runs: `tests/architecture` (no job), other `tests/system` files, or files whose `pytestmark` is excluded by their job |
| Executed / passed | **Not in the repository.** CI executes the in-CI tests on every PR and push ([CI runs](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions/workflows/ci.yml)). The matrix records which job runs a test, never a pass. |
| Commits (Req:) | Non-merge commits reachable from the source commit whose `Req:` trailer lists the ID: count, latest short SHA and date. The trailer rule exists since 2026-12-06, so earlier work shows no commit here. |
| PRs / merges | How those commits reached `main` on its first-parent line: `#N` for a "Merge pull request #N" merge; `merge <sha>` for the 19 merges whose message was edited and names no PR |
| Evidence docs | `docs/testing/**/*.md` that mention the ID, plus `docs/testing/<id in lower case>*.md` named after it (for example `nfr-052-tls.md` for NFR-052; `fr-0091-…` does not match FR-009) |
| Build artefact | `ghcr.io/<repo>/<component>:<sha>`. The `build-images` job builds core-backend, ticketing-service, notification-service, occupancy-service and payment-sim, tagged with the commit SHA, and pushes on push events. Listed only when the requirement has a test or a `Req:` commit and its component (from labels or test paths) is one of those images. The registry itself is not checked. |
| Deployment config | Where the requirement's components run. Components come from the Linear labels, the built images of its tests and `Req:` commits, and `apps/web` or `simulators` tests. They are matched to the services of `deploy/stack/dev.yml` that run a `ghcr.io/${REPO}/<image>:${TAG}` image, then listed with the services `prod.override.yml` changes, the `deploy-dev` (`ci.yml`) and `deploy-prod` (`promote-prod.yml`) jobs, and `apps/web/nginx.conf` for the web image. **N/A: <reason>** for requirements that are never deployed: decisions A-xx and the AI-evidence process requirements NFR-110 to NFR-114. **Pending** when no deployable component is labelled or tested; the generator does not guess one. |
| Deployed | `<environment> <revision> (<record>)` from a committed NFR-094 `deployment-record.json` of environment `prod` or `dev`, when its revision of one of the requirement's images contains the requirement's latest `Req:` commit (`git merge-base --is-ancestor`). Otherwise **Pending**. At `d851f5b` the only committed record is a local Compose run (`local-met83`), so every row is Pending. The dev deploy job writes its record to the run, not to the repository. |
| State | Derived only from the columns above (rule below) |

**State rule**, in order:
1. **Done-with-evidence:** at least one marked test (in or out of CI) **and** at least one evidence document.
2. **Implemented-no-evidence:** otherwise, at least one `Req:` commit.
3. **Tests-only:** otherwise, at least one marked test (typically work from before the trailer rule).
4. **Pending:** none of these.

The state does not use the Linear status, which is shown separately.

## Representative chains

- **NFR-056 / FR-023 (account deletion), changed by decision A-09:** [chain-nfr-056.md](chain-nfr-056.md). It
  follows the chain from source clause to decision, tasks, commits, tests, artefacts and deployed version, and is
  written for the final report.
- **NFR-012 / MET-91**, below, from the first version of the matrix.

### NFR-012 / MET-91 (timeouts and failure behaviour for every call)

| Link | Evidence |
|---|---|
| Linear issue | [MET-91](https://linear.app/metroisjustabus-ase/issue/MET-91/nfr-012-define-timeouts-and-failure-behaviour-for-every-call): Must, status Done |
| Spec | [`.ai/sdd/specs/call-timeouts/`](../../.ai/sdd/specs/call-timeouts/): [requirements](../../.ai/sdd/specs/call-timeouts/requirements.md), [design](../../.ai/sdd/specs/call-timeouts/design.md), [tasks](../../.ai/sdd/specs/call-timeouts/tasks.md) (planned verification) |
| Commits with `Req: NFR-012` | [`e1228e6`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/e1228e6) "feat(platform): bound every inter-component call and define failure results" and [`c7e5cc5`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/c7e5cc5) "fix(contracts): give the payment contract check the HTTP timeout settings". Both have `Agent: claude-code/claude-opus-5-5` and `Human-Intervention: none`, and are dated 2026-12-07. A third commit, `fe7e9a1` (MET-41, occupancy), also lists NFR-012. |
| PR | [#68](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/pull/68), merged into `main` as [`c7c83e9`](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/commit/c7c83e9cc6b9b86f3eea9ce7380018d5d3d6e106) on 2026-12-08 |
| Tests with `req("NFR-012")`, all in CI | `test-core`: [`common/tests/test_nfr012_settings.py`](../../apps/core-backend/common/tests/test_nfr012_settings.py), [`outbox/tests/test_nfr012_rabbitmq_connection.py`](../../apps/core-backend/outbox/tests/test_nfr012_rabbitmq_connection.py)<br>`test-notification`: [`common/tests/test_nfr012_settings.py`](../../apps/notification-service/common/tests/test_nfr012_settings.py), [`notifications/tests/test_nfr012_consumer_connection.py`](../../apps/notification-service/notifications/tests/test_nfr012_consumer_connection.py)<br>`test-ticketing`: [`common/tests/test_nfr012_settings.py`](../../apps/ticketing-service/common/tests/test_nfr012_settings.py), [`outbox/tests/test_nfr012_rabbitmq_connection.py`](../../apps/ticketing-service/outbox/tests/test_nfr012_rabbitmq_connection.py), [`purchases/tests/test_nfr012_payment_timeouts.py`](../../apps/ticketing-service/purchases/tests/test_nfr012_payment_timeouts.py) |
| CI execution | Those jobs run on every PR and on push to `main` ([CI runs](https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus/actions/workflows/ci.yml)). This matrix records no specific pass. |
| Build artefact (rule) | On the push of `c7c83e9` to `main`, `build-images` tags `ghcr.io/ase2627-metroisjustabus/metroisjustabus/<component>:c7c83e9cc6b9b86f3eea9ce7380018d5d3d6e106` for core-backend, notification-service and ticketing-service, among others. The registry was not checked. |
| Evidence | [`docs/testing/nfr-012-timeouts.md`](../testing/nfr-012-timeouts.md) |
| Deployed version | **Pending** (no dev or prod deployment record committed) |

## Limitations

- **Tests are counted per file.** One file can hold several tests. Per-test markers that exclude a single test from
  CI are not split out.
- **TypeScript tests are not traced.** The web app's tests carry no `req` marker.
- **Only `Req:` trailers link commits.** Commits from before 2026-12-06 carry none.
- **PR numbers come from git only.** Merges with an edited message are shown by merge SHA, not PR number.
- **"Mentions" are text matches.** A design or evidence document that mentions an ID only in passing still counts as
  a link.
- **Generated from `origin/main` (`d851f5b`, 2026-12-11).** Work on open branches appears only after it is merged and
  the matrix is regenerated.
- **Deployed versions need committed records.** The dev deploy job keeps its NFR-094 record as a run artefact, and
  production has never deployed (no `prod` runner online). Until a dev or prod record is committed, every row stays
  Pending.
- **Deployment config follows components, not behaviour.** A cross-cutting requirement with no component label or
  marked test (for example NFR-052, TLS at the web nginx) shows Pending even when its configuration exists. Labelling
  it in Linear links it on the next run.
- **Rule tests:** `tests/traceability/test_nfr087_matrix.py` (`@pytest.mark.req("NFR-087")`). No CI job runs
  `tests/traceability`; run it with
  `uv run --no-project --python 3.13 --with pytest python -m pytest tests/traceability -q`.
