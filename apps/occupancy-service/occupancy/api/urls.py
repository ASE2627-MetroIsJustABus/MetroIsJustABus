from django.urls import path

from occupancy.api.views import (
    StaffTripCapacityOverrideView,
    StaffTripOccupancyDetailView,
    StaffTripOccupancyListView,
    StaffVehicleTypeCapacityListView,
    StaffVehicleTypeCapacityUpdateView,
)

urlpatterns = [
    path("staff/trips", StaffTripOccupancyListView.as_view(), name="staff-trip-occupancy-list"),
    path("staff/trips/<uuid:trip_id>", StaffTripOccupancyDetailView.as_view(), name="staff-trip-occupancy-detail"),
    path(
        "staff/trips/<uuid:trip_id>/capacity",
        StaffTripCapacityOverrideView.as_view(),
        name="staff-trip-capacity-override",
    ),
    path("staff/vehicle-types", StaffVehicleTypeCapacityListView.as_view(), name="staff-vehicle-type-capacity-list"),
    path(
        "staff/vehicle-types/<str:vehicle_type_code>",
        StaffVehicleTypeCapacityUpdateView.as_view(),
        name="staff-vehicle-type-capacity-update",
    ),
]
