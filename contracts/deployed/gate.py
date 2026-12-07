"""NFR-083 candidate overlays and expected-failure orchestration on the existing deployment."""

import hashlib
import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any  # Any: recorded command/contract JSON and runner callbacks


def require_negative(observed: dict[str, Any], prefix: str) -> None:
    if observed.get("exit_code") != 2 or not observed.get("assertion", "").startswith(prefix):
        raise RuntimeError(f"Negative control did not produce the expected contract failure {prefix}: {observed}")


def apply_candidate(context: Path, case: str) -> dict[str, str]:
    if case == "http":
        relative = "simulators/payment-sim/payments/services.py"
        old = 'body: dict[str, Any] = {"paymentId": str(payment.id), "status": payment.status}'
        new = 'body: dict[str, Any] = {"status": payment.status}'
    else:
        relative = "apps/ticketing-service/purchases/services.py"
        old = 'payload=payload.model_dump(mode="json", by_alias=True),'
        new = 'payload={k: v for k, v in payload.model_dump(mode="json", by_alias=True).items() if k != "passengerId"},'
    target = context / relative
    original = target.read_bytes()
    source = original.decode("utf-8")
    if source.count(old) != 1:
        raise RuntimeError(f"Candidate overlay no longer matches the intended production source: {relative}")
    target.write_bytes(source.replace(old, new).encode("utf-8"))
    return {
        "file": relative,
        "before_sha256": hashlib.sha256(original).hexdigest(),
        "after_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "change": "remove paymentId" if case == "http" else "remove passengerId",
    }


