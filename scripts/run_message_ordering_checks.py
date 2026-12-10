"""Task-owned PostgreSQL/RabbitMQ checks for MET-93; never load local dotenv files."""

import argparse
import json
import os
import shlex
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = r"""
import os, sys
from pydantic_settings import BaseSettings
original = BaseSettings.__init__
def isolated_settings(self, *args, **kwargs):
    kwargs["_env_file"] = None
    original(self, *args, **kwargs)
BaseSettings.__init__ = isolated_settings
import django
django.setup()
if os.environ.get("MET93_MUTATION") == "notification-inbox":
    from notifications.events import handler
    original_record = handler.record_inbox_event
    def broken_inbox(*args, **kwargs):
        row, _ = original_record(*args, **kwargs)
        return row, True
    handler.record_inbox_event = broken_inbox
if sys.argv[1] == "migrate":
    from django.core.management import call_command
    call_command("migrate", interactive=False, verbosity=0)
elif sys.argv[1] == "migration-check":
    from django.core.management import call_command
    call_command("makemigrations", check=True, dry_run=True, verbosity=1)
else:
    import pytest
    raise SystemExit(pytest.main(sys.argv[1:]))
"""


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], text=True, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"Docker {args[0]} failed: {result.stderr[:1000]}")
    return result.stdout.strip()


def wait_ready(name: str, args: list[str]) -> None:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        user = ["--user", "rabbitmq"] if args[0].startswith("rabbitmq-") else []
        result = subprocess.run(["docker", "exec", *user, name, *args], capture_output=True, timeout=15)
        if result.returncode == 0:
            return
        state = json.loads(docker("inspect", name))[0]["State"]
        if state["Status"] == "exited":
            logs = docker("logs", "--tail", "30", name)
            raise RuntimeError(f"Task container {name} exited with {state['ExitCode']}: {logs[-2000:]}")
        time.sleep(0.25)  # Bounded readiness polling, not a timing assertion.
    raise RuntimeError(f"Task container {name} did not become ready")


def port(name: str, internal: str) -> str:
    data = json.loads(docker("inspect", name))[0]
    return data["NetworkSettings"]["Ports"][internal][0]["HostPort"]


