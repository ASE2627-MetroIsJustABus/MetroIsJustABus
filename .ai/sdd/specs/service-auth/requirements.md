# MET-116: service authentication requirements

Source: the human's MET-116 implementation direction, 2026-12-07; NFR-053.
That direction authorises this focused work, not approval of unresolved ADRs.

- SA-1: Existing payment and validator machine interfaces reject missing, malformed,
  invalid and human credentials before business effects; accept their configured
  service credential. An empty server credential must never authenticate.
- SA-2: The actual payment client fails closed on missing configuration and cannot
  forward its credential to another origin or accept a caller's Authorization override.
- SA-3: Relays/consumers require explicit non-guest broker credentials, use the
  configured vhost, and demonstrate valid/invalid authentication against RabbitMQ.
- SA-4: Preserve public APIs, human-role permissions, payment/event contracts and
  the disruption simulator's existing staff test-harness boundary.
- SA-5: Record real deployed positive/negative/restoration evidence, configuration,
  shared-secret identity limits, provisioning gaps and human involvement honestly.

No new identity issuer, per-device provisioning policy, JWKS rotation policy or
shared deployment is authorised by inference. Those product/security decisions
remain outside this implementation.
