"""MET-98 coordinator: one reused real environment, explicit post-effect barriers."""

import json
from pathlib import Path
from typing import Any  # Any: existing deployment callback and semantic JSON

from data01 import SERVICES, fixture, http
from run_distributed_architecture import demonstrate


def verify(evidence_path: Path) -> None:
    if evidence_path.exists():
        raise ValueError("Choose a new evidence path")
    result: dict[str, Any] = {"task": "MET-98", "requirement": "NFR-022", "result": "incomplete"}

    def scenarios(ctx: dict[str, Any]) -> None:
        ctx["evidence"]["task"] = "MET-98 / NFR-022"
        result["project"] = ctx["project"]
        # Stop only our generated project's worker; retain the topology it declared.
        ctx["dc"]("stop", "notification-consumer")
        for service, source in (
            ("ticketing-api", "apps/ticketing-service/purchases/tests/post_effect_probe.py"),
            ("notification-api", "apps/notification-service/notifications/tests/post_effect_probe.py"),
        ):
            ctx["dc"]("cp", str(ctx["context"] / source), service + ":/tmp/met98_probe.py")
        for service in SERVICES:
            fixture(ctx, service)
        status, login = http(
            ctx,
            "core-api",
            "/api/core/v1/auth/login",
            {"email": "data01-passenger@example.invalid", "password": ctx["test_password"]},
        )
        assert status == 200
        code = "import json,sys; sys.path.insert(0,'/tmp'); from met98_probe import run; print('MET83_JSON='+json.dumps(run(json.load(sys.stdin)['token'])))"
        # Fresh token goes to stdin, never argv, evidence, file or log.
        output = ctx["dc"](
            "exec",
            "-T",
            "ticketing-api",
            "python",
            "manage.py",
            "shell",
            "-c",
            code,
            input_text=json.dumps({"token": login["accessToken"]}),
        )
        result["http_scenarios"] = json.loads(
            next(s.removeprefix("MET83_JSON=") for s in output.splitlines() if s.startswith("MET83_JSON="))
        )
        result["publisher_uncertainty"] = ctx["shell"](
            "ticketing-api",
            "import json,sys; sys.path.insert(0,'/tmp'); from met98_probe import publish_with_confirmation_loss; print('MET83_JSON='+json.dumps(publish_with_confirmation_loss()))",
        )
        result["notification"] = ctx["shell"](
            "notification-api",
            "import json,sys; sys.path.insert(0,'/tmp'); from met98_probe import run; print('MET83_JSON='+json.dumps(run()))",
        )
        ids = [
            s["purchase_id"]
            for s in (result["http_scenarios"]["purchase"], result["http_scenarios"]["payment_response_loss"])
        ]
        ids.append(result["http_scenarios"]["purchase"]["control_purchase_id"])
        result["payments"] = ctx["shell"](
            "payment-sim",
            f"import json; from payments.models import Payment; rows=list(Payment.objects.filter(idempotency_key__in={ids!r}).values('idempotency_key','charge_count','request_count','status')); assert len(rows)==3 and all(r['charge_count']==1 and r['status']=='APPROVED' for r in rows); "
            "rows=[{'purchase_id':r.pop('idempotency_key'),**r} for r in rows]; print('MET83_JSON='+json.dumps(rows,default=str))",
        )
        result["regressions"] = {}
        for service, source, selection in (
            ("ticketing-api", "apps/ticketing-service", []),
            (
                "notification-api",
                "apps/notification-service",
                [
                    "notifications/tests/test_ticket_purchased.py",
                    "notifications/tests/test_deduplication.py",
                    "notifications/tests/test_services.py",
                    "inbox/tests/test_api.py",
                ],
            ),
        ):
            # Test dependencies and source exist only in this container's disposable /tmp.
            ctx["dc"](
                "exec",
                "-T",
                service,
                "/usr/local/bin/python",
                "-m",
                "pip",
                "install",
                "--quiet",
                "--disable-pip-version-check",
                "--target",
                "/tmp/met98-testdeps",
                "pytest==8.4.2",
                "pytest-django==4.11.1",
                "jsonschema[format]>=4.23,<5",
                timeout=180,
            )
            ctx["dc"]("cp", str(ctx["context"]), service + ":/tmp/met98-repo")
            args = [
                "--ds=config.settings",
                "--no-migrations",
                "-m",
                "not system",
                "-p",
                "no:cacheprovider",
                "--tb=short",
                "-q",
                *selection,
            ]
            code = f"import sys,os; sys.stderr=sys.stdout; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); os.chdir('/tmp/met98-repo/{source}'); sys.path[:0]=['/tmp/met98-testdeps','/tmp/met98-repo/{source}']; import django; django.setup(); from django.conf import settings; settings.ALLOWED_HOSTS=[*settings.ALLOWED_HOSTS,'testserver']; import pytest; sys.exit(pytest.main({args!r}))"
            output = ctx["dc"]("exec", "-T", service, "python", "-c", code, timeout=600, check=False)
            exit_code = ctx["evidence"]["commands"][-1]["exit_code"]
            result["regressions"][service] = {"pytest_args": args, "exit_code": exit_code, "output": output}
            assert exit_code == 0, service + " regression failed: " + output[-3000:]
            print(service + " focused regression: " + output.splitlines()[-1], flush=True)
        for service in ("ticketing-api", "notification-api"):
            ctx["dc"]("exec", "-T", service, "python", "manage.py", "makemigrations", "--check", "--dry-run")
        result["project"] = ctx["project"]
        result["result"] = "passed"
        print(
            "MET-98: post-effect HTTP/payment loss, reconciliation, real ack-loss redelivery and confirm uncertainty passed",
            flush=True,
        )

    child = evidence_path.with_name(evidence_path.stem + "-environment.json")
    try:
        demonstrate(child, fixture_hook=scenarios)
    except Exception as exc:
        result.update(result="failed", error=str(exc))
        raise
    finally:
        if child.exists():
            result["cleanup_exit_code"] = json.loads(child.read_text())["cleanup_exit_code"]
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        evidence_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
