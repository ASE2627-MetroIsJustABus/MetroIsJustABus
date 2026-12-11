# Dev host setup: from a blank VM to a deployed stack (NFR-097)

NFR-097 says: "Infrastructure, deployment configuration and environment setup shall be version-controlled and
reproducible."

This page describes how the dev environment is rebuilt from this repository: what is in git, the setup script, the
first deploy, and the manual prerequisites that cannot be in git.

The dev environment itself is defined in [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml) and the `deploy-dev`
job of [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), and documented in
[`docs/deploy/dev-environment.md`](dev-environment.md). Together they define the 16-service / 16-secret stack
(databases, RabbitMQ, APIs, workers, `occupancy-service`, `web`, migrations, per-database internal networks, and the
pre/post checks in [`scripts/deploy/check-dev-environment.sh`](../../scripts/deploy/check-dev-environment.sh)). The setup
script below reads secret and network names directly from `dev.yml`.

## What is in git

| Item | Where |
|---|---|
| Swarm stack: services, images, environment, secret names, volumes, healthchecks, restart and update policies | [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml) |
| Image builds (one Dockerfile per component) and pushes to ghcr.io | `build-images` job in [`ci.yml`](../../.github/workflows/ci.yml); `apps/*/Dockerfile` (`web` target `runner`), `simulators/payment-sim/Dockerfile` |
| Deployment: pull images, pre-deploy check, ticketing migrations as a Swarm job, `docker stack deploy`, post-deploy check, prune | `deploy-dev` job in `ci.yml` |
| Host setup (Swarm, external networks, secrets, registry login) | [`scripts/infra/setup-dev-host.sh`](../../scripts/infra/setup-dev-host.sh) |
| Clean-environment exercise | [`scripts/infra/dind_exercise.py`](../../scripts/infra/dind_exercise.py), evidence in [`dev-host-setup/`](dev-host-setup/) |
| Local CI gates | [`scripts/ci-check.sh`](../../scripts/ci-check.sh) |

Planned but not in the repository: `.ai/steering/tech-stack.md` plans Ansible playbooks under `infra/ansible/` for
Docker, Swarm, firewall and the runner. `infra/` does not exist yet. Until it does, `setup-dev-host.sh` is the
version-controlled host setup.

## 1. Blank VM: OS and packages

The repository does not record the dev VM's operating system. Any Linux host that runs Docker Engine works. The
script and the deploy job need:
- **Docker Engine ≥ 20.10** with the Compose plugin. Install it from the official repository for the distribution
  (<https://docs.docker.com/engine/install/>). The deploy job runs a Swarm `replicated-job`, which needs 20.10.
- **bash ≥ 4, openssl, git and coreutils** (`head`, `base64`). openssl is needed only if the script generates the
  JWT key pair.
- A user in the `docker` group. That user also runs the GitHub Actions runner.

## 2. Host setup script

```bash
git clone https://github.com/ASE2627-MetroIsJustABus/MetroIsJustABus.git && cd MetroIsJustABus
bash scripts/infra/setup-dev-host.sh --dry-run          # shows what would change; changes nothing
bash scripts/infra/setup-dev-host.sh                    # applies it
```

What it does, in order. A re-run changes nothing that exists and prints `Done: 0 change(s) made.`
1. **Checks prerequisites:** the docker CLI and daemon, Docker server ≥ 20.10, and the stack file.
2. **Swarm:** runs `docker swarm init` (or `--advertise-addr ADDR`) only when the node is in no Swarm. It stops with
   an error on a worker node.
3. **Networks:** creates every top-level network marked `external: true` in the stack file (overlay, attachable).
   `dev.yml` has none; the stack creates `metro_default` and its four internal `*-data` networks itself.
4. **Secrets:** creates every top-level external secret of the stack file that does not exist yet.
   - With `--secret-file NAME=PATH`, the value comes from that file: for example the JWT keys, or a value another
     system also needs.
   - `*jwt_private_key` / `*jwt_public_key` with no file: a new RSA 2048 key pair, created only when both halves are
     missing.
   - `*tls_cert` / `*tls_key` with no file (NFR-052, `web_tls_cert` / `web_tls_key`): one self-signed certificate and
     key, SANs `TLS_SANS` (default `DNS:metro.dei.uc.pt,IP:10.17.0.81`), valid `TLS_DAYS` (default 365) days,
     created only when both are missing. For a real certificate pass both with `--secret-file` instead. Rotation:
     [nfr-052-tls.md](../testing/nfr-052-tls.md).
   - Every other name: 32 random bytes, base64.

   Values go straight from the generator or file into `docker secret create` and are never printed.
5. **Registry:** runs `docker login ghcr.io` only when `GHCR_USER` and `GHCR_TOKEN` are set; the token goes on stdin.
   `deploy-dev` logs in by itself with `GITHUB_TOKEN`, so this is only for pulling images by hand.
6. **Prints the remaining manual steps.**

Example with existing keys:

```bash
bash scripts/infra/setup-dev-host.sh \
  --secret-file core_jwt_private_key=/path/to/private.pem \
  --secret-file core_jwt_public_key=/path/to/public.pem
```

## 3. Self-hosted runner (MET-143, described, not changed here)

`deploy-dev` runs on `runs-on: [self-hosted, dev]` in the GitHub environment `dev`, on pushes to `main`. A runner
with the labels `self-hosted` and `dev` must therefore be registered on the dev VM for the repository. Registration
is done in GitHub (Settings → Actions → Runners → New self-hosted runner), and the token there is short-lived. It is
not in git, and its procedure belongs to MET-143 (deploy automation, environments and runner).

## 4. First deploy

`deploy-dev` refuses to run on a host with no stack. Its migration step stops with "Stack not deployed yet (network
metro_default or service metro_ticketing-db is missing); deploy once manually". So the first deploy is done once by
hand, as the user that runs Docker:

