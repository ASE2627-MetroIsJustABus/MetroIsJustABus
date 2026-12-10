from django.urls import path

from schedules.api.views import (
    LineScheduleView,
    StaffHolidayDeactivateView,
    StaffHolidayDetailView,
    StaffHolidayListCreateView,
    StaffLineScheduleResolutionView,
    StaffScheduleDetailView,
    StaffScheduleListCreateView,
    StaffSchedulePublishView,
    StaffScheduleRetireView,
    StaffScheduleReviseView,
    StaffScheduleVariantCreateView,
    StaffScheduleVariantDeactivateView,
    StaffScheduleVariantDetailView,
    StaffScheduleVariantTripDeactivateView,
    StaffScheduleVariantTripDetailView,
    StaffScheduleVariantTripListCreateView,
    StopDeparturesView,
    TripDetailView,
)

urlpatterns = [
    path("lines/<uuid:line_id>/schedule", LineScheduleView.as_view(), name="line-schedule"),
    path("stops/<uuid:stop_id>/departures", StopDeparturesView.as_view(), name="stop-departures"),
    path("trips/<uuid:trip_id>", TripDetailView.as_view(), name="trip-detail"),
    path("staff/holidays", StaffHolidayListCreateView.as_view(), name="staff-holiday-list-create"),
    path("staff/holidays/<uuid:holiday_id>", StaffHolidayDetailView.as_view(), name="staff-holiday-detail"),
    path(
        "staff/holidays/<uuid:holiday_id>/deactivate",
        StaffHolidayDeactivateView.as_view(),
        name="staff-holiday-deactivate",
    ),
    path("staff/schedules", StaffScheduleListCreateView.as_view(), name="staff-schedule-list-create"),
    path("staff/schedules/<uuid:schedule_id>", StaffScheduleDetailView.as_view(), name="staff-schedule-detail"),
    path(
        "staff/schedules/<uuid:schedule_id>/publish",
        StaffSchedulePublishView.as_view(),
        name="staff-schedule-publish",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/retire",
        StaffScheduleRetireView.as_view(),
        name="staff-schedule-retire",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/revise",
        StaffScheduleReviseView.as_view(),
        name="staff-schedule-revise",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants",
        StaffScheduleVariantCreateView.as_view(),
        name="staff-schedule-variant-create",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>",
        StaffScheduleVariantDetailView.as_view(),
        name="staff-schedule-variant-detail",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/deactivate",
        StaffScheduleVariantDeactivateView.as_view(),
        name="staff-schedule-variant-deactivate",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips",
        StaffScheduleVariantTripListCreateView.as_view(),
        name="staff-schedule-variant-trip-list-create",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips/<uuid:trip_id>",
        StaffScheduleVariantTripDetailView.as_view(),
        name="staff-schedule-variant-trip-detail",
    ),
    path(
        "staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips/<uuid:trip_id>/deactivate",
        StaffScheduleVariantTripDeactivateView.as_view(),
        name="staff-schedule-variant-trip-deactivate",
    ),
    path(
        "staff/lines/<uuid:line_id>/schedule-resolution",
        StaffLineScheduleResolutionView.as_view(),
        name="staff-line-schedule-resolution",
    ),
]
