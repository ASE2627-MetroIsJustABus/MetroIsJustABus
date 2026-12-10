from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from common import health, metrics

urlpatterns = [
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("health/version", health.version),
    path("metrics", metrics.metrics),
    path("api/core/v1/", include("accounts.api.urls")),
    path("api/core/v1/", include("network.api.urls")),
    path("api/core/v1/", include("schedules.api.urls")),
    path("api/core/v1/", include("disruptions.api.urls")),
    path("api/core/v1/", include("audit.api.urls")),
    path("api/core/v1/schema", SpectacularAPIView.as_view(), name="schema"),
]

handler400 = "common.errors.bad_request_view"
handler403 = "common.errors.permission_denied_view"
handler404 = "common.errors.not_found_view"
handler500 = "common.errors.server_error_view"
