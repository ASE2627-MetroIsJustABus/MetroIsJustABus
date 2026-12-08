# Fixture design

Use Django's existing JSON serializer/fixture format, separate files and native
management commands in each owning service. Existing seed_network/seed_ticket_types
remain unchanged: their update_or_create behaviour is unsuitable for immutable,
guarded test definitions and explicit modified-row rejection.

A small cross-cutting adapter validates ownership/target, compares all specified
fields before any writes, and saves only missing deserialized fixture objects in
one transaction. It contains no shared domain model. Runtime password hashes are
resolved only in core; hashes are verified rather than regenerated on repeated seed.

Reset replaces only the disposable Compose environment created by the runner,
including its databases and broker. There is no model-delete or flush command.
Require exact run target and explicit confirmation. The existing demonstration's
setup/cleanup is reused through an optional callback; ordinary contract/browser
flows remain unchanged. Two live environments are held concurrently; A is mutated,
destroyed and recreated while B's records and queued message are checked intact.

Business operations accept the existing Clock protocol; pass fixed clocks directly
to production services without changing global production time or human JWT expiry.
Runtime IDs/hashes/ports/credentials are distinct from deterministic base references
and canonical business outcomes. Expected values live separately from fixtures.