def run_contract_gate(
    *,
    root: Path,
    context: Path,
    scratch: Path,
    env: dict[str, str],
    compose: tuple[str, ...],
    dc: Callable[..., str],
    command: Callable[..., str],
    poll: Callable[..., None],
    shell: Callable[..., dict[str, Any]],
    evidence: dict[str, Any],
    verify_service_auth: bool = False,
) -> None:
    tag = env["DEMO_TAG"]
    probe_image = f"met83/contract-probe:{tag}"
    command(
        "docker",
        "build",
        "--build-arg",
        f"TICKETING_IMAGE=met83/ticketing:{tag}",
        "-f",
        str(context / "contracts/deployed/Dockerfile"),
        "-t",
        probe_image,
        str(context),
        timeout=600,
    )
    deployment = scratch / "contract-probe.compose.json"
    deployment.write_text(
        json.dumps(
            {
                "services": {
                    "contract-probe": {
                        "extends": {
                            "service": "ticketing-api",
                            "file": str(root / "tests/system/distributed-architecture.compose.yml"),
                        },
                        "image": probe_image,
                        "ports": [],
                        "environment": {
                            "DEMO_EMAIL": f"contracts-{env['DEMO_EMAIL']}",
                            "DEMO_PASSWORD_FILE": "/run/secrets/browser_password",
                        },
                        "secrets": ["browser_password"],
                    }
                }
            }
        )
    )
    probe_compose = (*compose, "--file", str(deployment))
    result: dict[str, Any] = {
        "probe_image": probe_image,
        "probe_image_id": command("docker", "image", "inspect", "--format", "{{.Id}}", probe_image),
        "baseline_source_revision": "8aa5302375990cbf66b56aee59431c9c75e8fa36",
        "expectation_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted((context / "contracts/deployed/baselines").glob("*.json"))
        },
        "phases": [],
        "candidates": [],
    }
    evidence["deployed_contracts"] = result

    def image_identity(service: str) -> dict[str, str]:
        container = dc("ps", "-q", service)
        image_id = command("docker", "inspect", "--format", "{{.Image}}", container)
        return {"container_id": container, "image_id": image_id}

    def test(case: str, phase: str) -> dict[str, Any]:
        args = (*probe_compose, "run", "--rm", "-T", "--no-deps", "contract-probe", "--case", case)
        child = subprocess.run(args, cwd=scratch, env=env, capture_output=True, text=True, timeout=90)
        evidence["commands"].append({"argv": list(args), "exit_code": child.returncode})
        lines = child.stdout.splitlines()
        payload = next(
            (
                json.loads(line.removeprefix("CONTRACT_RESULT="))
                for line in reversed(lines)
                if line.startswith("CONTRACT_RESULT=")
            ),
            {},
        )
        observed = {
            **payload,
            "phase": phase,
            "exit_code": child.returncode,
            "provider": image_identity("payment-sim" if case == "http" else "ticketing-api"),
        }
        wire = next(
            (json.loads(line.removeprefix("WIRE_EVENT=")) for line in lines if line.startswith("WIRE_EVENT=")), None
        )
        if wire:
            observed["wire_identity"] = wire
        result["phases"].append(observed)
        print(
            f"Contract {case} {phase}: exit {child.returncode}; {payload.get('assertion', payload.get('result', 'missing result'))}",
            flush=True,
        )
        return observed

    def require_pass(observed: dict[str, Any]) -> None:
        if observed["exit_code"] or observed.get("result") != "passed":
            raise RuntimeError(f"DEPLOYED_CONTRACT_GATE: {observed.get('assertion', observed)}")

    dc("up", "-d", "relay")
    for case, service, image, dockerfile, expected in (
        (
            "http",
            "payment-sim",
            "payment",
            "simulators/payment-sim/Dockerfile",
            "PAYMENT_RESPONSE_CONTRACT: 'paymentId' is a required property",
        ),
        (
            "event",
            "ticketing-api",
            "ticketing",
            "apps/ticketing-service/Dockerfile",
            "EVENT_CONTRACT: 'passengerId' is a required property",
        ),
    ):
        require_pass(test(case, "baseline"))
        overlay = scratch / f"candidate-{case}"
        shutil.copytree(context, overlay)
        mutation = apply_candidate(overlay, case)
        candidate_image = f"met83/{image}:{tag}-incompatible-{case}"
        command("docker", "build", "-f", str(overlay / dockerfile), "-t", candidate_image, str(overlay), timeout=600)
        override = scratch / f"candidate-{case}.compose.json"
        override.write_text(json.dumps({"services": {service: {"image": candidate_image}}}))
        candidate_compose = (*compose, "--file", str(override))
        command(*candidate_compose, "up", "-d", "--no-deps", "--force-recreate", service)

        def ready() -> bool:
            dc(
                "exec",
                "-T",
                service,
                "python",
                "-c",
                "from urllib.request import urlopen; urlopen('http://localhost:8000/health/ready',timeout=3)",
                check=False,
            )
            return evidence["commands"][-1]["exit_code"] == 0

        try:
            poll(ready, f"{service} incompatible candidate is not ready")
            candidate = test(case, "incompatible")
            require_negative(candidate, expected)
            if case == "event":
                # Production consumer rejects the same actual wire payload to its existing DLQ.
                poll(
                    lambda: any(
                        line.startswith("notification-service.events.dlq\t") and int(line.split("\t")[-1]) >= 1
                        for line in dc(
                            "exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_queues", "name", "messages"
                        ).splitlines()
                    ),
                    "Invalid event was not rejected by the real consumer to its DLQ",
                )
                event_id = candidate["wire_identity"]["event_id"]
                absence = shell(
                    "notification-api",
                    "import json; from inbox.models import InboxEvent, InboxNotification; "
                    f"print('MET83_JSON='+json.dumps({{'events':InboxEvent.objects.filter(event_id={event_id!r}).count(),"
                    f"'notifications':InboxNotification.objects.filter(event_id={event_id!r}).count()}}))",
                )
                if absence != {"events": 0, "notifications": 0}:
                    raise RuntimeError("Invalid candidate was silently processed by the consumer")
                candidate["receiver_rejected_without_processing"] = absence
            result["candidates"].append({"case": case, "image": candidate_image, "overlay": mutation})
        finally:
            dc("up", "-d", "--no-deps", "--force-recreate", service)
        poll(ready, f"{service} restored baseline is not ready")
        require_pass(test(case, "restored"))
    if verify_service_auth:
        # Same PostgreSQL/config and selection as CI; use only the allowlisted snapshot.
        suite_output = command(
            *probe_compose,
            "run",
            "--rm",
            "-T",
            "--no-deps",
            "--volume",
            f"{context.as_posix()}:/opt/test-repo:ro",
            "--workdir",
            "/opt/test-repo/apps/ticketing-service",
            "--entrypoint",
            "python",
            "contract-probe",
            "-m",
            "pytest",
            "--ds=config.settings",
            "--no-migrations",
            "-m",
            "not system",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            check=False,
            timeout=600,
        )
        suite_exit = evidence["commands"][-1]["exit_code"]
        evidence["service_auth_ticketing_ci_suite"] = {"exit_code": suite_exit, "output": suite_output}
        print(f"Ticketing PostgreSQL CI suite: exit {suite_exit}", flush=True)
        if suite_exit:
            raise RuntimeError("Ticketing PostgreSQL CI suite failed; see recorded pytest output")
        staff_email = f"auth-staff-contracts-{env['DEMO_EMAIL']}"
        shell(
            "core-api",
            "import json; from pathlib import Path; from django.utils import timezone; "
            "from accounts.models import User, AccountProfile, RoleAssignment; "
            f"u=User(email={staff_email!r}); u.set_password(Path('/run/secrets/browser_password').read_text().strip()); u.save(); "
            f"AccountProfile.objects.create(user=u,full_name='Auth probe staff',contact_email={staff_email!r}); "
            "RoleAssignment.objects.create(user=u,role='staff',assigned_at=timezone.now()); print('MET83_JSON='+json.dumps({'created':True}))",
        )
        require_pass(test("auth", "service-authentication"))
        evidence["service_auth_broker_permissions"] = dc(
            "exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_permissions", "-p", "/"
        )
        evidence["service_auth_broker_users"] = dc("exec", "-T", "rabbitmq", "rabbitmqctl", "-q", "list_users")
    # Preserve the original demonstration's commit-before-relay observation.
    dc("stop", "relay")
    result["result"] = "passed"
