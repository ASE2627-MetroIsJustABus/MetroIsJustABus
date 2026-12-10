# /// script
# requires-python = ">=3.13"
# dependencies = ["cryptography>=42", "jsonschema[format]>=4.23,<5", "pillow>=11"]
# ///
"""FR-024 / MET-23 (and FR-008 / FR-014, MET-12 / MET-18): public consultation in the passenger web app, as a visitor, on the MET-83 stack.

Reuses run_distributed_architecture.demonstrate() unchanged (images built from a snapshot of the working tree, the
disposable stack, the NFR-001 browser purchase). On the healthy stack (`on_stack`, before teardown):
1. seed a small network through core's real staff API, inside the core container (a throw-away staff user with
   generated credentials, never printed): three stops, line FR24 with its Outbound pattern, a published schedule
   with a daily variant and six trips in the next two hours (Europe/Lisbon), an active line-wide DELAY disruption,
   an active CANCELLATION of the third trip, and a PLANNED DIVERSION at Regional Hospital;
2. run `npm run test:consultation` (apps/web/tests/consultation.spec.ts, desktop and Pixel 7) in the browser image
   against the same web container, as a visitor, with the seeded service date and time window;
3. keep the Playwright summary and one compressed screenshot per screen and project.

    uv run tests/system/run_public_consultation.py --out docs/testing/fr-024-public-consultation --stack-evidence <tmp>/s.json
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any  # Any: JSON evidence and the runner's `dc` callback

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_distributed_architecture import demonstrate  # noqa: E402

MARKER = "FR024_JSON="
BROWSER = ("browser", "npm", "run", "test:consultation", "--", "--reporter=list,json")

# Runs in the core container through `manage.py shell` (core's own settings and JWT keys). Only public network data
# and generated credentials; nothing is printed except the ids and the departure window.
SEED = r"""
import json, secrets, uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from rest_framework.test import APIClient
from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import PatternStop, RoutePattern

API = "/api/core/v1"
zone = ZoneInfo("Europe/Lisbon")
now = datetime.now(zone)
start = (now + timedelta(minutes=10 - now.minute % 10)).replace(second=0, microsecond=0)
if start.hour >= 21:  # keep the six trips (and their stop times) inside one service day
    start = (start + timedelta(days=1)).replace(hour=8, minute=0)
day = start.date()
email, password = f"fr024-staff-{uuid.uuid4().hex[:8]}@example.invalid", secrets.token_urlsafe(18)
create_user_credentials(email=email, raw_password=password, full_name="FR-024 seeding", role=RoleAssignment.Role.STAFF)
client = APIClient(HTTP_HOST="localhost")
token = client.post(f"{API}/auth/login", {"email": email, "password": password}, format="json").json()["accessToken"]
client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

def call(method, path, body=None):
    response = getattr(client, method)(f"{API}{path}", body, format="json")
    assert response.status_code in (200, 201), (path, response.status_code, response.content[:300])
    return response.json() if response.content else {}

stops = [call("post", "/staff/stops", {"code": code, "name": name}) for code, name in
         (("FR24-UNI", "Campus Gate"), ("FR24-CEN", "Central Station"), ("FR24-HOS", "Regional Hospital"))]
line = call("post", "/staff/lines", {"code": "FR24", "name": "Campus Express"})
call("put", f"/staff/lines/{line['id']}/patterns", {"directionLabel": "Outbound", "stopIds": [s["id"] for s in stops]})
schedule = call("post", "/staff/schedules", {
    "lineId": line["id"], "name": "FR-024 timetable",
    "validFrom": str(day - timedelta(days=1)), "validTo": str(day + timedelta(days=30)),
    "variants": [{"code": "DAILY", "name": "Every day", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5, 6, 7]}],
})
variant = schedule["variants"][0]
pattern = RoutePattern.objects.get(line_id=line["id"])
pattern_stops = list(PatternStop.objects.filter(pattern=pattern).order_by("position").values_list("id", flat=True))
trips = []
for i in range(6):
    t = start + timedelta(minutes=20 * i)
    trips.append(call("post", f"/staff/schedules/{schedule['id']}/variants/{variant['id']}/trips", {
        "patternId": str(pattern.id), "publicIdentifier": f"FR24-{t:%H%M}", "startTime": f"{t:%H:%M}:00",
        "stopTimes": [{"patternStopId": str(p), "arrivalOffsetMinutes": 10 * k, "departureOffsetMinutes": 10 * k}
                      for k, p in enumerate(pattern_stops)],
    }))
call("post", f"/staff/schedules/{schedule['id']}/publish")
until = (start + timedelta(days=2)).isoformat()
call("post", "/staff/disruptions", {"type": "DELAY", "title": "FR24 roadworks delay", "description": "Roadworks on the campus road.",
     "delayMinutes": 5, "effectiveTo": until, "scope": {"lineIds": [line["id"]]}})
call("post", "/staff/disruptions", {"type": "CANCELLATION", "title": "FR24 trip cancelled",
     "effectiveTo": until, "scope": {"tripIds": [trips[2]["id"]]}})
