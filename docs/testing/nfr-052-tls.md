# NFR-052: external traffic over TLS (MET-115)

NFR-052 (Must): all external traffic uses TLS. Tasks: T-09 to T-15 in
[environments/tasks.md](../../.ai/sdd/specs/environments/tasks.md). Decisions came with the ticket; recorded
2026-12-10.

## What is external, and where TLS ends

| Traffic | Entry | TLS |
|---|---|---|
| Browser → web app and `/api/core/`, `/api/ticketing/`, `/api/notifications/`, the public occupancy crowding route | web nginx, published port **8443** | **terminates at the web nginx** ([`nginx-tls.conf`](../../apps/web/nginx-tls.conf), included into [`nginx.conf`](../../apps/web/nginx.conf)) |
| Validators and other clients → `https://<host>:8443/api/ticketing/v1/validations` | same, through the `/api/ticketing/` prefix | same |
| Anything on plain HTTP port 8080 | web nginx | answers **308** to `https://<host>:8443<same path>` (keeps method and body); only `/health/*` is served on HTTP, for probes |
| Direct API ports 8000–8003 | each API | **no TLS**: dev keeps them for system tests and validators on the internal network (limitation) |
| Service to service (APIs, RabbitMQ, PostgreSQL) on the Swarm overlay networks | internal | no TLS: not external, so not required by NFR-052 |

**TLS settings:**
- `listen 8443 ssl` (unprivileged, next to 8080), HTTP/2;
- `ssl_protocols TLSv1.2 TLSv1.3` only;
- TLS 1.2 ciphers are ECDHE with AES-GCM or ChaCha20-Poly1305;
- session tickets off;
- HSTS `max-age=31536000` on HTTPS answers only.

**The switch:** [`40-web-tls.sh`](../../apps/web/docker-entrypoint.d/40-web-tls.sh) runs at container start.
- With both `/run/secrets/web_tls_cert` and `web_tls_key` present as readable files, it installs the TLS listener and
  turns the HTTP redirect on.
- With neither, the image serves plain HTTP as before; the system-test compose and the local compose mount no
  certificate.
- `deploy/stack/dev.yml` sets `WEB_TLS=required`, so on Swarm a missing certificate stops the container instead of
  silently serving HTTP.
- One file without the other always stops it.

## Certificate handling and rotation

- `scripts/infra/setup-dev-host.sh` creates `web_tls_cert` and `web_tls_key` together, only when both are missing:
  - self-signed, RSA 2048, SHA-256;
  - `CN=metro.dei.uc.pt`, SANs `DNS:metro.dei.uc.pt,IP:10.17.0.81` (`TLS_SANS`);
  - valid 365 days (`TLS_DAYS`).
- No Let's Encrypt.
- **A real certificate:** on a host without the secrets, pass both files:
  `--secret-file web_tls_cert=fullchain.pem --secret-file web_tls_key=key.pem`.
- **Rotation:** Swarm secrets are immutable and a secret in use cannot be removed. Create new names and swap them
  under the same target:
  ```
  docker secret create web_tls_cert_2027 fullchain.pem
  docker secret create web_tls_key_2027 key.pem
  docker service update \
    --secret-rm web_tls_cert --secret-add source=web_tls_cert_2027,target=web_tls_cert,uid=101,gid=101,mode=0444 \
    --secret-rm web_tls_key --secret-add source=web_tls_key_2027,target=web_tls_key,uid=101,gid=101,mode=0400 \
    metro_web
  ```
  Then change the `source` names in `dev.yml`, or the next `docker stack deploy` mounts the old pair again.
- Pinning: the dev certificate is self-signed, so clients pin it. `curl --cacert cert.pem`, and
  `check-tls.sh --ca-file cert.pem`.

## Deployment checks

- [`scripts/deploy/check-tls.sh`](../../scripts/deploy/check-tls.sh) `HOST [--https-port] [--http-port] [--ca-file]
  [--min-days]` checks:
  - HTTPS 200 with HSTS;
  - TLS 1.2+ negotiated and TLS 1.1 refused;
  - the certificate valid for at least 14 more days;
  - plain HTTP answering 308 to `https://`;
  - `/health/live` 200 over HTTP.
