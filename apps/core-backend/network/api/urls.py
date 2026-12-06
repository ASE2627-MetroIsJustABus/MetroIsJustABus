from django.urls import path

from network.api.views import (
    LineListView,
    LineOrderedStopsView,
    StaffLineDeactivateView,
    StaffLineDetailView,
    StaffLineListCreateView,
    StaffLinePatternsView,
    StaffStopDeactivateView,
    StaffStopDetailView,
    StaffStopListCreateView,
    StopLinesView,
    StopListView,
)

urlpatterns = [
    path("lines", LineListView.as_view(), name="line-list"),
    path("lines/<uuid:line_id>/stops", LineOrderedStopsView.as_view(), name="line-stop-list"),
    path("stops", StopListView.as_view(), name="stop-list"),
    path("stops/<uuid:stop_id>/lines", StopLinesView.as_view(), name="stop-line-list"),
    path("staff/lines", StaffLineListCreateView.as_view(), name="staff-line-list-create"),
    path("staff/lines/<uuid:line_id>", StaffLineDetailView.as_view(), name="staff-line-detail"),
    path("staff/lines/<uuid:line_id>/deactivate", StaffLineDeactivateView.as_view(), name="staff-line-deactivate"),
    path("staff/lines/<uuid:line_id>/patterns", StaffLinePatternsView.as_view(), name="staff-line-patterns"),
    path("staff/stops", StaffStopListCreateView.as_view(), name="staff-stop-list-create"),
    path("staff/stops/<uuid:stop_id>", StaffStopDetailView.as_view(), name="staff-stop-detail"),
    path("staff/stops/<uuid:stop_id>/deactivate", StaffStopDeactivateView.as_view(), name="staff-stop-deactivate"),
]
