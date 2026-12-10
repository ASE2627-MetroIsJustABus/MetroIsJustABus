# MET-96 agent verification

Human review/approval: pending. Human intervention and measured effort: unknown.

- Static guard: 16 tests pass (6 positive checks, 10 negative controls that each fire on a seeded violation).
- Deployed run on real containers passed on its first complete attempt: consultation of lines, stops and
  schedules unchanged and 200 while notification-api and notification-consumer were stopped; register, sign-in
  and ticket purchase worked; notification functions answered `DEPENDENCY_UNAVAILABLE`; the purchase event
  stayed in the durable queue and reached the inbox exactly once after restart.
- Two earlier attempts stopped at image build because of sandbox network limits (TLS interception, blocked
  Debian mirrors), not because of the check. See the limitations in
  [the report](../../../../docs/testing/nfr-020-component-isolation.md).
- No product code changed; no open assumption was decided. Occupancy outage, UI degraded mode and latency
  targets remain open (MET-99, NFR-024, section 3.5).
