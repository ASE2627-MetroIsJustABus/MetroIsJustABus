# MET-98 / NFR-022: worktree verification

Date: 2026-12-08. Work exclusively in `.worktrees/MET-98-duplicate-effects`,
branch `MET-98-duplicate-effects`, base `4bc3ec8a5c86df31fd45d51bfaf7b4a61f31b61e`.
The four supplied files were inspected and continued; the main checkout was not
modified, and no worktree/branch was created or switched. No stage/commit/push,
Git identity, PR or issue-state change was performed.

## Existing protection and restored prerequisites

The branch contains MET-172's deterministic fixtures and isolated deployment.
The existing MET-27 reconciler (`d190edf`) is already in inspected origin/main,
but absent from this older fixture baseline. Its exact source/test/configuration
patch was checked with git apply --check and applied unstaged here. This reuses
existing production reconciliation rather than introducing another mechanism.
Its two prerequisite documentation changes retain the decision recorded in that
commit, not an approval invented by MET-98.

Only four files were initially copied. The referenced ticketing/notification
probes, stdin support and reconciler were missing. They were restored locally.
The copied coordinator's payment-summary f-string also contained an unescaped
mapping; its formatting was corrected before the fresh run. The copied report's
old results are not validation of this checkout. Only evidence generated below
is used for this handoff. Original four-file copies are preserved in task scratch.

## Audit: existing guarantees

| Boundary | Logical identity and conflict | Transaction / database backstop | Retry behaviour |
|---|---|---|---|
| Purchase API | Authenticated passenger + purchase operation + Idempotency-Key; canonical fingerprint includes type, price, simulation token; mismatch 409 | `uq_purchases_passenger_key`; first transaction stores pending purchase/snapshot; payment outside transaction; finalizer locks purchase, atomically completes purchase + ticket + issuance history + outbox | Pending replay 202 without a new payment; terminal stored response replay; no automatic terminal failure of uncertain payment |
| Payment simulator | Purchase UUID, not passenger key; fingerprint amount/currency/token; mismatch 409 | Simulator's own SQLite transaction; `uq_payments_idempotency_key`, `ck_payments_single_charge` | Approved response replay retains payment UUID and chargeCount=1; not a real financial provider |
| Ticket issuance | Purchase UUID | Finalizer row lock and `uq_tickets_purchase`; one deterministic UUIDv5 TicketPurchased event and unique outbox event_id | A repeated finalizer is a no-op; MET-27 reconciles using the original purchase UUID/payment payload |
| Validation | Validator UUID + validation operation + Idempotency-Key; current implementation fingerprints ticket, validator and normalized usedAt; mismatch 409 | Ticket `select_for_update`; attempt + entitlement + lifecycle transition in one transaction; partial unique `uq_validation_attempts_validator_idempotency_key` | Reconstructs response from stored attempt before spending again; retry carries identical usedAt; distinct identities are not deduplicated by payload |
| Outbox relay | Stable eventId, not publication attempt | Per-row transaction, `select_for_update(skip_locked=True)`, named pending status; persistent publication, mandatory routing, confirms and return handling | Failure/uncertainty leaves pending; retry retains eventId; transport remains at least once |
| Purchase-confirmation consumer | eventId; notification `(eventId, passengerId, channel)` | Atomic InboxEvent + NotificationRecord + InboxNotification; unique event_id, `uq_notifications_event_passenger_channel`, `uq_inbox_notifications_passenger_event` | Acknowledges after handler transaction; duplicate returns already_processed without redispatch |

Existing tests already cover repeated purchase/validation requests, payload
conflicts, concurrent purchase/validation processing, rollback, fake-channel
confirmation failures, notification handler replay and acknowledgement ordering.
The old broker integration republishes a message explicitly: it does not establish
an actual unacknowledged delivery/requeue window. MET-98 adds that observation
and real socket response loss after effects have committed.

