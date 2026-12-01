from django.urls import path

from network.api.views import (
    LineListView,
    LineOrderedStopsView,
    StaffStopDeactivateView,
    StaffStopDetailView,
    StaffStopListCreateView,
    StopListView,
)

urlpatterns = [
    path("lines", LineListView.as_view(), name="line-list"),
    path("lines/<uuid:line_id>/stops", LineOrderedStopsView.as_view(), name="line-stop-list"),
    path("stops", StopListView.as_view(), name="stop-list"),
    path("staff/stops", StaffStopListCreateView.as_view(), name="staff-stop-list-create"),
    path("staff/stops/<uuid:stop_id>", StaffStopDetailView.as_view(), name="staff-stop-detail"),
    path("staff/stops/<uuid:stop_id>/deactivate", StaffStopDeactivateView.as_view(), name="staff-stop-deactivate"),
]
