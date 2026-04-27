from django.shortcuts import render

# Create your views here.
"""
Staff Login System — views.py
=====================================
RESTful API views:
  StaffLoginView          POST /api/staff-auth/login/
  StaffLogoutView         POST /api/staff-auth/logout/
  StaffRegisterView       POST /api/staff-auth/register/
  StaffProfileView        GET|PUT /api/staff-auth/profile/
  StaffAuditLogView       GET /api/staff-auth/audit-logs/
  ChangePasswordView      POST /api/staff-auth/change-password/

All views:
  ✓ IsAuthenticated permission (except login/register)
  ✓ Structured JSON responses via api_response()
  ✓ Detailed logging at every step
  ✓ Granular exception handling (DB, validation, unexpected)
  ✓ Rate throttle on login (5 / min per IP)
"""

import logging
import traceback
from django.utils import timezone
from django.db import DatabaseError
from django.core.exceptions import ObjectDoesNotExist
from rest_framework import status, generics
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.throttling import AnonRateThrottle
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.tokens import RefreshToken, TokenError

from .models import Staff, StaffLoginAuditLog
from .serializers import (
    StaffLoginSerializer,
    StaffProfileSerializer,
    StaffRegisterSerializer,
    StaffLoginAuditLogSerializer,
)

logger = logging.getLogger("staff_auth")


# ─────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def api_response(success: bool, message: str, data=None,
                 errors=None, status_code: int = 200) -> Response:
    """
    Unified response envelope — every endpoint returns this shape:
    {
      "success":   true | false,
      "message":   "Human-readable message",
      "data":      { ... },
      "errors":    { field: [msg] } | {},
      "timestamp": "ISO-8601"
    }
    """
    return Response(
        {
            "success":   success,
            "message":   message,
            "data":      data   or {},
            "errors":    errors or {},
            "timestamp": timezone.now().isoformat(),
        },
        status=status_code,
    )


def _get_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    return forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "?")


class StaffLoginThrottle(AnonRateThrottle):
    """5 login attempts per minute per IP."""
    rate  = "5/min"
    scope = "staff_login"


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 1 — STAFF LOGIN
#  POST /api/staff-auth/login/
# ─────────────────────────────────────────────────────────────────────────────

