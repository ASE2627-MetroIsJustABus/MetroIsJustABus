"""NFR-052: all external traffic uses TLS. TLS terminates at the web nginx, the single external entry point (MET-115).

Fast guards on the files that define it: the nginx TLS listener and redirect, the entrypoint switch that enables it
only when the certificate secrets are mounted, the Swarm stack (published ports, secrets) and the dev host setup that
creates the certificate. The live proof is docs/testing/nfr-052-tls/live-check.txt.

    uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q
"""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any  # Any: parsed YAML documents

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "apps/web"
NGINX = (WEB / "nginx.conf").read_text(encoding="utf-8")
NGINX_TLS = (WEB / "nginx-tls.conf").read_text(encoding="utf-8")
ENTRYPOINT = WEB / "docker-entrypoint.d/40-web-tls.sh"
DOCKERFILE = (WEB / "Dockerfile").read_text(encoding="utf-8")
DEV = yaml.safe_load((ROOT / "deploy/stack/dev.yml").read_text(encoding="utf-8"))
PROD = yaml.safe_load((ROOT / "deploy/stack/prod.override.yml").read_text(encoding="utf-8")) or {}
SETUP = (ROOT / "scripts/infra/setup-dev-host.sh").read_text(encoding="utf-8")
CHECK_TLS = ROOT / "scripts/deploy/check-tls.sh"
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

# Published host ports of the Swarm stack. 8080/8443 are the web entry point; 8000-8003 are the direct API ports dev
# keeps for system tests and validators. prod.override.yml cannot remove them (an override merges port lists:
# docs/testing/nfr-052-tls/stack-override-ports.txt), so prod publishes the same set. A new port fails this guard.
EXPECTED_PUBLISHED = {
    "core-backend": {"8001:8000"},
    "ticketing-service": {"8000:8000"},
    "notification-service": {"8002:8000"},
    "occupancy-service": {"8003:8000"},
    "web": {"8080:8080", "8443:8443"},
}

pytestmark = pytest.mark.req("NFR-052")


def _directives(text: str, name: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(rf"^\s*{name}\s+([^;]+);", text, re.M)]


def test_the_tls_listener_allows_only_tls_1_2_and_1_3_with_modern_ciphers() -> None:
    assert _directives(NGINX_TLS, "listen") == ["8443 ssl"]
    assert _directives(NGINX_TLS, "ssl_protocols") == ["TLSv1.2 TLSv1.3"]
    assert _directives(NGINX_TLS, "ssl_certificate") == ["/run/secrets/web_tls_cert"]
    assert _directives(NGINX_TLS, "ssl_certificate_key") == ["/run/secrets/web_tls_key"]
    (ciphers,) = _directives(NGINX_TLS, "ssl_ciphers")
    for cipher in ciphers.split(":"):
        assert cipher.startswith("ECDHE-"), f"{cipher}: no forward secrecy"
        assert cipher.endswith(("GCM-SHA256", "GCM-SHA384", "CHACHA20-POLY1305")), f"{cipher}: not an AEAD cipher"
    assert _directives(NGINX_TLS, "ssl_session_tickets") == ["off"]
    assert _directives(NGINX, "listen") == ["8080"], "the TLS listener comes only from the snippet"


def test_hsts_is_sent_over_https_only() -> None:
    assert re.search(r"add_header\s+Strict-Transport-Security\s+\$web_hsts\s+always;", NGINX)
    hsts = re.search(r"map \$scheme \$web_hsts \{(.*?)\}", NGINX, re.S)
    assert hsts, "no HSTS map"
    max_age = re.search(r'https\s+"max-age=(\d+)', hsts.group(1))
    assert max_age and int(max_age.group(1)) >= 15552000, "HSTS max-age below 180 days"
    assert re.search(r'default\s+""', hsts.group(1)), "plain HTTP must not carry HSTS"


def test_plain_http_redirects_with_308_except_health_when_tls_is_on() -> None:
    redirect = re.search(r'map "\$web_tls:\$scheme:\$uri" \$web_redirect_https \{(.*?)\}', NGINX, re.S)
    assert redirect, "no redirect map"
    rules = [line.split("#")[0].strip() for line in redirect.group(1).splitlines() if line.split("#")[0].strip()]
    assert rules == ['"~^1:http:/health/" 0;', '"~^1:http:" 1;', "default 0;"]
    server = NGINX[NGINX.index("server {") :]
    set_default = server.index("set $web_tls 0;")
    include = server.index("include /etc/nginx/conf.d/web-tls/*.conf;")
    redirect_if = server.index("if ($web_redirect_https)")
    assert set_default < include < redirect_if, "the TLS snippet must be included before the redirect decision"
    assert re.search(r"if \(\$web_redirect_https\) \{\s*return 308 https://\$web_https_authority\$request_uri;", server)
    assert not re.search(r"return 30[127]\s+https", NGINX), "only 308 keeps the method and body"
    assert "set $web_tls 1;" in NGINX_TLS and "set $web_https_authority" in NGINX_TLS
    assert NGINX.count("server {") == 1, "one server: HTTPS serves exactly the HTTP locations"


