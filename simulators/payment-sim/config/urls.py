from django.conf import settings
from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.urls import include, path

from config import metrics
from config.build_info import build_identity


def health(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


def ready(request: HttpRequest) -> JsonResponse:
    """Ready only when the simulator's SQLite database answers (conventions.md, Containers; NFR-071)."""
    try:
        connection.ensure_connection()
    except DatabaseError:
        return JsonResponse({"status": "unavailable", "dependency": "database"}, status=503)
    return JsonResponse({"status": "ok"})


def version(request: HttpRequest) -> JsonResponse:
    """Which build is running: revision, CI run, build time, image (NFR-094). Public, like /health/live."""
    return JsonResponse(build_identity("payment-sim", **settings.BUILD_IDENTITY))


urlpatterns = [
    path("health/live", health),
    path("health/ready", ready),
    path("health/version", version),
    path("metrics", metrics.metrics),
    path("api/payment-sim/v1/", include("payments.api.urls")),
]
