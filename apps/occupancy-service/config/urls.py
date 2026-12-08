from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from common import health

urlpatterns = [
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("api/occupancy/v1/", include("occupancy.api.urls")),
    path("api/occupancy/v1/schema", SpectacularAPIView.as_view(), name="schema"),
]