def ci_gates() -> int:
    """Run the unchanged local gate script with forbidden dotenv loading disabled."""
    with tempfile.TemporaryDirectory(prefix="met93-gates-") as temp:
        work = Path(temp)
        guard = work / "sitecustomize.py"
        guard.write_text(
            "try:\n"
            "    from pydantic_settings import BaseSettings\n"
            "except ImportError:\n"
            "    pass\n"
            "else:\n"
            "    original = BaseSettings.__init__\n"
            "    def no_dotenv(self, *args, **kwargs):\n"
            "        kwargs['_env_file'] = None\n"
            "        original(self, *args, **kwargs)\n"
            "    BaseSettings.__init__ = no_dotenv\n",
            encoding="utf-8",
        )
        (work / "generated-test-config").write_text("ci-only-not-a-secret-key", encoding="utf-8")
        shell = work / "gates.sh"
        shell.write_text(
            "#!/usr/bin/env bash\n"
            + "export MET93_DOTENV_GUARD="
            + shlex.quote(work.as_posix())
            + "\n"
            + 'export PYTHONPATH="$MET93_DOTENV_GUARD"\n'
            + 'env() { if [ "$1" = "-i" ]; then shift; command env -i "PYTHONPATH=$MET93_DOTENV_GUARD" "SECRET_KEY_FILE=$MET93_DOTENV_GUARD/generated-test-config" "POSTGRES_PASSWORD_FILE=$MET93_DOTENV_GUARD/generated-test-config" "$@"; else command env "$@"; fi; }\n'
            + 'docker() { if [ "$1" = "run" ] && [ "${!#}" = "rabbitmq:4" ]; then command docker "${@:1:$#-1}" -e "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=+S 2:2 +SDcpu 1 +SDio 1" -e "RABBITMQ_CTL_ERL_ARGS=+S 1:1 +SDcpu 1 +SDio 1" rabbitmq:4; elif [ "$1" = "exec" ] && [ "$3" = "rabbitmq-diagnostics" ]; then command docker exec --user rabbitmq "${@:2}"; else command docker "$@"; fi; }\n'
            + "export -f env docker\n"
            + "bash scripts/ci-check.sh\n",
            encoding="utf-8",
        )
        bash = Path("C:/Program Files/Git/bin/bash.exe")
        executable = str(bash) if bash.exists() else "bash"
        print("Running bash scripts/ci-check.sh; dotenv disabled; task RabbitMQ scheduler bounds applied", flush=True)
        return subprocess.run([executable, str(shell)], cwd=ROOT, timeout=1800).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", choices=("notification", "occupancy", "both"), default="both")
    parser.add_argument("--negative-control", action="store_true")
    parser.add_argument("--ci-gates", action="store_true")
    args = parser.parse_args()
    if args.ci_gates:
        return ci_gates()
    suffix = uuid.uuid4().hex[:12]
    pg, broker = f"met93-pg-{suffix}", f"met93-rmq-{suffix}"
    owned = []
    initial_missing_locks = [
        ROOT / "apps" / f"{name}-service" / "uv.lock"
        for name in ("notification", "occupancy")
        if not (ROOT / "apps" / f"{name}-service" / "uv.lock").exists()
    ]
    try:
        owned.append(pg)
        docker(
            "run",
            "-d",
            "--name",
            pg,
            "-e",
            "POSTGRES_USER=met93",
            "-e",
            "POSTGRES_PASSWORD=ci-only-password",
            "-p",
            "127.0.0.1::5432",
            "postgres:17",
        )
        owned.append(broker)
        docker(
            "run",
            "-d",
            "--name",
            broker,
            "-e",
            "RABBITMQ_DEFAULT_USER=met93",
            "-e",
            "RABBITMQ_DEFAULT_PASS=ci-only-password",
            "-e",
            "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=+S 2:2 +SDcpu 1 +SDio 1",
            "-e",
            "RABBITMQ_CTL_ERL_ARGS=+S 1:1 +SDcpu 1 +SDio 1",
            "-p",
            "127.0.0.1::5672",
            "rabbitmq:4",
        )
        wait_ready(pg, ["pg_isready", "-U", "met93"])
        wait_ready(broker, ["rabbitmq-diagnostics", "-q", "ping"])
        pg_port, broker_port = port(pg, "5432/tcp"), port(broker, "5672/tcp")
        print(f"Task-owned PostgreSQL/RabbitMQ ready on 127.0.0.1:{pg_port}/{broker_port}", flush=True)
        with tempfile.TemporaryDirectory(prefix="met93-checks-") as temp:
            work = Path(temp)
            credential = work / "generated-test-password"
            credential.write_text("ci-only-password", encoding="utf-8")
            bootstrap = work / "isolated_pytest.py"
            bootstrap.write_text(BOOTSTRAP, encoding="utf-8")
            components = ("notification", "occupancy") if args.component == "both" else (args.component,)
            for component in components:
                service = ROOT / "apps" / f"{component}-service"
                database = f"met93_{component}"
                docker("exec", pg, "psql", "-U", "met93", "-d", "postgres", "-c", f"CREATE DATABASE {database}")
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k.upper()
                    in {
                        "PATH",
                        "SYSTEMROOT",
                        "WINDIR",
                        "TEMP",
                        "TMP",
                        "USERPROFILE",
                        "HOME",
                        "APPDATA",
                        "LOCALAPPDATA",
                        "UV_CACHE_DIR",
                        "UV_PYTHON_INSTALL_DIR",
                        "COMSPEC",
                        "PATHEXT",
                    }
                }
                env.update(
                    {
                        "DJANGO_SETTINGS_MODULE": "config.settings",
                        "PYTHONUTF8": "1",
                        "PYTHONPATH": os.pathsep.join((str(service), str(ROOT / "packages/metro_common"))),
                        "POSTGRES_HOST": "127.0.0.1",
                        "POSTGRES_PORT": pg_port,
                        "POSTGRES_DB": database,
                        "POSTGRES_USER": "met93",
                        "POSTGRES_PASSWORD_FILE": str(credential),
                        "ALLOWED_HOSTS": '["localhost","testserver"]',
                        "RABBITMQ_HOST": "127.0.0.1",
                        "RABBITMQ_PORT": broker_port,
                        "RABBITMQ_USER": "met93",
                        "RABBITMQ_PASSWORD_FILE": str(credential),
                    }
                )
                prefix = ["uv", "run", "--project", str(service), "--group", "dev", "python", str(bootstrap)]

                def child(arguments: list[str], mutation: bool = False) -> int:
                    run_env = {**env, **({"MET93_MUTATION": "notification-inbox"} if mutation else {})}
                    print(
                        f"MET-93 {component}: {' '.join(arguments)}; dotenv disabled; mutation={mutation}", flush=True
                    )
                    return subprocess.run(prefix + arguments, cwd=work, env=run_env, timeout=600).returncode

                for command in (["migrate"], ["migration-check"]):
                    if child(command):
                        return 1
                tests = [
                    str(
                        service
                        / (
                            "notifications/tests/test_message_ordering.py"
                            if component == "notification"
                            else "occupancy/tests/test_message_ordering.py"
                        )
                    )
                ]
                if component == "notification":
                    tests.extend(
                        str(service / path)
                        for path in (
                            "notifications/tests/test_ticket_purchased.py",
                            "notifications/tests/test_fr064_core_events_flow.py",
                            "notifications/tests/test_event_time.py",
                        )
                    )
                else:
                    tests.append(str(service / "occupancy/tests/test_idempotency.py"))
                config = ["-c", str(service / "pytest.ini"), "--no-migrations", "-q"]
                if child(tests + config):
                    return 1
                if args.negative_control and component == "notification":
                    selected = [tests[0] + "::test_transactional_inbox_result_wins_over_stale_precheck", *config]
                    result = child(selected, mutation=True)
                    if result != 1:
                        raise RuntimeError(f"Expected assertion failure from broken inbox guard, got exit {result}")
                    print("NEGATIVE CONTROL DETECTED: broken inbox identity guard (expected pytest exit 1)", flush=True)
        return 0
    finally:
        for name in reversed(owned):
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, timeout=30)
        for lock in initial_missing_locks:
            if lock.exists():
                lock.unlink()
        print(
            "Removed only task-owned MET-93 containers, anonymous volumes and newly generated untracked locks",
            flush=True,
        )


if __name__ == "__main__":
    raise SystemExit(main())
