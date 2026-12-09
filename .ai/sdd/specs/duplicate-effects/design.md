# Post-effect communication-failure design

Reuse the existing DATA-01 disposable deployment and native fixtures. This branch
starts at 4bc3ec8; reuse the exact MET-27 reconciler patch d190edf, already merged
in origin/main, without committing/merging or changing the requested branch.

Run the production WSGI application with its clock injected in a test-owned
loopback server. A test proxy receives the full actual response, checks committed
state through a separate connection, then closes the caller socket without an
HTTP response. Use that barrier for purchase, validation and payment approval.

The real consumer processes an actual relay-produced event. At its acknowledgement
boundary, inspect committed state, close the AMQP connection and model process
termination with a test-only BaseException. Reconnect and verify broker delivery
metadata, eventId and deduplicated state. Confirmed-send/local-confirm-loss retains
the outbox identity. Probes are copied to disposable /tmp, never runtime images.