Validation currently allows an absent key. The guarantee tested here requires a
caller to preserve the same logical request identity; a keyless new request cannot
be inferred to be a retry from matching payload. Validator credentials are the
current shared service-token mechanism, not a new per-device identity policy.
No retention/expiry policy is introduced; persisted identities are not expired by
these paths. Accepted validation currently writes lifecycle state, not a
TicketValidated outbox event; event emission remains a separate existing feature
gap. This task asserts unchanged state/history/outbox counts on replay.

## Failure locations and proof

The [ticketing probe](../../apps/ticketing-service/purchases/tests/post_effect_probe.py)
runs the unchanged production Django WSGI application in a test-owned loopback
server. Authentication runs normally: a real core-issued passenger JWT is supplied
via stdin, and validator requests use the disposable service's configured token.
Unauthenticated controls return 401. The business SystemClock is injected with
DATA-01's existing AT; JWT expiry stays wall-clock based.

The forwarding proxy receives the full actual upstream HTTP response and checks
state through its own PostgreSQL connection. Only then does it close the caller's
socket without an HTTP response. There is no timing guess or canned business
result. The caller observes RemoteProtocolError. Servers and handlers close in
finally blocks; proxies listen only on 127.0.0.1 inside the disposable container.

| Scenario | Barrier and caller result | Persisted / retry assertions |
|---|---|---|
| Purchase result lost | Real WSGI 201 fully received; separate connection sees COMPLETED, one ticket and event; caller socket closes | Same passenger/payload/key returns 201 with same ticket/purchase; snapshot unchanged; changed payload 409; same payload/new key produces a different legitimate purchase |
| Payment approval lost | Proxy receives real payment-sim 200 APPROVED, then closes before HttpPaymentClient receives it | Purchase returns 202 PENDING, no ticket/event; provider inspection sees committed approval and chargeCount=1; pending retry does not increase provider requestCount; advance injectable clock, run real MET-27 reconciler; one ticket/event, terminal 201 replay, payment chargeCount still 1 |
| Validation result lost | Real authenticated WSGI 200 ACCEPTED fully received; separate connection sees one attempt and nine journeys remaining; socket closes | Same request/key returns identical response and attemptId; attempts, journeys, version, history and outbox unchanged; changed usedAt/key conflict 409; separate ticket/request is accepted as legitimate control |
| Publisher uncertainty | Real mandatory publication completes with broker confirmation; test wrapper raises before relay can observe success | Outbox remains PENDING; real relay retry marks PUBLISHED with same eventId; both publications reach the consumer safely |
| Consumer commit, ack lost | Real handler commits; at basic_ack boundary a fresh DB connection sees one processed event/record/inbox; actual AMQP connection closes without ack/nack | RabbitMQ delivers same eventId with redelivered=true to reconnected real consumer; status already_processed; all three counts remain one; repeated publication is also deduped and separate legitimate events are processed |

The [notification probe](../../apps/notification-service/notifications/tests/post_effect_probe.py)
uses a test-only BaseException at the acknowledgement barrier to model worker
termination, bypassing normal exception-to-DLQ handling. It never directly calls
the handler twice as a substitute for broker evidence. Both deliveries use real
basic_get and the production consumer callback. Only this generated project's
continuous consumer is stopped so it cannot race the barrier observer.

Probe files remain excluded by the existing Docker ignore rules. They are copied
only into the disposable containers' /tmp; no fault-injection endpoint or test
dependency enters a production image.

## Fresh worktree verification

```sh
uv run tests/system/run_duplicate_effects.py --evidence docs/testing/met98-worktree-validation.json
```

This invokes one generated disposable deployment with real PostgreSQL and RabbitMQ,
using existing DATA-01 native seeds and injected business time. The real core login
issues a passenger JWT supplied only through stdin; validator calls use the actual
disposable configured service token. No production fault endpoint or authentication
bypass is added. Test probes are copied to disposable /tmp, remaining excluded
from runtime images by the existing Docker ignore rules.

The proxy fully receives an actual upstream response and verifies committed state
through a separate PostgreSQL connection before closing the caller socket. Payment
approval is stored by real payment-sim before its response is discarded. Pending
replay must not increase the provider request count; the real reconciler retries
with the original purchase UUID after advancing the injectable clock.

