# Service authentication design

Retain separate opaque bearer secrets for payment and the validator group.
They prove membership in their respective trusted group, not unique per-process
or per-device identity. Compare non-empty, whitespace-free UTF-8 token bytes
with constant-time comparison. Preserve each API's existing 401/error convention.
Human JWT authentication stays separate from these authentication classes.

The payment HTTP wrapper accepts only relative paths at its configured origin,
rejects userinfo/query/fragment in its configured base URL, never follows redirects,
and rejects caller Authorization overrides. Missing credentials fail before I/O.

AMQP continues to use PLAIN credentials on the existing local/private network.
Each real connection requires an explicit non-guest user and non-empty password;
no implicit Pika/default guest identity. Select vhost through settings. Existing
injected unit-test channels require no network credentials. Shared broker account
permissions are audited, not misrepresented as unique application identities.

Extend the existing disposable deployment and fixed probe image for NFR-053;
reuse the NFR-083 gate and browser regression. Keep original frozen baselines.
Do not introduce a second deployment stack or modify shared dev/prod.

ADR A-02/A-07 describe the disruption simulator's provisioned test staff exception
but are marked proposed. Preserve its implemented JWT/IsStaff behaviour; do not
claim ADR approval or introduce a machine bypass. Production device credential
issuing and JWKS discovery/cache remain open, not silently implemented here.
