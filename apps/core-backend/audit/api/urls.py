from django.urls import path

from audit.api.views import StaffAuditListView

urlpatterns = [
    path("staff/audit", StaffAuditListView.as_view(), name="staff-audit-list"),
]