The real consumer commits its inbox/notification processing; at its basic_ack
boundary a fresh DB connection verifies committed rows, then its actual AMQP
connection closes without acknowledgement. A test-only BaseException models worker
termination so normal exception-to-DLQ handling cannot turn this into another path.
Recovery must observe RabbitMQ redelivered=true and identical eventId. A distinct
legitimate event and a same-id publication duplicate are both checked.

Publisher uncertainty is explicitly a test wrapper: real confirmed mandatory
publication succeeds, then the wrapper hides confirmation from the relay. The
row must remain pending and retry with the same eventId. No exactly-once transport
claim follows from this test.

The same environment runs ticketing's PostgreSQL CI selection, including its
concurrency cases, and notification's purchase/dedupe/services/inbox regressions.
Test dependencies and an allowlisted repository source copy live only in /tmp;
repository-relative contracts remain available. Neither the old browser scenario
nor other ticket runners/backend suites are repeated. Both affected services run
manage.py makemigrations --check --dry-run. No models or migration files change.

Fresh semantic results: [met98-worktree-validation.json](met98-worktree-validation.json).
Exact commands/exits and compact source identity:
[environment](met98-worktree-validation-environment.json). The command completed with **exit 0** on the first fresh worktree attempt;
cleanup exit 0. No historical counts are substituted.

| Check | Fresh observed result |
|---|---|
| Purchase after committed response loss | Caller RemoteProtocolError; upstream 201; retry 201 and identical full receipt; one purchase/ticket/event; changed payload 409; a new key creates a separate purchase |
| Validation after committed response loss | Caller RemoteProtocolError; upstream 200 ACCEPTED; identical replayed body/attempt ID; one attempt, nine journeys remaining; unchanged version/history/outbox counts; conflict 409; distinct ticket/request accepted |
| Payment approval response loss | Provider approved before dropped response; purchase/replay 202 without another provider request; real reconciliation yields terminal 201; one ticket/event and one charge, stable payment ID |
| Consumer commit before acknowledgement loss | Fresh connection observed processed/record/inbox counts 1/1/1; actual connection closed; recovered broker delivery has redelivered=true and the same eventId; all counts unchanged |
| Repeated publication and legitimate events | Confirmed publication hidden from relay leaves PENDING; same eventId retry PUBLISHED; duplicate publication already_processed; two other legitimate events processed; final records/inbox/processed events each 3 |
| PostgreSQL ticketing regression | 205 passed, 3 warnings, 9.07 seconds; exit 0 |
| PostgreSQL notification selection | 30 passed, 1.70 seconds; exit 0 |
| Migration drift | Both manage.py makemigrations --check --dry-run calls exited 0 |

The Pika warnings were deprecations. No test was weakened, skipped or xfailed to
obtain these results. Exact pytest arguments/selections and output are in the
semantic JSON, and process commands/exits are in its environment companion.
The payment observation labels the provider operation identity as purchase_id;
its source is Payment.idempotency_key, equal to Purchase.id. No credential-shaped
label or value exemption was added to suppress a finding.

[Cleanup audit](met98-worktree-cleanup.json): no containers, networks, volumes or
owned image tags remain for the generated project. Existing runner cleanup also
removed generated credentials and temporary source/dependency copies.


## CI and scanners

The existing read-only deployed-contracts job gains one invocation of this focused
runner. Other jobs and deploy configuration are unchanged; CI keeps --no-migrations.
No API/event contract changes are introduced. Hosted CI and shared dev/prod were
not executed. `uvx ruff check .` and `uvx ruff format --check .` exited 0 (471 files
already formatted). PyYAML parsing/comparison against HEAD confirmed only the
intended deployed-contracts step changed; every other job/step is identical.
CRLF-aware whitespace checking passed, preserving existing settings endings:
`git -c core.whitespace=blank-at-eol,blank-at-eof,space-before-tab,cr-at-eol -c core.safecrlf=false diff --check`.

