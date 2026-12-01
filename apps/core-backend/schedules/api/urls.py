from django.urls import path

from schedules.api.views import (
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
)

urlpatterns = [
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
        "staff/lines/<uuid:line_id>/schedule-resolution",
        StaffLineScheduleResolutionView.as_view(),
        name="staff-line-schedule-resolution",
    ),
]
