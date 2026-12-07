# Deployed interface contracts (NFR-083)

`--verify-service-auth` additionally verifies NFR-053 using actual payment and
validator clients plus real broker authentication failures/restoration. It includes
the existing contract and browser regression; CI uses this combined option.
See [the service-auth report](../../docs/testing/nfr-053-service-authentication.md)
for group identity boundaries, configuration, commands and observed limitations.

Run from the repository root with Docker and uv:

```sh
uv run tests/system/run_distributed_architecture.py --verify-contracts --evidence /path/to/new-evidence.json
```

This extends the existing disposable deployment, using real application images,
PostgreSQL databases, the payment provider's SQLite database, RabbitMQ and the
notification consumer. The fixed probe image contains the real ticketing payment
client plus test-only schema validation dependencies. HTTP hooks observe actual
traffic; they never replace transport or responses. Event tests purchase through
HTTP, capture the real relay message on an exclusive queue, validate it, and query
the real passenger inbox API for its persisted confirmation.

For each interaction the same probe runs against the baseline (exit 0), a
temporary incompatible provider/producer image (exit 2), and the restored image
(exit 0). The gate accepts a negative control only for its specific missing-field
assertion. Startup, authentication, transport and infrastructure failures fail
the overall gate. Event rejection must also reach the real consumer's DLQ without
creating notification records. Production source is never edited by the runner.

To test the top-level gate itself, add `--contract-candidate http` or
`--contract-candidate event`. This breaks the initial disposable build context;
the ordinary baseline check must fail and the runner must exit nonzero. Remove
the option and use a new evidence path to restore normal verification.

## Preserved initial expectations

`baselines/` copies the initial payment API v1 (OpenAPI document version 1.0.0)
and TicketPurchased v1 expectations from source revision
`8aa5302375990cbf66b56aee59431c9c75e8fa36`. These files are deliberately independent
of schema regeneration. Do not update them merely to make a candidate pass.
Supporting a new version requires explicit compatibility review and retaining
the expectations for every supported older version.

No trustworthy released image/version baseline was established. This is initial
contract verification against preserved expectations, not proof of compatibility
with an already released consumer or of rollout/rollback safety. The receiver and
client implementations are fixed during each candidate cycle. Recorded image IDs
and source hashes identify exactly what ran, including uncommitted changes.

See [the NFR-083 report](../../docs/testing/nfr-083-interface-contracts.md) for
the interface inventory, evidence, CI dependencies and remaining limitations.
