from django.urls import path

from occupancy.api.views import (
    PublicTripExpectedCrowdingView,
    StaffPeakUsageAnalyticsView,
    StaffStopHourlyUsageAnalyticsView,
    StaffStopUsageAnalyticsView,
    StaffTripCapacityOverrideView,
    StaffTripOccupancyDetailView,
    StaffTripOccupancyListView,
    StaffTripUsageAnalyticsView,
    StaffVehicleTypeCapacityListView,
    StaffVehicleTypeCapacityUpdateView,
)

urlpatterns = [
    path(
        "trips/<uuid:trip_id>/expected-crowding",
        PublicTripExpectedCrowdingView.as_view(),
        name="public-trip-expected-crowding",
    ),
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
    path("staff/usage/stops", StaffStopUsageAnalyticsView.as_view(), name="staff-usage-stops"),
    path("staff/usage/stop-hours", StaffStopHourlyUsageAnalyticsView.as_view(), name="staff-usage-stop-hours"),
    path("staff/usage/trips", StaffTripUsageAnalyticsView.as_view(), name="staff-usage-trips"),
    path("staff/usage/peaks", StaffPeakUsageAnalyticsView.as_view(), name="staff-usage-peaks"),
]
