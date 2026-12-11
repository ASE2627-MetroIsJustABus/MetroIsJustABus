#!/bin/sh
# NFR-052 (MET-115): enable the HTTPS listener of the web nginx when its certificate is mounted.
# Runs from the nginx image's /docker-entrypoint.sh, after 20-envsubst-on-templates.sh, as the unprivileged user.
#
#   WEB_TLS=auto (default)  both secret files present: HTTPS on 8443, plain HTTP answers 308 (except /health/*);
#                           neither present: plain HTTP only (system tests, local compose).
#   WEB_TLS=required        the Swarm stack: stop the container when the certificate is missing.
#   WEB_TLS=off             never enable TLS.
#   WEB_HTTPS_PUBLIC_PORT   published HTTPS port used in the redirect (default 8443; 443 gives https://host/).
# One secret file without the other always stops the container. The paths can be moved for tests only
# (WEB_TLS_SECRETS_DIR, WEB_TLS_CONF_DIR, WEB_TLS_TEMPLATE); nginx reads /run/secrets/web_tls_* itself.
set -eu

secrets="${WEB_TLS_SECRETS_DIR:-/run/secrets}"
conf_dir="${WEB_TLS_CONF_DIR:-/etc/nginx/conf.d/web-tls}"
template="${WEB_TLS_TEMPLATE:-/etc/nginx/web-tls.conf.template}"
mode="${WEB_TLS:-auto}"
port="${WEB_HTTPS_PUBLIC_PORT:-8443}"
cert="$secrets/web_tls_cert"
key="$secrets/web_tls_key"

fail() {
  echo "40-web-tls.sh: ERROR: $*" >&2
  exit 1
}

mkdir -p "$conf_dir"
rm -f "$conf_dir/https.conf"

case "$mode" in
  auto | required | off) ;;
  *) fail "WEB_TLS must be auto, required or off" ;;
esac
if [ "$mode" = off ]; then
  echo "40-web-tls.sh: WEB_TLS=off, plain HTTP only"
  exit 0
fi

if [ -f "$cert" ] && [ -r "$cert" ] && [ -f "$key" ] && [ -r "$key" ]; then  # regular files, not directories
  case "$port" in
    443) authority='$host' ;;
    '' | *[!0-9]*) fail "WEB_HTTPS_PUBLIC_PORT must be a port number" ;;
    *) authority="\$host:$port" ;;
  esac
  sed "s/@WEB_HTTPS_AUTHORITY@/$authority/" "$template" >"$conf_dir/https.conf"
  echo "40-web-tls.sh: HTTPS on 8443; plain HTTP answers 308 to https://$authority except /health/"
elif [ -e "$cert" ] || [ -e "$key" ]; then
  fail "web_tls_cert and web_tls_key must both be readable files (one is missing, unreadable or a directory)"
elif [ "$mode" = required ]; then
  fail "WEB_TLS=required but $cert and $key are not mounted"
else
  echo "40-web-tls.sh: no certificate mounted, plain HTTP only"
fi
