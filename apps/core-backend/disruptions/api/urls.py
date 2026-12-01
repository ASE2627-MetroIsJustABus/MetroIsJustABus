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
]