```bash
export REPO=<owner/repo, lowercase>   # e.g. ase2627-metroisjustabus/metroisjustabus
export TAG=<commit sha on main whose images are in ghcr.io>
for svc in core-backend notification-service ticketing-service payment-sim occupancy-service web; do docker pull "ghcr.io/$REPO/$svc:$TAG"; done
bash scripts/deploy/check-dev-environment.sh pre
docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro
# wait until ticketing-db accepts connections, then run the "Run ticketing-service migrations" step of deploy-dev
# (the same script; set TAG, GITHUB_REPOSITORY, GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT)
bash scripts/deploy/check-dev-environment.sh post
docker service ls --filter label=com.docker.stack.namespace=metro
```

After that, every push to `main` deploys through `deploy-dev`.

**Migrations across the stack:** `core-backend`, `notification-service`, `occupancy-service` and `payment-sim` run
`python manage.py migrate --noinput` at container start in `deploy/stack/dev.yml`, and `ticketing-service` runs
migrations as a Swarm `replicated-job` in `deploy-dev` (before `docker stack deploy`). Workers never migrate.

## 5. Clean-environment exercise (criterion 2)

[`scripts/infra/dind_exercise.py`](../../scripts/infra/dind_exercise.py) runs the documented setup in a throw-away
privileged `docker:dind` container, with no VM and no Swarm on the machine that runs it:
1. it mounts this checkout read-only;
2. it installs bash and openssl;
3. it builds the six images from the checkout (including `occupancy-service` and `web` with `--target runner`), tagged
   as `dev.yml` expects;
4. it runs `setup-dev-host.sh` (generated dummy secrets: 14 secrets total);
5. it runs the `deploy-dev` steps "Check dev environment before deploy", "Deploy stack", "Run ticketing-service
   migrations" (after `ticketing-db` accepts connections), and "Check dev environment after deploy", taken from
   `ci.yml` unchanged;
6. it records replicas (16 services), `/health/ready` (`core-backend`, `ticketing-service`, `notification-service`,
   `occupancy-service`, `payment-sim`, and `web`), and unapplied migrations for all five Django DB services;
7. it runs the setup script a second time and compares the Swarm node and every secret by id and creation time.

```bash
uv run scripts/infra/dind_exercise.py --out docs/deploy/dev-host-setup/exercise-head.json
```

Observed results ([`exercise-head.json`](dev-host-setup/exercise-head.json), revision `d14ed9f0816e`, clean working tree,
dind Docker 29.10.1, 2026-12-09):

