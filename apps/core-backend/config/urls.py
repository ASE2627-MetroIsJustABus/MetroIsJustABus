from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from common import health, metrics

urlpatterns = [
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("metrics", metrics.metrics),
    path("api/core/v1/", include("accounts.api.urls")),
    path("api/core/v1/", include("network.api.urls")),
    path("api/core/v1/", include("schedules.api.urls")),
    path("api/core/v1/", include("disruptions.api.urls")),
    path("api/core/v1/schema", SpectacularAPIView.as_view(), name="schema"),
]