def test_validators_reach_ticketing_through_the_tls_entry_point() -> None:
    prefixes = re.findall(r"^\s*location (/api/[a-z]+/) \{", NGINX, re.M)
    assert any("/api/ticketing/v1/validations".startswith(p) for p in prefixes)
    assert "/api/core/" in prefixes and "/api/notifications/" in prefixes


@pytest.fixture
def run_entrypoint(tmp_path: Path) -> Any:
    sh = shutil.which("sh")
    assert sh, "sh is needed to run the entrypoint script"
    out = tmp_path / "conf"

    def run(*, cert: bool, key: bool, mode: str | None = None, port: str | None = None) -> tuple[int, str]:
        env = {
            "PATH": "/usr/bin:/bin:" + str(Path(sh).parent),
            "WEB_TLS_SECRETS_DIR": str(tmp_path),
            "WEB_TLS_CONF_DIR": str(out),
            "WEB_TLS_TEMPLATE": str(WEB / "nginx-tls.conf"),
        }
        if mode:
            env["WEB_TLS"] = mode
        if port:
            env["WEB_HTTPS_PUBLIC_PORT"] = port
        for name, present in (("web_tls_cert", cert), ("web_tls_key", key)):
            (tmp_path / name).unlink(missing_ok=True)
            if present:
                (tmp_path / name).write_text("synthetic", encoding="utf-8")
        done = subprocess.run([sh, str(ENTRYPOINT)], env=env, capture_output=True, text=True, check=False)  # noqa: S603
        conf = out / "https.conf"
        return done.returncode, conf.read_text(encoding="utf-8") if conf.exists() else ""

    return run


def test_the_entrypoint_enables_tls_only_with_both_secrets(run_entrypoint: Any) -> None:
    code, conf = run_entrypoint(cert=True, key=True)
    assert code == 0 and "listen 8443 ssl;" in conf
    assert "set $web_https_authority $host:8443;" in conf  # default public port, as published by dev.yml
    code, conf = run_entrypoint(cert=True, key=True, port="443")
    assert code == 0 and "set $web_https_authority $host;" in conf
    assert run_entrypoint(cert=False, key=False) == (0, "")  # system tests and local compose: plain HTTP
    assert run_entrypoint(cert=False, key=False, mode="off") == (0, "")


def test_the_entrypoint_refuses_a_missing_or_half_certificate(run_entrypoint: Any) -> None:
    assert run_entrypoint(cert=False, key=False, mode="required")[0] != 0
    assert run_entrypoint(cert=True, key=False)[0] != 0
    assert run_entrypoint(cert=False, key=True)[0] != 0
    assert run_entrypoint(cert=True, key=True, port="84a3")[0] != 0


