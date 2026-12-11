from django.urls import path

from tickets.api.views import (
    StaffTicketLookupView,
    StaffTicketValidationListView,
    StaffValidationHistoryView,
    TicketDetailView,
    TicketListView,
    ValidationCreateView,
)

urlpatterns = [
    path("tickets", TicketListView.as_view(), name="ticket-list"),
    path("tickets/<uuid:ticket_id>", TicketDetailView.as_view(), name="ticket-detail"),
    path("validations", ValidationCreateView.as_view(), name="validation-create"),
    path("staff/tickets/<uuid:ticket_id>", StaffTicketLookupView.as_view(), name="staff-ticket-lookup"),
    path("staff/validations", StaffValidationHistoryView.as_view(), name="staff-validation-history"),
    path(
        "staff/tickets/<uuid:ticket_id>/validations",
        StaffTicketValidationListView.as_view(),
        name="staff-ticket-validations",
    ),
]
