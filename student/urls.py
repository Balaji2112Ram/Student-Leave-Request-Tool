"""
Student Leave Management System - URL Configuration
RESTful API routes for authentication endpoints
"""

from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    StudentLoginView,
    StudentLogoutView,
    StudentRegisterView,
    StudentProfileView,
    LoginAuditListView,
)

app_name = "authentication"

urlpatterns = [
    # ── Authentication ──────────────────────────────────
    # POST   /api/auth/student/login/
    path(
        "student/login/",
        StudentLoginView.as_view(),
        name="student-login",
    ),

    # POST   /api/auth/student/logout/
    path(
        "student/logout/",
        StudentLogoutView.as_view(),
        name="student-logout",
    ),

    # POST   /api/auth/student/register/
    path(
        "student/register/",
        StudentRegisterView.as_view(),
        name="student-register",
    ),

    # POST   /api/auth/token/refresh/   → refresh JWT
    path(
        "token/refresh/",
        TokenRefreshView.as_view(),
        name="token-refresh",
    ),

    # ── Student Profile ─────────────────────────────────
    # GET / PUT  /api/auth/student/profile/
    path(
        "student/profile/",
        StudentProfileView.as_view(),
        name="student-profile",
    ),

    # ── Audit ───────────────────────────────────────────
    # GET   /api/auth/audit-logs/
    path(
        "audit-logs/",
        LoginAuditListView.as_view(),
        name="audit-logs",
    ),
]

# ──────────────────────────────────────────────────────
#  Root URL config (project-level urls.py)
# ──────────────────────────────────────────────────────
#
#  from django.urls import path, include
#
#  urlpatterns = [
#      path("api/auth/", include("apps.authentication.urls", namespace="authentication")),
#  ]
