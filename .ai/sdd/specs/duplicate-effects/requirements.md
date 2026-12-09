# MET-98 / NFR-022

Retries of the same logical purchase/validation and broker redelivery must not
duplicate committed effects. Assert caller responses and persisted identities,
entitlements, charges, events and notifications. Failures must occur after the
effect, with explicit barriers and real PostgreSQL/RabbitMQ. A different legitimate
key/event remains a different operation. No exactly-once transport guarantee.

A-04 payment simulation and A-06 channels are approved. SMTP is currently a
logging stub; external delivery remains an explicit unmet part of full closure.