def test_the_entrypoint_refuses_directories_in_place_of_the_secret_files(run_entrypoint: Any, tmp_path: Path) -> None:
    """A bind mount of a missing file appears as an empty directory; it must not count as a certificate."""
    (tmp_path / "web_tls_cert").mkdir()
    (tmp_path / "web_tls_key").mkdir()
    sh = shutil.which("sh")
    assert sh
    env = {"PATH": "/usr/bin:/bin:" + str(Path(sh).parent), "WEB_TLS_SECRETS_DIR": str(tmp_path),
           "WEB_TLS_CONF_DIR": str(tmp_path / "conf"), "WEB_TLS_TEMPLATE": str(WEB / "nginx-tls.conf")}  # fmt: skip
    done = subprocess.run([sh, str(ENTRYPOINT)], env=env, capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode != 0 and not (tmp_path / "conf/https.conf").exists()


def test_the_image_ships_the_switch_and_exposes_the_https_port() -> None:
    runner = DOCKERFILE[DOCKERFILE.index("AS runner") :]
    assert "COPY --chmod=0755 apps/web/docker-entrypoint.d/40-web-tls.sh /docker-entrypoint.d/40-web-tls.sh" in runner
    assert "COPY apps/web/nginx-tls.conf /etc/nginx/web-tls.conf.template" in runner
    assert re.search(r"^EXPOSE 8080 8443$", runner, re.M)


def test_dev_stack_mounts_both_tls_secrets_and_publishes_https() -> None:
    web = DEV["services"]["web"]
    assert set(web["ports"]) == EXPECTED_PUBLISHED["web"]
    assert web["environment"]["WEB_TLS"] == "required"
    assert str(web["environment"]["WEB_HTTPS_PUBLIC_PORT"]) == "8443"
    mounts = {s["source"]: s for s in web["secrets"]}
    for name in ("web_tls_cert", "web_tls_key"):
        assert mounts[name]["target"] == name and str(mounts[name]["uid"]) == "101"
        assert DEV["secrets"][name] == {"external": True}
    assert mounts["web_tls_key"]["mode"] == 0o400


def test_published_ports_are_pinned_and_prod_adds_none() -> None:
    published = {name: set(spec["ports"]) for name, spec in DEV["services"].items() if spec.get("ports")}
    assert published == EXPECTED_PUBLISHED
    for name, spec in (PROD.get("services") or {}).items():
        assert "ports" not in (spec or {}), f"prod.override.yml publishes ports on {name}"


def test_setup_creates_one_self_signed_pair_for_the_host_only_when_missing() -> None:
    assert '"$name" == *tls_cert || "$name" == *tls_key' in SETUP
    assert "create_tls_pair" in SETUP and "openssl req -x509" in SETUP
    assert 'TLS_SANS="${TLS_SANS:-DNS:metro.dei.uc.pt,IP:10.17.0.81}"' in SETUP
    assert "subjectAltName=$TLS_SANS" in SETUP


def test_the_post_deploy_tls_check_exists_and_runs_after_deploy_dev() -> None:
    script = CHECK_TLS.read_text(encoding="utf-8")
    for probe in ("--cacert", "-tls1_1", "-checkend", "308", "Strict-Transport-Security", "/health/live"):
        assert probe in script, f"check-tls.sh does not check {probe}"
    # NFR-100 (MET-148): the post-deploy check now runs inside the release coordinator step.
    deploy = CI[CI.index("Deploy stack with acceptance and recovery (NFR-100)") :]
    assert "bash scripts/deploy/check-tls.sh" in deploy.split("Download artefact manifest")[0]


FAKE_CURL = """#!/usr/bin/env bash
headers=""; write=""
while (($#)); do
  case "$1" in -D) headers="$2"; shift 2 ;; -w) write="$2"; shift 2 ;; *) url="$1"; shift ;; esac
done
[[ -n "$headers" ]] && printf 'HTTP/1.1 200 OK\\r\\nStrict-Transport-Security: max-age=31536000\\r\\n\\r\\n' >"$headers"
case "$write" in *redirect_url*) printf '308 https://h:8443/' ;; ?*) printf '200' ;; esac
"""

FAKE_OPENSSL = """#!/usr/bin/env bash
if [[ "$1" != s_client ]]; then exec "$REAL_OPENSSL" "$@"; fi
[[ " $* " == *" -tls1_1 "* ]] && exit 1
printf 'CONNECTED(00000003)\\n'
cat "$FAKE_CERT"
printf '%s\\n' "$FAKE_SESSION"
"""


@pytest.mark.parametrize(
    ("session", "verdict"),
    [
        # OpenSSL 3.0 (Ubuntu 24.04, the dev VM) prints no "Protocol :" line for TLS 1.3 when stdin closes at once.
        ("---\nNew, TLSv1.3, Cipher is TLS_AES_256_GCM_SHA384", "PASS negotiated TLSv1.3"),
        (
            "New, TLSv1.2, Cipher is ECDHE-RSA-AES256-GCM-SHA384\nSSL-Session:\n    Protocol  : TLSv1.2",
            "PASS negotiated TLSv1.2",
        ),
        ("New, TLSv1.3, Cipher is TLS_AES_256_GCM_SHA384\nProtocol: TLSv1.3", "PASS negotiated TLSv1.3"),
        ("New, (NONE), Cipher is (NONE)", "FAIL negotiated 'nothing'"),
        ("New, TLSv1, Cipher is AES256-SHA\nSSL-Session:\n    Protocol  : TLSv1", "FAIL negotiated 'TLSv1'"),
    ],
)
def test_the_tls_check_reads_the_negotiated_protocol_from_every_openssl_output(
    tmp_path: Path, session: str, verdict: str
) -> None:
    real_openssl = shutil.which("openssl")
    if real_openssl is None:
        pytest.fail("openssl is required for the NFR-052 check-tls.sh test")
    cert = tmp_path / "cert.pem"
    subprocess.run(
        [real_openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(tmp_path / "key.pem")]
        + ["-out", str(cert), "-subj", "/CN=h", "-days", "30"],
        check=True,
        capture_output=True,
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("curl", FAKE_CURL), ("openssl", FAKE_OPENSSL)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "REAL_OPENSSL": real_openssl, "FAKE_CERT": str(cert)}
    result = subprocess.run(
        ["bash", str(CHECK_TLS), "h"], env={**env, "FAKE_SESSION": session}, capture_output=True, text=True
    )
    assert verdict in result.stdout, result.stdout
    assert result.returncode == (0 if verdict.startswith("PASS") else 1), result.stdout
