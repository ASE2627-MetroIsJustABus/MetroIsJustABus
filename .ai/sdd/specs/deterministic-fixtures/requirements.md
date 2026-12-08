# DATA-01 / MET-172 fixture foundation

Authorisation: human implementation/verification direction, 2026-12-07. DATA-01
is verification infrastructure, not an invented FR/NFR.

- Version service-owned native Django fixtures with stable IDs: two lines,
  ordered/shared stops, three implemented calendar conditions, explicit periods,
  trips/stop times, planned/active disruptions, ticket terms, identities and subscriptions.
- Generate credentials only at runtime. Reject mismatched targets, collisions and
  modified fixture records without overwriting them. Preserve unrelated records.
- Use fixed injected clocks and independently written expected outcomes; create
  purchase/events/notifications through actual production operations and broker paths.
- Reuse disposable deployment infrastructure. Prove concurrent environments,
  broker separation, idempotent seed and replacement/reset while another run survives.
- Reset only run-owned resources with an explicit target confirmation; never flush
  an arbitrary database. Record observed checks and limitations.

A-03 occupancy attribution is proposed and occupancy-service is absent. Occupancy
results are provisional/excluded; full acceptance of that portion remains blocked.
A-01/A-02/A-07 are also proposed records: exercise existing non-overlapping
calendar/role/disruption behaviour without claiming approval or inventing policy.
A-04 payment simulation and A-06 notification channels are approved.
