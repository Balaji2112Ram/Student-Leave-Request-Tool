from django.shortcuts import render

# Create your views here.

"""
Student Leave Management System - API Views
RESTful API views with authentication, logging, error handling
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
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.exceptions import ValidationError, AuthenticationFailed
from rest_framework_simplejwt.tokens import RefreshToken, TokenError
from rest_framework_simplejwt.exceptions import InvalidToken

from .models import Student, LoginAuditLog
from .serializers import (
    StudentLoginSerializer,
    StudentProfileSerializer,
    StudentRegisterSerializer,
    LoginAuditLogSerializer,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
#  THROTTLE CLASSES
# ─────────────────────────────────────────────

class LoginRateThrottle(AnonRateThrottle):
    """Throttle login attempts: 5 per minute per IP"""
    rate = "5/min"
    scope = "login"


# ─────────────────────────────────────────────
#  HELPER: Standard API Response Format
# ─────────────────────────────────────────────

def api_response(success: bool, message: str, data=None,
                 errors=None, status_code=200) -> Response:
    """
    Unified API response format for all endpoints.
    Always returns consistent JSON structure.
    """
    payload = {
        "success": success,
        "message": message,
        "data": data or {},
        "errors": errors or {},
        "timestamp": timezone.now().isoformat(),
    }
    return Response(payload, status=status_code)


# ─────────────────────────────────────────────
#  VIEW: Student Login
# ─────────────────────────────────────────────

class StudentLoginView(APIView):
    """
    POST /api/auth/student/login/

    Authenticates student with register_number + password.
    Returns JWT access + refresh tokens on success.

    Features:
    - Rate throttling (5 attempts/min per IP)
    - Audit logging (success + failure)
    - Structured error messages
    - Last login IP tracking
    """

    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    def post(self, request, *args, **kwargs):
        logger.info(
            f"Login attempt | IP: {self._get_ip(request)} | "
            f"Register#: {request.data.get('register_number', 'unknown')}"
        )

        serializer = StudentLoginSerializer(
            data=request.data,
            context={"request": request}
        )

        try:
            serializer.is_valid(raise_exception=True)

        except ValidationError as e:
            logger.warning(
                f"Login validation failed: {e.detail} | "
                f"IP: {self._get_ip(request)}"
            )
            return api_response(
                success=False,
                message="Login failed. Please check your credentials.",
                errors=e.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        except Exception as e:
            logger.error(f"Unexpected error in login: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="An unexpected error occurred. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Successful validation
        student = serializer.validated_data["student"]
        ip = serializer.validated_data["ip"]
        user_agent = serializer.validated_data["user_agent"]

        # Update last login IP
        try:
            Student.objects.filter(pk=student.pk).update(last_login_ip=ip)
        except DatabaseError:
            logger.warning(f"Failed to update last_login_ip for {student.register_number}")

        # Create audit log entry
        try:
            LoginAuditLog.objects.create(
                student=student,
                register_number=student.register_number,
                ip_address=ip,
                user_agent=user_agent,
                status="SUCCESS",
            )
        except Exception as e:
            logger.error(f"Audit log creation failed: {e}")

        # Serialize student profile with tokens
        profile_data = StudentProfileSerializer(
            student, context={"request": request}
        ).data

        logger.info(
            f"Login SUCCESS | Student: {student.register_number} | "
            f"IP: {ip} | Class: {student.class_display}"
        )

        return api_response(
            success=True,
            message=f"Welcome back, {student.first_name}! Login successful.",
            data=profile_data,
            status_code=status.HTTP_200_OK,
        )

    def _get_ip(self, request):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
        return forwarded.split(",")[0] if forwarded else request.META.get("REMOTE_ADDR", "unknown")


# ─────────────────────────────────────────────
#  VIEW: Student Logout
# ─────────────────────────────────────────────

class StudentLogoutView(APIView):
    """
    POST /api/auth/student/logout/
    Blacklists the refresh token (JWT invalidation)
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        refresh_token = request.data.get("refresh_token")
        if not refresh_token:
            return api_response(
                success=False,
                message="Refresh token is required for logout.",
                errors={"refresh_token": "This field is required."},
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            token = RefreshToken(refresh_token)
            token.blacklist()

            # Audit log
            LoginAuditLog.objects.create(
                student=request.user if hasattr(request.user, "register_number") else None,
                register_number=getattr(request.user, "register_number", "unknown"),
                status="LOGOUT",
            )

            logger.info(f"Logout: {getattr(request.user, 'register_number', 'unknown')}")
            return api_response(
                success=True,
                message="Logged out successfully.",
                status_code=status.HTTP_200_OK,
            )

        except TokenError as e:
            logger.warning(f"Logout token error: {e}")
            return api_response(
                success=False,
                message="Invalid or expired token.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )


# ─────────────────────────────────────────────
#  VIEW: Student Register
# ─────────────────────────────────────────────

class StudentRegisterView(generics.CreateAPIView):
    """
    POST /api/auth/student/register/
    Creates new student account with full validation.
    """

    permission_classes = [AllowAny]
    serializer_class = StudentRegisterSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as e:
            logger.warning(f"Registration validation failed: {e.detail}")
            return api_response(
                success=False,
                message="Registration failed. Please fix the errors below.",
                errors=e.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"Unexpected registration error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="Registration failed due to a server error.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            student = serializer.save()
        except DatabaseError as e:
            logger.error(f"DB error during registration: {e}")
            return api_response(
                success=False,
                message="Unable to create account. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        profile_data = StudentProfileSerializer(
            student, context={"request": request}
        ).data

        logger.info(f"New student registered: {student.register_number}")
        return api_response(
            success=True,
            message="Account created successfully! You can now login.",
            data=profile_data,
            status_code=status.HTTP_201_CREATED,
        )


# ─────────────────────────────────────────────
#  VIEW: Student Profile (Protected)
# ─────────────────────────────────────────────

class StudentProfileView(generics.RetrieveUpdateAPIView):
    """
    GET  /api/auth/student/profile/  → get own profile
    PUT  /api/auth/student/profile/  → update own profile
    """

    permission_classes = [IsAuthenticated]
    serializer_class = StudentProfileSerializer

    def get_object(self):
        return self.request.user

    def retrieve(self, request, *args, **kwargs):
        try:
            student = self.get_object()
            data = StudentProfileSerializer(student, context={"request": request}).data
            return api_response(
                success=True,
                message="Profile fetched successfully.",
                data=data,
            )
        except ObjectDoesNotExist:
            return api_response(
                success=False,
                message="Student profile not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        except Exception as e:
            logger.error(f"Profile fetch error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="Unable to fetch profile.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ─────────────────────────────────────────────
#  VIEW: Login Audit Logs (Admin / Staff only)
# ─────────────────────────────────────────────

class LoginAuditListView(generics.ListAPIView):
    """
    GET /api/auth/audit-logs/
    Returns login history for authenticated student.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = LoginAuditLogSerializer

    def get_queryset(self):
        return LoginAuditLog.objects.filter(
            register_number=self.request.user.register_number
        ).order_by("-timestamp")[:50]

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        data = LoginAuditLogSerializer(queryset, many=True).data
        return api_response(
            success=True,
            message="Audit logs fetched.",
            data={"logs": data, "count": len(data)},
        )

