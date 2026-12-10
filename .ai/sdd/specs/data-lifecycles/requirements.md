# MET-82 / FR-105 — Separate stable and operational data lifecycles

Source: Requirements Specification v0.2, section 2.11, p. 8. Priority M (Must).

> Stable network data (lines, stops) shall be managed separately from fast-changing operational data (trips,
> disruptions, tickets, validations, subscriptions, notifications), since they have different lifecycles.

Acceptance (MET-82 proposed criteria):
- **FR-105-AC1** The model and interfaces distinguish stable lines and stops from changing operational entities.
- **FR-105-AC2** Lifecycle tests show that routine operational changes do not incorrectly overwrite stable network
  definitions or required history.

Out of scope: retention enforcement and historical query functions. The
[A-09 decision](../../../steering/decisions/A-09-history-retention.md) sets the retention policy.
No schema, API or event contract changes.
Depends on MET-106 (NFR-032 entity ownership map), which this work builds on.
