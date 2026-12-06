from django.urls import path

from ticket_types.api.views import (
    StaffTicketTypeDetailView,
    StaffTicketTypeListCreateView,
    StaffTicketTypeRetireView,
    TicketTypeListView,
)

urlpatterns = [
    path("ticket-types", TicketTypeListView.as_view(), name="ticket-type-list"),
    path("staff/ticket-types", StaffTicketTypeListCreateView.as_view(), name="staff-ticket-type-list-create"),
    path(
        "staff/ticket-types/<uuid:ticket_type_id>",
        StaffTicketTypeDetailView.as_view(),
        name="staff-ticket-type-detail",
    ),
    path(
        "staff/ticket-types/<uuid:ticket_type_id>/retire",
        StaffTicketTypeRetireView.as_view(),
        name="staff-ticket-type-retire",
    ),
]
