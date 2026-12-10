from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from metro_common.build_info import build_identity

from config.env import env


def live(request: HttpRequest) -> JsonResponse:
    """Live probe: process is up and running (conventions.md, Containers)."""
    return JsonResponse({"status": "ok"})


def ready(request: HttpRequest) -> JsonResponse:
    """Ready only when the database answers (conventions.md, Containers)."""
    try:
        connection.ensure_connection()
    except DatabaseError:
        return JsonResponse({"status": "unavailable", "dependency": "database"}, status=503)
    return JsonResponse({"status": "ok"})


def version(request: HttpRequest) -> JsonResponse:
    """Which build is running: revision, CI run, build time, image (NFR-094). Public, like /health/live."""
    return JsonResponse(
        build_identity(
            "notification-service",
            git_sha=env.git_sha,
            build_run_id=env.build_run_id,
            build_time=env.build_time,
            image_ref=env.image_ref,
        )
    )
