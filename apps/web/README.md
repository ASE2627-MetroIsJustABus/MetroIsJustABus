# Passenger web application

Minimal functional React/Vite/TypeScript passenger flow for MET-83 / NFR-001:
register/sign in through core-backend, browse real ticket types, purchase using
ticketing/payment-sim, and view the independently persisted notification inbox.
It is a limited passenger application, not the complete product UI.

From this directory:

```text
npm ci
npm run generate:api
npm run generate:api -- --check
npm run lint
npm run build
```

API clients use `openapi-fetch` and generated `openapi-typescript` declarations.
Generation reuses the repository's secret-free schema generator and the actual
selected API views. It requires uv and the service Python dependencies; it never
loads service dotenv files or runtime secrets. Generated declarations are
included in source so the production Docker build needs only npm.

All UI labels are i18n keys. Server state uses TanStack Query; authenticated
queries are keyed by user, tokens are memory-only, and signing out cancels and
clears cached state. A failed purchase request retains its idempotency key for
a retry of the same ticket selection. The UI displays only simulated payments.

`Dockerfile` builds a static, non-root nginx application. Its same-origin proxy
routes `/api/core`, `/api/ticketing` and `/api/notifications` to separate backend
containers. Sharing an ingress origin does not combine backend applications.
The `browser` target is test-only and contains Chromium/Playwright.

For the complete local deployment and automated browser test, run from the
repository root:

```text
uv run tests/system/run_distributed_architecture.py --evidence docs/testing/nfr-001-final.json
```

Use a new evidence filename each run. The existing runner creates isolated
credentials/databases, starts all services, drives the actual browser UI and
cleans up. See the [architecture report](../../docs/testing/nfr-001-distributed-architecture.md).
No shared-dev deployment or production readiness is implied. MET-147 retains
shared broker/worker/ingress deployment and operational verification.
