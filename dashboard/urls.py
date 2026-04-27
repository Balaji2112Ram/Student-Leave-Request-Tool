"""
Student Dashboard - URL Configuration
RESTful API routes for all dashboard endpoints
"""

from django.urls import path
from .views import (
    DashboardSummaryView,
    LeaveTypeListView,
    MyLeaveQuotaView,
    LeaveRequestView,
    CancelLeaveRequestView,
    NotificationListView,
)

app_name = "dashboard"

urlpatterns = [

    # ── Dashboard Summary (single-call page load) ──────────────────
    # GET  /api/dashboard/summary/
    path("summary/",DashboardSummaryView.as_view(),name="dashboard-summary",),

    # ── Leave Types ────────────────────────────────────────────────
    # GET  /api/dashboard/leave-types/
    path("leave-types/",LeaveTypeListView.as_view(),name="leave-types",),

    # ── My Leave Quota ─────────────────────────────────────────────
    # GET  /api/dashboard/my-quota/
    path("my-quota/",MyLeaveQuotaView.as_view(),name="my-quota",),

    # ── Leave Requests ─────────────────────────────────────────────
    # GET  /api/dashboard/leave-requests/          → list my requests
    # POST /api/dashboard/leave-requests/          → submit new request
    path("leave-requests/",LeaveRequestView.as_view(),name="leave-requests",),

    # POST /api/dashboard/leave-requests/<id>/cancel/
    path("leave-requests/<uuid:pk>/cancel/",CancelLeaveRequestView.as_view(),name="cancel-leave-request",),

    # ── Notifications ──────────────────────────────────────────────
    # GET   /api/dashboard/notifications/          → list
    # PATCH /api/dashboard/notifications/          → mark all read
    path("notifications/",NotificationListView.as_view(),name="notifications",),
]

# ──────────────────────────────────────────────────────────────
#  Root-level urls.py (project/urls.py)
# ──────────────────────────────────────────────────────────────
#
#  from django.urls import path, include
#
#  urlpatterns = [
#      path("api/auth/",      include("apps.authentication.urls")),
#      path("api/dashboard/", include("apps.dashboard.urls")),
#  ]
