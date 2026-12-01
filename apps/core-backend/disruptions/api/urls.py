from django.urls import path

from disruptions.api import views

urlpatterns = [
    path("disruptions", views.PassengerDisruptionListView.as_view(), name="passenger-disruptions-list"),
    path(
        "disruptions/<uuid:disruption_id>",
        views.PassengerDisruptionDetailView.as_view(),
        name="passenger-disruptions-detail",
    ),
    path("staff/disruptions", views.StaffDisruptionListCreateView.as_view(), name="staff-disruptions-list-create"),
    path(
        "staff/disruptions/<uuid:disruption_id>",
        views.StaffDisruptionDetailView.as_view(),
        name="staff-disruptions-detail",
    ),
    path(
        "staff/disruptions/<uuid:disruption_id>/extend",
        views.StaffDisruptionExtendView.as_view(),
        name="staff-disruptions-extend",
    ),
    path(
        "staff/disruptions/<uuid:disruption_id>/close",
        views.StaffDisruptionCloseView.as_view(),
        name="staff-disruptions-close",
    ),
    path(
        "staff/disruptions/<uuid:disruption_id>/history",
        views.StaffDisruptionHistoryView.as_view(),
        name="staff-disruptions-history",
    ),
]