Gitleaks 8.30.1 matches CI. The official Windows release archive SHA-256 was
verified as `d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e`.
`gitleaks git --redact --log-opts='--no-merges origin/main..HEAD' .` exited 0;
that range contains zero commits because this task is uncommitted and its base
is already in inspected origin/main. It is not claimed to scan working changes.
Actual tracked diffs were separately scanned via `gitleaks stdin --redact`
with default rules: exit 0, no findings. Complete new files were copied to a
temporary path-preserving snapshot and scanned with `gitleaks dir --redact`
using repository and default-only configs: both exit 0, no findings. No broad
exemption, ignored fingerprint or disabled rule was introduced. Unchanged
baseline prose in prerequisite files is not part of the task diff.


## Acceptance and external delivery

| Criterion | Evidence and scope |
|---|---|
| 1: retries/redelivery cannot duplicate issuance, validation or notification | Stable request keys plus DB uniqueness/atomicity, pending recovery and event inbox; verified for implemented in-app paths; external email remains unmet |
| 2: caller results and persisted state | HTTP status/body, independent committed-state barriers, charge/request counters, stable IDs, entitlement/history and notification counts |
| 3: failure after effect in all three operations | Real purchase/validation/payment response loss plus consumer commit before actual AMQP connection interruption and broker redelivery |

A-06 requires in-app plus sandbox email. The default email dispatcher in this
baseline only logs; purchase confirmations use IN_APP. No provider idempotency,
SMTP send/retry or ambiguous external-delivery outcome is implemented or verified.
Database notification deduplication cannot prove exactly-once SMTP delivery.
Legitimate retries are not suppressed and no channel exception is approved here.
Full MET-98/NFR-022 closure remains partial even if every implemented-path check
passes. The tested implementation can be handed to human review with that gap
explicit. Occupancy/A-03 is not needed for this deduplication task and is unchanged.
Human direction/submission control are observed; code intervention, approval and
measured effort are unknown.

## Exact change inventory and readiness

Ready for human review for the implemented paths; full NFR-022 closure remains
partial for external delivery. Main checkout and other worktrees were not modified.

Tracked `git diff --stat` (new files listed separately):

```text
 .ai/sdd/specs/ticket-purchase/requirements.md |   4 +-
 .ai/steering/tech-stack.md                    |   2 +-
 .github/workflows/ci.yml                      |   2 +
 apps/ticketing-service/config/env.py          |   5 +
 apps/ticketing-service/config/settings.py     |   4 +
 apps/ticketing-service/purchases/services.py  | 140 +++++++++++++++++++++++++-
 docs/ai-evidence/log.csv                      |   1 +
 tests/system/run_distributed_architecture.py  |   6 +-
 8 files changed, 158 insertions(+), 6 deletions(-)
```

New files relative to HEAD (including the four supplied untracked files):

- `.ai/sdd/specs/duplicate-effects/design.md`
- `.ai/sdd/specs/duplicate-effects/requirements.md`
- `.ai/sdd/specs/duplicate-effects/review.md`
- `.ai/sdd/specs/duplicate-effects/tasks.md`
- `apps/notification-service/notifications/tests/post_effect_probe.py`
- `apps/ticketing-service/purchases/management/__init__.py`
- `apps/ticketing-service/purchases/management/commands/__init__.py`
- `apps/ticketing-service/purchases/management/commands/reconcile_purchases.py`
- `apps/ticketing-service/purchases/tests/post_effect_probe.py`
- `apps/ticketing-service/purchases/tests/test_reconciler.py`
- `apps/ticketing-service/purchases/tests/test_reconciler_payment_sim.py`
- `docs/testing/met98-worktree-cleanup.json`
- `docs/testing/met98-worktree-validation-environment.json`
- `docs/testing/met98-worktree-validation.json`
- `docs/testing/nfr-022-duplicate-effects.md`
- `tests/system/duplicate_effects.py`
- `tests/system/run_duplicate_effects.py`
- `tests/system/tests/test_duplicate_effects.py`

Final scanner scope: 8 tracked diffs and 18 complete new files; no findings.
The complete-new-file scans passed both repository and default-only rules.