| Check | Result |
|---|---|
| Swarm before | `inactive` |
| Image builds (6, including `web --target runner`) | 6.5 – 15.9 s each |
| `setup-dev-host.sh`, first run | Swarm initialised; 14 secrets created (12 random, 1 generated JWT pair); 1.2 s |
| Pre-deploy check (`check-dev-environment.sh pre`) | Passed (all 14 secrets and 6 tagged images present); 0.3 s |
| Deploy stack (`deploy-dev` step) | 5 networks and 16 services created; 0.2 s |
| Ticketing migration job (`deploy-dev` step), after `ticketing-db` accepted connections (10.3 s) | Complete; 0 ticketing migrations left; 6.3 s |
| Post-deploy check (`check-dev-environment.sh post`) | Passed (`Every service of metro is running, healthy and ready.`); 11.5 s |
| Replicas | 16 of 16 services at `1/1` |
| `/health/ready` | `core-backend`, `ticketing-service`, `notification-service`, `occupancy-service`, `payment-sim`, `web`: 200 |
| Unapplied migrations | `core-backend` 0, `ticketing-service` 0, `notification-service` 0, `occupancy-service` 0, `payment-sim` 0 |
| `setup-dev-host.sh`, second run | `Done: 0 change(s) made.` (0.3 s); same Swarm node; all 14 secrets unchanged (id and creation time) |

Earlier baseline and attempts, kept as evidence:
- [`exercise.json`](dev-host-setup/exercise.json): pre-MET-147 baseline (`b958ae14c712`, 7 services / 10 secrets / 4 images,
  before `occupancy-service`, `web`, `check-dev-environment.sh`, and startup migrations for `notification-service` and
  `payment-sim`, which showed 20 and 15 unapplied migrations before MET-147 fixed them). Superseded by
  [`exercise-head.json`](dev-host-setup/exercise-head.json) above.
- [`exercise-attempt-1.json`](dev-host-setup/exercise-attempt-1.json): the script failed on its first run. Secret
  names parsed from a checkout with CRLF line endings ended in `\r`, and Swarm rejected them as names. Fixed in the
  parser (`sub(/\r$/, "")`).
- [`exercise-attempt-2.json`](dev-host-setup/exercise-attempt-2.json): the stack converged and the second setup run
  reported no change, but the exercise had two faults of its own:
  - It ran the ticketing migration job 0.4 s after `stack deploy`, before `ticketing-db` existed ("failed to resolve
    host 'ticketing-db'"). It now waits for the database, as a human doing the first deploy does.
  - It compared secrets by `docker secret ls` `CreatedAt`, which is relative time ("About a minute ago"), so all
    secrets falsely looked changed. It now compares the id and the absolute time from `docker secret inspect`.

Limits of the exercise:
- It builds the images locally instead of pulling them from ghcr.io (no registry token).
- It runs a single dind node rather than the VM, and has no runner, no published-port, DNS or TLS check.
- `deploy-dev`'s "Pull images" and "Prune" steps are not exercised.

## Manual prerequisites (cannot be in git)

| Prerequisite | Why it is not in git | Who |
|---|---|---|
| The dev VM itself, SSH access, firewall | Infrastructure outside the repository (university VM) | VM owner / MET-143 |
| Docker Engine installation on the VM | OS-level package install; reference above | Person with VM access |
| Self-hosted runner registration (labels `self-hosted, dev`) | Uses a short-lived GitHub registration token | MET-143 owner |
| GitHub environment `dev`, its required reviewers, branch protection | Repository settings in GitHub, not files | Repository admins |
| Real secret values | Secrets are never committed (NFR-054). The script generates them on the host, or a human passes files | Person with VM access |
| Values shared with other systems (for example JWT keys reused elsewhere or `validator_token`) | Must also be stored in the team's password manager; Swarm secrets cannot be read back | Person with VM access |
| ghcr.io token for pulling by hand (`GHCR_USER`, `GHCR_TOKEN`) | Personal access token | Whoever pulls by hand |
| The first `docker stack deploy` and migration job | `deploy-dev` requires an existing stack (section 4) | Person with VM access, once |
| DNS for the public host name and TLS | Outside the repository; `ALLOWED_HOSTS` in `dev.yml` already lists `10.17.0.81` and `metro.dei.uc.pt` | VM / DNS owner |
