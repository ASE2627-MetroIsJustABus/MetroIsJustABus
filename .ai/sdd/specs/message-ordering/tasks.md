# MET-93 / NFR-014 implementation and verification tasks

Authorisation: human task on 2026-12-09 explicitly directs an audit, minimal consistency fixes, focused concurrency/replay tests, real-broker verification and local CI. No attribution/targeting policy change is implicitly authorised.

1. Inventory all implemented consumers and event classes; document identity, business/schema versions, transaction/ack boundaries and unresolved semantics.
2. Add focused NFR-014 tests before fixes for notification inbox races and supported occupancy ordering/activity invariants. Reuse fixtures and real PostgreSQL/RabbitMQ for concurrency/replay; use bounded polling/barriers.
3. Fix independent inbox/version consistency defects without changing event-time notification targeting or A-03 attribution. Add migrations only if needed; never edit merged migrations.
4. Seek human approval for cross-disruption or insufficient authoritative snapshot choices before implementing them.
5. Integrate focused coverage in existing relevant CI jobs, run negative controls and final relevant local gates; record exact outcomes and one AI-evidence task row.