- It runs in the `deploy-dev` job after the post-deploy check, as `check-tls.sh 127.0.0.1`. Without a CA file the
  chain is not verified, and it says so.
- `check-dev-environment.sh pre` already requires every external secret of the stack file, so a host without the TLS
  secrets fails before deploying.
- The NFR-073 smoke check (`smoke_check.py`, in `deploy-dev`, `deploy-prod` and `rollback.sh`) still starts at
  `http://HOST:8080`. Its web checks (SC-01 to SC-03) follow one 308 to `https://` on the same host and judge the HTTPS
  answer, so they pass on a TLS image and also after a rollback to an image without TLS. A redirect to plain HTTP or
  to another host fails the check. `SMOKE_CA_FILE` verifies the certificate; without it the detail says "TLS not
  verified". Added in the PR #148 review round: before it, the smoke check failed on the 308.

**Before the next deploy of this change,** run `setup-dev-host.sh` once on the dev VM, and on the prod VM, to create
the two secrets. CI does not run it.

## Tests

| Test | Result |
|---|---|
| `tests/deployment/test_nfr052_tls.py`, `@pytest.mark.req("NFR-052")` | **12 passed**. Covers: TLS listener, protocols, ciphers, secret paths; HSTS over HTTPS only; 308 map with the `/health/` exception, include order, single server; the validator route is proxied; entrypoint cases (both files, port 443, none, off, required-but-missing, half pair, bad port, directories); Dockerfile ships the switch and exposes 8443; dev mounts both secrets (key 0400, uid 101) and publishes 8443; published ports pinned and prod adds none; setup pair handling and SANs; the check runs after deploy-dev |
| `tests/deployment` (with NFR-096, NFR-099) | 75 passed |
| Live check, one throw-away container | [nfr-052-tls/live-check.txt](nfr-052-tls/live-check.txt): HTTPS 200 with HSTS, also with the certificate pinned; HTTP 308 to `https://` (POST to the validator route too); `/health/live` 200 on HTTP; TLS 1.2 and 1.3 negotiated; TLS 1.1 refused by the server (alert 70). `check-tls.sh` passed its HTTPS, TLS and expiry checks there; its two HTTP checks failed from a script defect, fixed afterwards but not re-run live (see the notes in the file) |
| `tests/pipeline/test_nfr073_smoke_rollback.py`, NFR-052 cases | 6 new, all 43 in the file passed: web 308 to a local TLS server passes (TLS not verified, then verified with `SMOKE_CA_FILE`); wrong CA, redirect to plain HTTP, to another host, and to a closed HTTPS port each fail SC-01 to SC-03 |
| Override evidence | [nfr-052-tls/stack-override-ports.txt](nfr-052-tls/stack-override-ports.txt) |

## Limitations

- **Self-signed in dev** unless an operator installs a real certificate. Browsers warn, and clients must pin it.
- **Direct API ports 8000–8003 stay published in dev and prod**, over plain HTTP:
  - dev needs them for system tests and validators;
  - `prod.override.yml` cannot remove them, because Docker merges port lists in an override (`!reset` and
    `ports: []` included; checked with Docker CLI 29.9.3);
  - removing them in prod would need them moved out of `dev.yml` into a dev-only file. Until then, block them at the
    host firewall (internal network only).
- **Internal traffic is plain:** service-to-service, RabbitMQ and PostgreSQL traffic on the overlay networks has no
  TLS. NFR-052 covers external traffic only.
- **`/metrics/nginx`** is redirected like everything else on HTTP; it is still limited to private networks.
- **No stack or browser run** (speed rules). The image itself was not built; the live check used the same base image
  with the working-tree files mounted. The Swarm secret mounts, ownership and the deploy-dev step were not exercised.
- **In-container `/version.json` probe:** `lib-runtime.sh` (`whats-running.sh`, `record-deployment.sh`) asks the web
  container for `http://127.0.0.1:8080/version.json`, which now answers 308. The revision still comes from the image
  label, so nothing fails, but the record may lose the web's reported version. Not changed here.
- **Certificate expiry:** only `check-tls.sh` warns, at deploy time. Nothing renews the certificate.
