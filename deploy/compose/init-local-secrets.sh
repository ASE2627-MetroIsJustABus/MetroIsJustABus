#!/usr/bin/env bash
# Writes throw-away credentials for the local container environment (deploy/compose/compose.yml, NFR-096).
# Values are random per machine, never committed (.gitignore, .dockerignore) and never printed (NFR-054).
#
#   bash deploy/compose/init-local-secrets.sh          # create the missing files, keep existing ones
#   bash deploy/compose/init-local-secrets.sh --force  # replace all of them (then: docker compose ... down -v)
#
# The output folder is METRO_LOCAL_SECRET_DIR, default deploy/compose/.generated. Changing database or broker
# passwords after the first start needs `down -v`: PostgreSQL and RabbitMQ keep the first value in their volume.
set -euo pipefail

dir="${METRO_LOCAL_SECRET_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.generated}"
force=0
[ "${1:-}" = "--force" ] && force=1

command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }
umask 077
mkdir -p "$dir"

# Containers run as different users (postgres, rabbitmq, uid 1000), so the files are world-readable inside a
# private (0700) folder. Local, throw-away values only: dev and prod use Swarm secrets (deploy/stack/dev.yml).
write() { # name, generator command...
  local name="$1"; shift
  if [ "$force" -eq 0 ] && [ -s "$dir/$name" ]; then return; fi
  "$@" > "$dir/$name.tmp"
  chmod 0644 "$dir/$name.tmp"
  mv "$dir/$name.tmp" "$dir/$name"
  echo "wrote $name"
}
random() { openssl rand -hex 32 | tr -d '\n'; }

for name in core_secret_key ticketing_secret_key notification_secret_key occupancy_secret_key \
  payment_sim_secret_key core_db_password ticketing_db_password notification_db_password occupancy_db_password \
  payment_sim_service_token validator_device_token disruption_sim_staff_password rabbitmq_password; do
  write "$name" random
done

# RabbitMQ reads its default user from a config file (the image has no *_FILE variables).
# Always derived from rabbitmq_password, so the two never disagree.
printf 'default_user = metro\ndefault_pass = %s\n' "$(cat "$dir/rabbitmq_password")" > "$dir/rabbitmq_conf.tmp"
chmod 0644 "$dir/rabbitmq_conf.tmp"
mv "$dir/rabbitmq_conf.tmp" "$dir/rabbitmq_conf"

# RS256 key pair for core-backend's JWTs; the other services verify with the public key.
if [ "$force" -eq 1 ] || [ ! -s "$dir/core_jwt_private_key" ] || [ ! -s "$dir/core_jwt_public_key" ]; then
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$dir/core_jwt_private_key.tmp" 2>/dev/null
  openssl pkey -in "$dir/core_jwt_private_key.tmp" -pubout -out "$dir/core_jwt_public_key.tmp"
  chmod 0644 "$dir/core_jwt_private_key.tmp" "$dir/core_jwt_public_key.tmp"
  mv "$dir/core_jwt_private_key.tmp" "$dir/core_jwt_private_key"
  mv "$dir/core_jwt_public_key.tmp" "$dir/core_jwt_public_key"
  echo "wrote core_jwt_private_key, core_jwt_public_key"
fi

echo "Local credentials are in $dir"