class StaffLoginView(APIView):
    """
    Process flow:
      1. Rate-throttle check            (5 req/min per IP)
      2. Deserialize + field validation  (employee_id format, password min-len)
      3. Cross-field auth validation     (existence → lock → active → password)
      4. Update last_login_ip
      5. Write SUCCESS audit log
      6. Return JWT tokens + profile
    """

    permission_classes = [AllowAny]
    throttle_classes   = [StaffLoginThrottle]

    def post(self, request, *args, **kwargs):
        ip = _get_ip(request)
        logger.info(
            f"[Login] Attempt | employee_id={request.data.get('employee_id','?')} | IP={ip}"
        )

        serializer = StaffLoginSerializer(
            data=request.data,
            context={"request": request},
        )

        # ── Validation ────────────────────────────────────────────────────────
        try:
            serializer.is_valid(raise_exception=True)

        except ValidationError as exc:
            logger.warning(f"[Login] Validation failed | errors={exc.detail} | IP={ip}")
            return api_response(
                success=False,
                message="Login failed. Please check your credentials.",
                errors=exc.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        except Exception:
            logger.error(f"[Login] Unexpected error:\n{traceback.format_exc()}")
            return api_response(
                success=False,
                message="An unexpected server error occurred. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # ── Post-validation steps ─────────────────────────────────────────────
        staff      = serializer.validated_data["staff"]
        ip_addr    = serializer.validated_data["ip"]
        user_agent = serializer.validated_data["user_agent"]

        # Update last login IP
        try:
            Staff.objects.filter(pk=staff.pk).update(last_login_ip=ip_addr)
        except DatabaseError as exc:
            logger.warning(f"[Login] Failed to update last_login_ip: {exc}")

        # Audit log
        try:
            StaffLoginAuditLog.objects.create(
                staff=staff,
                employee_id=staff.employee_id,
                ip_address=ip_addr,
                user_agent=user_agent,
                status="SUCCESS",
            )
        except Exception as exc:
            logger.error(f"[Audit] Write failed (non-critical): {exc}")

        # Build profile + tokens
        profile_data = StaffProfileSerializer(staff, context={"request": request}).data

        logger.info(
            f"[Login] SUCCESS | employee_id={staff.employee_id} | "
            f"role={staff.role} | class={staff.display_class} | IP={ip_addr}"
        )

        return api_response(
            success=True,
            message=f"Welcome, {staff.first_name}! You are logged in as {staff.get_role_display()}.",
            data=profile_data,
            status_code=status.HTTP_200_OK,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 2 — STAFF LOGOUT
#  POST /api/staff-auth/logout/
# ─────────────────────────────────────────────────────────────────────────────

class StaffLogoutView(APIView):
    """
    Blacklists the provided refresh token (JWT invalidation).
    Writes a LOGOUT audit record.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        refresh_token = request.data.get("refresh_token")
        if not refresh_token:
            return api_response(
                success=False,
                message="Refresh token is required to logout.",
                errors={"refresh_token": "This field is required."},
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            token = RefreshToken(refresh_token)
            token.blacklist()
        except TokenError as exc:
            logger.warning(f"[Logout] Invalid token: {exc}")
            return api_response(
                success=False,
                message="Token is invalid or already expired.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        # Audit
        try:
            StaffLoginAuditLog.objects.create(
                staff=request.user if hasattr(request.user, "employee_id") else None,
                employee_id=getattr(request.user, "employee_id", "unknown"),
                status="LOGOUT",
            )
        except Exception as exc:
            logger.warning(f"[Audit] Logout audit write failed: {exc}")

        logger.info(f"[Logout] SUCCESS | employee_id={getattr(request.user, 'employee_id', '?')}")
        return api_response(
            success=True,
            message="Logged out successfully.",
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 3 — STAFF REGISTER
#  POST /api/staff-auth/register/
# ─────────────────────────────────────────────────────────────────────────────

class StaffRegisterView(generics.CreateAPIView):
    """Create a new staff account (typically done by Admin)."""

    permission_classes = [AllowAny]           # Change to IsAdminUser in production
    serializer_class   = StaffRegisterSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as exc:
            logger.warning(f"[Register] Validation failed: {exc.detail}")
            return api_response(
                success=False,
                message="Registration failed. Please fix the errors below.",
                errors=exc.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.error(f"[Register] Unexpected error:\n{traceback.format_exc()}")
            return api_response(
                success=False,
                message="Server error during registration.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            staff = serializer.save()
        except DatabaseError as exc:
            logger.error(f"[Register] DB error: {exc}")
            return api_response(
                success=False,
                message="Unable to create staff account. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        profile_data = StaffProfileSerializer(staff, context={"request": request}).data
        logger.info(f"[Register] Staff created: {staff.employee_id}")
        return api_response(
            success=True,
            message="Staff account created successfully.",
            data=profile_data,
            status_code=status.HTTP_201_CREATED,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 4 — STAFF PROFILE
#  GET | PUT  /api/staff-auth/profile/
# ─────────────────────────────────────────────────────────────────────────────

class StaffProfileView(generics.RetrieveUpdateAPIView):
    """Authenticated staff fetches or updates their own profile."""

    permission_classes = [IsAuthenticated]
    serializer_class   = StaffProfileSerializer

    def get_object(self):
        return self.request.user

    def retrieve(self, request, *args, **kwargs):
        try:
            data = StaffProfileSerializer(request.user, context={"request": request}).data
            return api_response(success=True, message="Profile fetched.", data=data)
        except ObjectDoesNotExist:
            return api_response(
                success=False, message="Profile not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        except Exception:
            logger.error(traceback.format_exc())
            return api_response(
                success=False, message="Unable to fetch profile.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 5 — AUDIT LOG  (own logs only)
#  GET /api/staff-auth/audit-logs/
# ─────────────────────────────────────────────────────────────────────────────

class StaffAuditLogView(generics.ListAPIView):
    """Returns the last 50 login audit records for the authenticated staff."""

    permission_classes = [IsAuthenticated]
    serializer_class   = StaffLoginAuditLogSerializer

    def get_queryset(self):
        return StaffLoginAuditLog.objects.filter(
            employee_id=self.request.user.employee_id
        ).order_by("-timestamp")[:50]

    def list(self, request, *args, **kwargs):
        data = StaffLoginAuditLogSerializer(self.get_queryset(), many=True).data
        return api_response(
            success=True,
            message="Audit logs fetched.",
            data={"logs": data, "count": len(data)},
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 6 — CHANGE PASSWORD
#  POST /api/staff-auth/change-password/
# ─────────────────────────────────────────────────────────────────────────────

class ChangePasswordView(APIView):
    """Authenticated staff changes their own password."""

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        staff        = request.user
        old_password = request.data.get("old_password", "")
        new_password = request.data.get("new_password", "")

        errors = {}
        if not old_password:
            errors["old_password"] = "Current password is required."
        if not new_password or len(new_password) < 8:
            errors["new_password"] = "New password must be at least 8 characters."
        if errors:
            return api_response(
                success=False, message="Please fix the errors.",
                errors=errors, status_code=status.HTTP_400_BAD_REQUEST,
            )

        if not staff.check_password(old_password):
            return api_response(
                success=False,
                message="Current password is incorrect.",
                errors={"old_password": "Incorrect password."},
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        staff.set_password(new_password)
        staff.save(update_fields=["password"])
        logger.info(f"[Password] Changed for: {staff.employee_id}")
        return api_response(success=True, message="Password changed successfully.")

