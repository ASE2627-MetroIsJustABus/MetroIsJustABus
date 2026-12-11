#!/usr/bin/env bash
# NFR-052 (MET-115): post-deploy check of the external TLS entry point (the web nginx). Prints no secret.
#
#   bash scripts/deploy/check-tls.sh HOST [--https-port 8443] [--http-port 8080] [--ca-file PATH] [--min-days 14]
#
# Checks, each printed as PASS/FAIL:
#   1. https://HOST:PORT/ answers 200 with a Strict-Transport-Security header. With --ca-file the certificate is
#      verified against that CA (pinned; the dev certificate is self-signed, so pass the certificate itself).
#      Without it the chain is not verified and the output says so.
#   2. TLS 1.2 or 1.3 is negotiated, and a TLS 1.1 handshake is refused.
#   3. The certificate is valid for at least --min-days more days.
#   4. http://HOST:HTTP_PORT/ answers 308 with a Location starting with https://, and /health/live stays 200 over
#      plain HTTP (kept for probes).
# Exit 1 when a check fails. Needs curl and openssl.
set -euo pipefail

HOST="${1:-}"
[[ -n "$HOST" && "$HOST" != -* ]] || {
  sed -n '4,5p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 2
}
shift
HTTPS_PORT=8443
HTTP_PORT=8080
CA_FILE=""
MIN_DAYS=14
while (($#)); do
  case "$1" in
    --https-port) HTTPS_PORT="$2"; shift 2 ;;
    --http-port) HTTP_PORT="$2"; shift 2 ;;
    --ca-file) CA_FILE="$2"; shift 2 ;;
    --min-days) MIN_DAYS="$2"; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
command -v curl >/dev/null || { echo "curl not found" >&2; exit 2; }
command -v openssl >/dev/null || { echo "openssl not found" >&2; exit 2; }

FAILED=0
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; FAILED=1; }

if [[ -n "$CA_FILE" ]]; then
  TRUST=(--cacert "$CA_FILE")
  echo "certificate verified against $CA_FILE"
else
  TRUST=(-k)
  echo "certificate chain NOT verified (no --ca-file); protocol, expiry and redirect are still checked"
fi
BASE="https://$HOST:$HTTPS_PORT"

# 1. HTTPS answers, with HSTS.
curl -sS --max-time 10 --tlsv1.2 "${TRUST[@]}" -D "$TMP/headers" -o "$TMP/body" "$BASE/" || true
headers="$(cat "$TMP/headers" 2>/dev/null || true)"
status="$(printf '%s\n' "$headers" | awk 'NR==1 {print $2}')"
[[ "$status" == 200 ]] && pass "$BASE/ answers 200" || fail "$BASE/ answered '${status:-no response}'"
printf '%s\n' "$headers" | grep -qi '^Strict-Transport-Security: max-age=' &&
  pass "Strict-Transport-Security header present" || fail "no Strict-Transport-Security header over HTTPS"

# 2. Protocol: TLS 1.2+ negotiated, TLS 1.1 refused (SECLEVEL=0 so the client itself would still offer TLS 1.1).
# OpenSSL 3.0 prints no "Protocol :" line for TLS 1.3 when stdin closes at once, only "New, TLSv1.3, Cipher is ...".
protocol="$(openssl s_client -connect "$HOST:$HTTPS_PORT" -servername "$HOST" </dev/null 2>/dev/null |
  awk -F': *' '/^ *Protocol *:/ {print $2; exit} /^New, TLSv/ {split($0, part, ", "); print part[2]; exit}')"
[[ "$protocol" == TLSv1.2 || "$protocol" == TLSv1.3 ]] && pass "negotiated $protocol" ||
  fail "negotiated '${protocol:-nothing}'"
if openssl s_client -connect "$HOST:$HTTPS_PORT" -servername "$HOST" -tls1_1 -cipher 'DEFAULT:@SECLEVEL=0' \
  </dev/null >/dev/null 2>&1; then
  fail "a TLS 1.1 handshake was accepted"
else
  pass "TLS 1.1 handshake refused"
fi

# 3. Certificate expiry.
cert="$(openssl s_client -connect "$HOST:$HTTPS_PORT" -servername "$HOST" </dev/null 2>/dev/null |
  openssl x509 2>/dev/null || true)"
if [[ -z "$cert" ]]; then
  fail "no certificate received"
else
  end="$(printf '%s\n' "$cert" | openssl x509 -noout -enddate | cut -d= -f2)"
  if printf '%s\n' "$cert" | openssl x509 -noout -checkend $((MIN_DAYS * 86400)) >/dev/null; then
    pass "certificate valid until $end (more than $MIN_DAYS days)"
  else
    fail "certificate expires $end (within $MIN_DAYS days)"
  fi
fi

# 4. Plain HTTP: 308 to https://, probes stay on HTTP.
answer="$(curl -sS --max-time 10 -o "$TMP/body" -w '%{http_code} %{redirect_url}' \
  "http://$HOST:$HTTP_PORT/api/ticketing/v1/ticket-types" || true)"
read -r code location <<<"${answer:-000}"
[[ "$code" == 308 && "$location" == https://* ]] && pass "plain HTTP answers 308 to $location" ||
  fail "plain HTTP answered $code (Location: ${location:--})"
health="$(curl -sS --max-time 10 -o "$TMP/body" -w '%{http_code}' "http://$HOST:$HTTP_PORT/health/live" || true)"
[[ "$health" == 200 ]] && pass "http /health/live answers 200 (probes)" || fail "http /health/live answered ${health:-nothing}"

exit "$FAILED"
