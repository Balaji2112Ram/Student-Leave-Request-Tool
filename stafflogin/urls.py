"""
Staff Login System — urls.py
RESTful API route definitions for all staff auth endpoints.
"""

from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    StaffLoginView,
    StaffLogoutView,
    StaffRegisterView,
    StaffProfileView,
    StaffAuditLogView,
    ChangePasswordView,
)

app_name = "staff_auth"

urlpatterns = [

    # ── Authentication ─────────────────────────────────────────────────────
    # POST   /api/staff-auth/login/
    path("login/",           StaffLoginView.as_view(),      name="staff-login"),

    # POST   /api/staff-auth/logout/
    path("logout/",          StaffLogoutView.as_view(),     name="staff-logout"),

    # POST   /api/staff-auth/register/
    path("register/",        StaffRegisterView.as_view(),   name="staff-register"),

    # POST   /api/staff-auth/token/refresh/
    path("token/refresh/",   TokenRefreshView.as_view(),    name="staff-token-refresh"),

    # ── Profile ────────────────────────────────────────────────────────────
    # GET | PUT   /api/staff-auth/profile/
    path("profile/",         StaffProfileView.as_view(),    name="staff-profile"),

    # ── Security ───────────────────────────────────────────────────────────
    # GET    /api/staff-auth/audit-logs/
    path("audit-logs/",      StaffAuditLogView.as_view(),   name="staff-audit-logs"),

    # POST   /api/staff-auth/change-password/
    path("change-password/", ChangePasswordView.as_view(),  name="staff-change-password"),
]

# ───────────────────────────────────────────────────────────────────────────
#  Root-level urls.py (project/urls.py) — include this:
# ───────────────────────────────────────────────────────────────────────────
#
#  from django.urls import path, include
#
#  urlpatterns = [
#      path("api/auth/",       include("apps.authentication.urls")),  # Student
#      path("api/staff-auth/", include("apps.staff_auth.urls")),      # Staff  ← NEW
#      path("api/dashboard/",  include("apps.dashboard.urls")),
#  ]
