# MET-116 implementation review record

Status: agent implementation/verification record; human review and closure pending.

- Human direction authorises this scope; it does not approve proposed A-02/A-07
  records or resolve production per-device issuing/JWKS policy.
- Tests were written before the focused auth implementation. Payment tests
  reproduced empty-credential acceptance and non-ASCII TypeError before the fix.
- Actual shared group secrets remain distinct from human JWTs and from one another.
  The shared validator credential does not establish a unique device identity.
- Auth probe uses real production clients, services and broker; only expected
  HTTP 401/auth-specific broker exceptions count as auth rejection.
- Validation/restoration preserves the same idempotent request payload. The earlier
  changed-timestamp 409 was a probe defect, recorded as failure rather than auth proof.
- Existing contract mutation controls remain enabled; frozen expectations unchanged.
- PostgreSQL CI selection passed 192 tests; core 173, notification 109, payment 17,
  disruption simulator 3. The unchanged validator simulator suite has one
  closed-capture-stream logging failure; no test was weakened or hidden.
- See [execution report](../../../../docs/testing/nfr-053-service-authentication.md)
  for commands, failed attempts, deployed observations, limits and human involvement.
- Human-intervention trailer choice remains with the human: the enum cannot express
  requirements/direction/review, and no human source edits have been established.

## Validation follow-up

- Confirmed against an external allowlisted snapshot of `5acb766`, using the same
  interpreter/dependencies and verified imported source paths. Both versions pass
  the target alone, fail the whole suite and CLI-before-target pair, and pass the
  reversed pair. This is a pre-existing global logging configuration leak/test-order
  interaction; no unrelated simulator fix or test workaround is included.
- Restored original CRLF in five existing files. LF-normalised bytes match the
  successful deployed source; tracked changes shrink to 167 insertions/27 deletions.
- Post-restoration: 28 focused ticketing tests, 17 payment tests, both affected
  OpenAPI drift checks and Ruff pass. Default Git whitespace checking flags CRLF;
  explicit CRLF-aware checking passes without changing Git policy.
- Detailed commands/results are in the report and the three follow-up evidence JSON
  files. Temporary snapshots/test credentials were removed; human involvement/effort
  remain unknown and human review is pending.
