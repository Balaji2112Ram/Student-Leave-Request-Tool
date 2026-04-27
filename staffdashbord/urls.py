"""
Staff Dashboard — urls.py
RESTful routes for all staff dashboard endpoints.
"""

from django.urls import path
from .views import (
    StaffDashboardSummaryView,
    LeaveApproveRejectView,
    StaffLeaveRequestListView,
    StudentLeaveDetailView,
    StaffNotificationView,
)

app_name = "staff_dashboard"

urlpatterns = [

    # ── Dashboard summary (single call for full page) ──────────────────────
    # GET  /api/staff-dashboard/summary/
    path("summary/",
         StaffDashboardSummaryView.as_view(),
         name="staff-dashboard-summary"),

    # ── Leave Requests ─────────────────────────────────────────────────────
    # GET  /api/staff-dashboard/leave-requests/?status=PENDING&leave_type=MEDICAL
    path("leave-requests/",
         StaffLeaveRequestListView.as_view(),
         name="staff-leave-requests"),

    # POST /api/staff-dashboard/leave-requests/action/
    # Body: { "request_id": "uuid", "action": "APPROVED"|"REJECTED", "note": "..." }
    path("leave-requests/action/",
         LeaveApproveRejectView.as_view(),
         name="staff-leave-action"),

    # ── Student Leaves (Card 2) ────────────────────────────────────────────
    # GET  /api/staff-dashboard/student-leaves/
    path("student-leaves/",
         StudentLeaveDetailView.as_view(),
         name="student-leave-details"),

    # ── Notifications ──────────────────────────────────────────────────────
    # GET   /api/staff-dashboard/notifications/
    # PATCH /api/staff-dashboard/notifications/
    path("notifications/",
         StaffNotificationView.as_view(),
         name="staff-notifications"),
]

# ──────────────────────────────────────────────────────────────────────────────
#  Root urls.py — include this:
# ──────────────────────────────────────────────────────────────────────────────
#
#  urlpatterns = [
#      path("api/auth/",            include("apps.authentication.urls")),    # Student auth
#      path("api/staff-auth/",      include("apps.staff_auth.urls")),        # Staff auth
#      path("api/dashboard/",       include("apps.dashboard.urls")),         # Student dashboard
#      path("api/staff-dashboard/", include("apps.staff_dashboard.urls")),   # Staff dashboard ← NEW
#  ]