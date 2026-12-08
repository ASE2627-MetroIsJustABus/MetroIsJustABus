from django.urls import path

from occupancy.api.views import StaffTripOccupancyDetailView, StaffTripOccupancyListView

urlpatterns = [
    path("staff/trips", StaffTripOccupancyListView.as_view(), name="staff-trip-occupancy-list"),
    path("staff/trips/<uuid:trip_id>", StaffTripOccupancyDetailView.as_view(), name="staff-trip-occupancy-detail"),
]
