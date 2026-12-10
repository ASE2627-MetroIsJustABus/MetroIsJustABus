from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from common import health, metrics

urlpatterns = [
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("health/version", health.version),
    path("metrics", metrics.metrics),
    path("api/notifications/v1/", include("subscriptions.api.urls")),
    path("api/notifications/v1/", include("preferences.api.urls")),
    path("api/notifications/v1/", include("inbox.api.urls")),
    path("api/notifications/v1/schema", SpectacularAPIView.as_view(), name="schema"),
]

handler400 = "common.errors.bad_request_view"
handler403 = "common.errors.permission_denied_view"
handler404 = "common.errors.not_found_view"
handler500 = "common.errors.server_error_view"
