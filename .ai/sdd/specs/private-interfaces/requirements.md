# MET-86 / NFR-004

Components interact through documented HTTP APIs/messages/events. Each business
store has an owner; runtime components must not directly access another owner's
database. Shared infrastructure and same-owner workers are permitted.

Acceptance: inspect implemented components and configurations; enforce imports,
connection aliases and credential/mount ownership with negative controls; observe
a real HTTP/event business flow, normal owner DB access and a representative
cross-owner denial in a disposable deployment. Static checks do not prove the
absence of arbitrary dynamic access. Shared dev/prod is out of scope.
