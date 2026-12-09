# Ownership and interface verification

Reuse the NFR-032 entity map and AST/PyYAML architecture suite. Add pure source
and deployment validators plus mutation controls in the same suite. Inspect the
existing dev Swarm and local Compose definitions, without reading secret values.

Reuse the existing disposable deployment's fixture callback; build only its four
backend images, seed native DATA-01 inputs, make an authenticated real purchase,
publish through the production relay and observe the actual consumer/inbox API.
Inspect each running owner's own connection and compare configured credential
resource mappings. Attempt cross-owner PostgreSQL connections with only the
calling application's existing credentials and bounded timeouts. Record actual
authentication rejection separately from TCP reachability.

Occupancy is included in source/configuration review, not added to the existing
local stack. No occupancy attribution policy is selected. Shared host/broker/
network/contracts do not grant foreign database credentials. No new business
endpoint/event or decomposition is needed if the current audit remains compliant.
