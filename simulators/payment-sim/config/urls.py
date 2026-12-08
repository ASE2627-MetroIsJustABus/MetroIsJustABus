from django.db import DatabaseError, connection
from django.http import HttpRequest, JsonResponse
from django.urls import include, path

from config import metrics


def health(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


def ready(request: HttpRequest) -> JsonResponse:
    """Ready only when the simulator's SQLite database answers (conventions.md, Containers; NFR-071)."""
    try:
        connection.ensure_connection()
    except DatabaseError:
        return JsonResponse({"status": "unavailable", "dependency": "database"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("health/live", health),
    path("health/ready", ready),
    path("metrics", metrics.metrics),
    path("api/payment-sim/v1/", include("payments.api.urls")),
]
