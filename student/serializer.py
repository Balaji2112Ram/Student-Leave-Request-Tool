"""
Student Leave Management System - Serializers
REST Framework serializers with full validation, error handling
"""

import logging
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Student, Staff, LoginAuditLog

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
#   STUDENT SERIALIZERS
# ─────────────────────────────────────────────

class StudentLoginSerializer(serializers.Serializer):
    """
    Serializer for student login endpoint.
    Validates register_number + password, returns JWT tokens.
    """

    register_number = serializers.CharField(
        max_length=20,
        min_length=6,
        trim_whitespace=True,
        error_messages={
            "required": "Register number is required.",
            "blank": "Register number cannot be empty.",
            "max_length": "Register number cannot exceed 20 characters.",
            "min_length": "Register number must be at least 6 characters.",
        }
    )
    password = serializers.CharField(
        write_only=True,
        min_length=6,
        style={"input_type": "password"},
        error_messages={
            "required": "Password is required.",
            "blank": "Password cannot be empty.",
            "min_length": "Password must be at least 6 characters.",
        }
    )

    def validate_register_number(self, value):
        """Sanitize and validate register number format"""
        value = value.strip().upper()
        if not value.replace("-", "").isalnum():
            raise serializers.ValidationError(
                "Register number can only contain letters, numbers, and hyphens."
            )
        return value

    def validate(self, attrs):
        """
        Cross-field validation: authenticate student.
        Logs all attempts to LoginAuditLog.
        """
        register_number = attrs.get("register_number")
        password = attrs.get("password")
        request = self.context.get("request")

        ip = self._get_client_ip(request)
        user_agent = request.META.get("HTTP_USER_AGENT", "") if request else ""

        # Check if student exists first
        try:
            student_exists = Student.objects.filter(
                register_number=register_number
            ).exists()
        except Exception as e:
            logger.error(f"DB error during login check: {e}")
            raise serializers.ValidationError(
                {"non_field_errors": "Service temporarily unavailable. Please try again."}
            )

        if not student_exists:
            self._log_failed_attempt(
                register_number, ip, user_agent, "Account not found"
            )
            logger.warning(f"Login attempt with unknown register_number: {register_number} from IP: {ip}")
            raise serializers.ValidationError(
                {"register_number": "No account found with this register number."}
            )

        # Authenticate
        user = authenticate(
            request=request,
            username=register_number,
            password=password
        )

        if user is None:
            self._log_failed_attempt(
                register_number, ip, user_agent, "Invalid password"
            )
            logger.warning(f"Failed login for: {register_number} from IP: {ip}")
            raise serializers.ValidationError(
                {"password": "Incorrect password. Please try again."}
            )

        if not user.is_active:
            self._log_failed_attempt(
                register_number, ip, user_agent, "Account inactive"
            )
            raise serializers.ValidationError(
                {"non_field_errors": "Your account has been deactivated. Contact your class teacher."}
            )

        # Successful login
        attrs["student"] = user
        attrs["ip"] = ip
        attrs["user_agent"] = user_agent

        logger.info(f"Successful login: {register_number} from IP: {ip}")
        return attrs

    def _get_client_ip(self, request):
        if not request:
            return None
        x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
        if x_forwarded_for:
            return x_forwarded_for.split(",")[0].strip()
        return request.META.get("REMOTE_ADDR")

    def _log_failed_attempt(self, register_number, ip, user_agent, reason):
        try:
            student = Student.objects.filter(register_number=register_number).first()
            LoginAuditLog.objects.create(
                student=student,
                register_number=register_number,
                ip_address=ip,
                user_agent=user_agent,
                status="FAILED",
                failure_reason=reason,
            )
        except Exception as e:
            logger.error(f"Failed to create audit log: {e}")


class StudentProfileSerializer(serializers.ModelSerializer):
    """Serializer for returning student profile data"""

    full_name = serializers.SerializerMethodField()
    class_display = serializers.SerializerMethodField()
    token = serializers.SerializerMethodField()
    refresh_token = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            "id", "register_number", "email",
            "first_name", "last_name", "full_name",
            "standard", "section", "class_display",
            "department", "phone_number", "date_joined",
            "token", "refresh_token",
        ]
        read_only_fields = ["id", "register_number", "date_joined"]

    def get_full_name(self, obj):
        return obj.get_full_name()

    def get_class_display(self, obj):
        return obj.class_display

    def get_token(self, obj):
        refresh = RefreshToken.for_user(obj)
        return str(refresh.access_token)

    def get_refresh_token(self, obj):
        refresh = RefreshToken.for_user(obj)
        return str(refresh)


class StudentRegisterSerializer(serializers.ModelSerializer):
    """Serializer for student registration with full validation"""

    password = serializers.CharField(
        write_only=True,
        min_length=8,
        style={"input_type": "password"},
        error_messages={"min_length": "Password must be at least 8 characters."}
    )
    confirm_password = serializers.CharField(
        write_only=True,
        style={"input_type": "password"}
    )

    class Meta:
        model = Student
        fields = [
            "register_number", "email",
            "first_name", "last_name",
            "standard", "section", "department",
            "phone_number", "date_of_birth",
            "password", "confirm_password",
        ]

    def validate_register_number(self, value):
        value = value.strip().upper()
        if Student.objects.filter(register_number=value).exists():
            raise serializers.ValidationError(
                "A student with this register number already exists."
            )
        return value

    def validate_email(self, value):
        value = value.strip().lower()
        if Student.objects.filter(email=value).exists():
            raise serializers.ValidationError(
                "An account with this email already exists."
            )
        return value

    def validate_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as e:
            raise serializers.ValidationError(list(e.messages))
        return value

    def validate(self, attrs):
        if attrs.get("password") != attrs.pop("confirm_password", None):
            raise serializers.ValidationError(
                {"confirm_password": "Passwords do not match."}
            )
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        student = Student(**validated_data)
        student.set_password(password)
        student.save()
        logger.info(f"Student registered: {student.register_number}")
        return student


class LoginAuditLogSerializer(serializers.ModelSerializer):
    """Serializer for audit logs (read-only)"""

    class Meta:
        model = LoginAuditLog
        fields = ["register_number", "ip_address", "status",
                  "failure_reason", "timestamp"]
        read_only_fields = fields