call("post", "/staff/disruptions", {"type": "DIVERSION", "title": "FR24 planned diversion", "description": "Hospital stop moved.",
     "effectiveFrom": (start + timedelta(days=3)).isoformat(), "effectiveTo": (start + timedelta(days=4)).isoformat(),
     "scope": {"stopIds": [stops[2]["id"]]}})
# MET-12/MET-18: a second line and stop, a stop-only and a line+stop disruption, and one that already ended.
harbour = call("post", "/staff/stops", {"code": "FR25-HAR", "name": "Harbour Quay"})
line2 = call("post", "/staff/lines", {"code": "FR25", "name": "Harbour Shuttle"})
call("put", f"/staff/lines/{line2['id']}/patterns", {"directionLabel": "Inbound", "stopIds": [harbour["id"], stops[1]["id"]]})
call("post", "/staff/disruptions", {"type": "OTHER", "title": "Central Station lift out of service",
     "effectiveTo": until, "scope": {"stopIds": [stops[1]["id"]]}})
call("post", "/staff/disruptions", {"type": "OTHER", "title": "FR24 Central platform change",
     "effectiveTo": until, "scope": {"lineIds": [line["id"]], "stopIds": [stops[1]["id"]]}})
call("post", "/staff/disruptions", {"type": "DELAY", "title": "FR24 ended works", "delayMinutes": 3,
     "effectiveFrom": (now - timedelta(days=3)).isoformat(), "effectiveTo": (now - timedelta(days=2)).isoformat(),
     "scope": {"lineIds": [line["id"]]}})
last = start + timedelta(minutes=20 * 5 + 20)
print("FR024_JSON=" + json.dumps({"date": str(day), "from": f"{start - timedelta(minutes=5):%H:%M}",
      "to": f"{min(last, start.replace(hour=23, minute=59)):%H:%M}", "line": line["id"], "stops": [s["id"] for s in stops],
      "trips": [t["id"] for t in trips],
      "planned_day": str((start + timedelta(days=3)).date())}))
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stack-evidence", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    outcome: dict[str, Any] = {}

    def on_stack(project: str, dc: Any) -> None:
        output = dc("exec", "-T", "core-api", "python", "manage.py", "shell", "-c", SEED, timeout=300)
        seeded = json.loads(next(x.removeprefix(MARKER) for x in output.splitlines() if x.startswith(MARKER)))
        outcome["seeded"] = seeded
        raw = Path(tempfile.mkdtemp(prefix="fr024-"))
        raw.chmod(0o777)
        try:
            log = dc(
                "run", "--rm", "-T", "--pull", "never",
                "-v", f"{raw.as_posix()}:/fr024",
                "-e", "CONSULT_OUT=/fr024",
                "-e", f"CONSULT_DATE={seeded['date']}",
                "-e", f"CONSULT_FROM={seeded['from']}",
                "-e", f"CONSULT_TO={seeded['to']}",
                "-e", f"CONSULT_PLANNED_DAY={seeded['planned_day']}",
                "-e", "PLAYWRIGHT_JSON_OUTPUT_NAME=/fr024/results.json",
                *BROWSER,
                check=False,
                timeout=900,
            )  # fmt: skip
            outcome["log_tail"] = log.splitlines()[-30:]
            report = json.loads((raw / "results.json").read_text(encoding="utf-8"))
            outcome["stats"] = report.get("stats", {})
            outcome["tests"] = [
                {"title": spec["title"], "project": case["projectName"], "status": (case.get("results") or [{}])[-1].get("status"),
                 "error": (((case.get("results") or [{}])[-1].get("error") or {}).get("message") or "")[:400] or None}
                for suite in report.get("suites", []) for spec in suite.get("specs", []) for case in spec.get("tests", [])
            ]  # fmt: skip
            from PIL import Image

            out.mkdir(parents=True, exist_ok=True)
            for png in sorted(raw.glob("*.png")):
                image = Image.open(png).convert("RGB")
                if image.width > 800:
                    image = image.resize((800, round(image.height * 800 / image.width)), Image.Resampling.LANCZOS)
                image.quantize(colors=24, dither=Image.Dither.NONE).save(out / png.name, optimize=True)
        finally:
            shutil.rmtree(raw, ignore_errors=True)

    try:
        demonstrate(args.stack_evidence.resolve(), on_stack=on_stack)
    except Exception as exc:  # noqa: BLE001 - recorded in the summary, then the run fails
        outcome["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        print(f"[ERROR] {outcome['error']}", file=sys.stderr)
    stats = outcome.get("stats", {})
    summary = {
        "requirement": "FR-024",
        "ticket": "MET-23",
        "environment": "MET-83 disposable Docker Compose stack; Playwright browser image; NOT shared dev",
        "result": "pass"
        if stats and not stats.get("unexpected") and not stats.get("flaky") and "error" not in outcome
        else "fail",
        **outcome,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"FR-024 {summary['result']}: {json.dumps(stats)}")
    return 0 if summary["result"] == "pass" else 1


if __name__ == "__main__":
    if not sys.flags.utf8_mode:
        raise SystemExit(subprocess.run((sys.executable, "-X", "utf8", *sys.argv), check=False).returncode)
    raise SystemExit(main())
