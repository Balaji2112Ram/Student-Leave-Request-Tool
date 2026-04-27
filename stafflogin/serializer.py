"""
Staff Login System — serializers.py
=====================================
Serializers:
  StaffLoginSerializer          — validates employee_id + password, returns JWT
  StaffProfileSerializer        — safe profile output + tokens
  StaffRegisterSerializer       — create staff with full field validation
  StaffLoginAuditLogSerializer  — read-only audit view
"""

import logging
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Staff, StaffLoginAuditLog, Department

logger = logging.getLogger("staff_auth")


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF LOGIN SERIALIZER
# ─────────────────────────────────────────────────────────────────────────────

class StaffLoginSerializer(serializers.Serializer):
    """
    Validates:
      1. employee_id format (alphanumeric + hyphens, 4-20 chars)
      2. password presence (min 6 chars)
      3. Account existence
      4. Account lock status
      5. Active status
      6. django.contrib.auth.authenticate() — password hash check

    On failure  → increments failed_attempts, logs audit record
    On success  → resets failed_attempts, logs audit record
    """

    employee_id = serializers.CharField(
        max_length=20,
        min_length=4,
        trim_whitespace=True,
        error_messages={
            "required":   "Employee ID is required.",
            "blank":      "Employee ID cannot be empty.",
            "max_length": "Employee ID cannot exceed 20 characters.",
            "min_length": "Employee ID must be at least 4 characters.",
        },
    )
    password = serializers.CharField(
        write_only=True,
        min_length=6,
        style={"input_type": "password"},
        error_messages={
            "required":   "Password is required.",
            "blank":      "Password cannot be empty.",
            "min_length": "Password must be at least 6 characters.",
        },
    )

    # ── Field-level sanitisation ──────────────────────────────────────────────

    def validate_employee_id(self, value: str) -> str:
        value = value.strip().upper()
        if not all(c.isalnum() or c == "-" for c in value):
            raise serializers.ValidationError(
                "Employee ID may only contain letters, numbers, and hyphens."
            )
        return value

    # ── Cross-field / auth validation ─────────────────────────────────────────

    def validate(self, attrs):
        employee_id = attrs["employee_id"]
        password    = attrs["password"]
        request     = self.context.get("request")

        ip         = self._get_client_ip(request)
        user_agent = request.META.get("HTTP_USER_AGENT", "") if request else ""

        # ── 1. Existence check ────────────────────────────────────────────────
        try:
            staff_qs = Staff.objects.filter(employee_id=employee_id)
            staff_exists = staff_qs.exists()
        except Exception as exc:
            logger.error(f"[DB] Error during staff existence check: {exc}")
            raise serializers.ValidationError(
                {"non_field_errors": "Service temporarily unavailable. Please try again."}
            )

        if not staff_exists:
            self._audit(None, employee_id, ip, user_agent, "FAILED", "Employee ID not found")
            logger.warning(f"[Login] Unknown employee_id: {employee_id}  IP: {ip}")
            raise serializers.ValidationError(
                {"employee_id": "No staff account found with this Employee ID."}
            )

        staff_obj = staff_qs.first()

        # ── 2. Account lock check ─────────────────────────────────────────────
        if staff_obj.is_account_locked:
            self._audit(staff_obj, employee_id, ip, user_agent, "LOCKED",
                        "Account locked due to repeated failures")
            logger.warning(f"[Security] Locked account login attempt: {employee_id}  IP: {ip}")
            raise serializers.ValidationError(
                {
                    "non_field_errors": (
                        "Your account has been locked after too many failed attempts. "
                        "Please contact the school administrator to unlock it."
                    )
                }
            )

        # ── 3. Active status check ────────────────────────────────────────────
        if not staff_obj.is_active:
            self._audit(staff_obj, employee_id, ip, user_agent, "FAILED", "Account deactivated")
            raise serializers.ValidationError(
                {"non_field_errors": "Your account has been deactivated. Contact HR / Admin."}
            )

        # ── 4. Authenticate (password hash check) ─────────────────────────────
        authenticated = authenticate(
            request=request,
            username=employee_id,
            password=password,
        )

        if authenticated is None:
            staff_obj.increment_failed_attempts()
            remaining = max(0, 5 - staff_obj.failed_attempts)
            self._audit(staff_obj, employee_id, ip, user_agent, "FAILED", "Wrong password")
            logger.warning(
                f"[Login] Wrong password: {employee_id}  "
                f"attempt={staff_obj.failed_attempts}  IP: {ip}"
            )
            msg = "Incorrect password."
            if remaining > 0:
                msg += f" {remaining} attempt(s) remaining before account lock."
            raise serializers.ValidationError({"password": msg})

        # ── 5. Success ────────────────────────────────────────────────────────
        authenticated.reset_failed_attempts()
        attrs["staff"]      = authenticated
        attrs["ip"]         = ip
        attrs["user_agent"] = user_agent
        logger.info(
            f"[Login] SUCCESS: {employee_id}  role={authenticated.role}  IP: {ip}"
        )
        return attrs

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _get_client_ip(request) -> str | None:
        if not request:
            return None
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
        return forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")

    @staticmethod
    def _audit(staff_obj, employee_id, ip, user_agent, status, reason=""):
        try:
            StaffLoginAuditLog.objects.create(
                staff=staff_obj,
                employee_id=employee_id,
                ip_address=ip,
                user_agent=user_agent,
                status=status,
                failure_reason=reason,
            )
        except Exception as exc:
            logger.error(f"[Audit] Failed to write audit log: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF PROFILE SERIALIZER  (output after successful login)
# ─────────────────────────────────────────────────────────────────────────────

class StaffProfileSerializer(serializers.ModelSerializer):
    """
    Safe read-only profile data returned to the frontend after login.
    Injects JWT access + refresh tokens as computed fields.
    """

    full_name     = serializers.SerializerMethodField()
    display_class = serializers.SerializerMethodField()
    role_display  = serializers.CharField(source="get_role_display", read_only=True)
    designation_display = serializers.CharField(source="get_designation_display", read_only=True)
    department_name = serializers.SerializerMethodField()
    access_token  = serializers.SerializerMethodField()
    refresh_token = serializers.SerializerMethodField()

    class Meta:
        model  = Staff
        fields = [
            "id", "employee_id", "email",
            "first_name", "last_name", "full_name",
            "role", "role_display",
            "designation", "designation_display",
            "department_name",
            "subject", "assigned_class", "assigned_section", "display_class",
            "phone", "date_joined",
            "access_token", "refresh_token",
        ]
        read_only_fields = fields

    def get_full_name(self, obj) -> str:
        return obj.get_full_name()

    def get_display_class(self, obj) -> str:
        return obj.display_class

    def get_department_name(self, obj) -> str:
        return obj.department.name if obj.department else ""

    def get_access_token(self, obj) -> str:
        return str(RefreshToken.for_user(obj).access_token)

    def get_refresh_token(self, obj) -> str:
        return str(RefreshToken.for_user(obj))


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF REGISTER SERIALIZER
# ─────────────────────────────────────────────────────────────────────────────

class StaffRegisterSerializer(serializers.ModelSerializer):
    """
    Full registration serializer with:
      - Unique employee_id + email validation
      - Django password strength validation
      - Password confirmation match
    """

    password         = serializers.CharField(write_only=True, min_length=8,
                                             style={"input_type": "password"},
                                             error_messages={"min_length": "Password must be ≥ 8 characters."})
    confirm_password = serializers.CharField(write_only=True, style={"input_type": "password"})

    class Meta:
        model  = Staff
        fields = [
            "employee_id", "email", "first_name", "last_name",
            "role", "designation", "subject",
            "assigned_class", "assigned_section",
            "phone", "password", "confirm_password",
        ]

    def validate_employee_id(self, value: str) -> str:
        value = value.strip().upper()
        if Staff.objects.filter(employee_id=value).exists():
            raise serializers.ValidationError("A staff with this Employee ID already exists.")
        return value

    def validate_email(self, value: str) -> str:
        value = value.strip().lower()
        if Staff.objects.filter(email=value).exists():
            raise serializers.ValidationError("This email is already registered.")
        return value

    def validate_password(self, value: str) -> str:
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value

    def validate(self, attrs):
        if attrs.get("password") != attrs.pop("confirm_password", None):
            raise serializers.ValidationError({"confirm_password": "Passwords do not match."})
        return attrs

    def create(self, validated_data: dict) -> Staff:
        password = validated_data.pop("password")
        staff = Staff(**validated_data)
        staff.set_password(password)
        staff.save()
        logger.info(f"[Register] New staff created: {staff.employee_id}")
        return staff


# ─────────────────────────────────────────────────────────────────────────────
#  AUDIT LOG SERIALIZER  (read-only)
# ─────────────────────────────────────────────────────────────────────────────

class StaffLoginAuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model  = StaffLoginAuditLog
        fields = ["employee_id", "ip_address", "status", "failure_reason", "timestamp"]
        read_only_fields = fields
