"""
Student Dashboard - Serializers
Full validation, nested serializers, computed fields
"""

import logging
from datetime import date, timedelta
from django.utils import timezone
from rest_framework import serializers

from .models import LeaveType, StudentLeaveQuota, LeaveRequest, Notification

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
#  LEAVE TYPE
# ──────────────────────────────────────────────────────────────

class LeaveTypeSerializer(serializers.ModelSerializer):
    """Serializes a leave type master record."""

    class Meta:
        model  = LeaveType
        fields = [
            "id", "code", "name", "description",
            "max_days", "icon_name", "color_hex",
            "requires_document", "is_active",
        ]
        read_only_fields = fields


# ──────────────────────────────────────────────────────────────
#  STUDENT LEAVE QUOTA
# ──────────────────────────────────────────────────────────────

class StudentLeaveQuotaSerializer(serializers.ModelSerializer):
    """Returns quota + computed remaining / usage for one leave type."""

    leave_type    = LeaveTypeSerializer(read_only=True)
    remaining     = serializers.IntegerField(read_only=True)
    usage_percent = serializers.FloatField(read_only=True)

    class Meta:
        model  = StudentLeaveQuota
        fields = [
            "id", "leave_type", "academic_year",
            "total_allowed", "total_taken",
            "remaining", "usage_percent",
        ]
        read_only_fields = fields


# ──────────────────────────────────────────────────────────────
#  DASHBOARD SUMMARY  (single endpoint that feeds the whole page)
# ──────────────────────────────────────────────────────────────

class DashboardSummarySerializer(serializers.Serializer):
    """
    Aggregates everything the dashboard needs in one call:
      - student profile snippet
      - leave quotas per type
      - recent requests (last 5)
      - unread notification count
    """

    student_name      = serializers.CharField()
    register_number   = serializers.CharField()
    class_display     = serializers.CharField()
    academic_year     = serializers.CharField()
    total_leaves_taken = serializers.IntegerField()
    total_leaves_allowed = serializers.IntegerField()
    unread_notifications = serializers.IntegerField()
    quotas            = StudentLeaveQuotaSerializer(many=True)
    recent_requests   = serializers.SerializerMethodField()

    def get_recent_requests(self, obj):
        requests = obj.get("recent_requests", [])
        return LeaveRequestListSerializer(requests, many=True).data


# ──────────────────────────────────────────────────────────────
#  LEAVE REQUEST — LIST  (compact)
# ──────────────────────────────────────────────────────────────

class LeaveRequestListSerializer(serializers.ModelSerializer):
    """Compact view for showing recent requests in the dashboard."""

    leave_type_name  = serializers.CharField(source="leave_type.name",  read_only=True)
    leave_type_code  = serializers.CharField(source="leave_type.code",  read_only=True)
    leave_type_color = serializers.CharField(source="leave_type.color_hex", read_only=True)
    total_days       = serializers.IntegerField(read_only=True)
    status_display   = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model  = LeaveRequest
        fields = [
            "id", "leave_type_name", "leave_type_code", "leave_type_color",
            "from_date", "to_date", "total_days",
            "status", "status_display", "reason", "created_at",
        ]
        read_only_fields = fields


# ──────────────────────────────────────────────────────────────
#  LEAVE REQUEST — CREATE  (full validation)
# ──────────────────────────────────────────────────────────────

class LeaveRequestCreateSerializer(serializers.ModelSerializer):
    """
    Validates and creates a new leave request.
    Enforces:
      - from_date >= today
      - to_date   >= from_date
      - total_days <= remaining quota
      - no overlapping approved/pending request
    """

    leave_type_code = serializers.ChoiceField(
        choices=["MEDICAL", "MONTHLY", "LOP"],
        write_only=True,
        error_messages={
            "required":      "Leave type is required.",
            "invalid_choice": "'{input}' is not a valid leave type. Choose MEDICAL, MONTHLY, or LOP.",
        }
    )
    reason = serializers.CharField(
        min_length=10,
        max_length=500,
        error_messages={
            "required":   "Reason for leave is required.",
            "blank":      "Reason cannot be empty.",
            "min_length": "Please provide at least 10 characters for the reason.",
            "max_length": "Reason cannot exceed 500 characters.",
        }
    )
    from_date = serializers.DateField(
        error_messages={
            "required": "From date is required.",
            "invalid":  "Enter a valid date (YYYY-MM-DD).",
        }
    )
    to_date = serializers.DateField(
        error_messages={
            "required": "To date is required.",
            "invalid":  "Enter a valid date (YYYY-MM-DD).",
        }
    )

    class Meta:
        model  = LeaveRequest
        fields = ["leave_type_code", "from_date", "to_date", "reason", "document"]

    # ── Field-level validators ────────────────────────────────

    def validate_from_date(self, value):
        if value < date.today():
            raise serializers.ValidationError("From date cannot be in the past.")
        return value

    def validate_reason(self, value):
        return value.strip()

    # ── Cross-field validator ─────────────────────────────────

    def validate(self, attrs):
        from_date       = attrs.get("from_date")
        to_date         = attrs.get("to_date")
        leave_type_code = attrs.get("leave_type_code")
        student         = self.context["request"].user

        # Date order check
        if from_date and to_date and to_date < from_date:
            raise serializers.ValidationError(
                {"to_date": "End date must be on or after start date."}
            )

        # Resolve leave type
        try:
            leave_type = LeaveType.objects.get(code=leave_type_code, is_active=True)
        except LeaveType.DoesNotExist:
            raise serializers.ValidationError(
                {"leave_type_code": f"Leave type '{leave_type_code}' is not available."}
            )

        # Quota check
        total_days = (to_date - from_date).days + 1
        try:
            quota = StudentLeaveQuota.objects.get(
                student=student,
                leave_type=leave_type,
                academic_year="2024-25",
            )
            if total_days > quota.remaining:
                raise serializers.ValidationError(
                    {
                        "to_date": (
                            f"You only have {quota.remaining} day(s) remaining for "
                            f"{leave_type.name}. Requested {total_days} day(s)."
                        )
                    }
                )
        except StudentLeaveQuota.DoesNotExist:
            logger.warning(
                f"No quota record found for student={student.register_number}, "
                f"leave_type={leave_type_code}"
            )
            # Allow request creation even without quota — admin reviews

        # Overlap check: no other PENDING/APPROVED request overlapping these dates
        overlap = LeaveRequest.objects.filter(
            student=student,
            status__in=["PENDING", "APPROVED"],
            from_date__lte=to_date,
            to_date__gte=from_date,
        ).exists()

        if overlap:
            raise serializers.ValidationError(
                {
                    "from_date": (
                        "You already have a pending or approved leave that "
                        "overlaps with these dates."
                    )
                }
            )

        attrs["leave_type"] = leave_type
        return attrs

    def create(self, validated_data):
        validated_data.pop("leave_type_code", None)
        student = self.context["request"].user
        validated_data["student"] = student
        leave_request = LeaveRequest.objects.create(**validated_data)
        logger.info(
            f"LeaveRequest created | student={student.register_number} "
            f"| type={leave_request.leave_type.code} "
            f"| days={leave_request.total_days} | id={leave_request.id}"
        )
        return leave_request


# ──────────────────────────────────────────────────────────────
#  NOTIFICATION
# ──────────────────────────────────────────────────────────────

class NotificationSerializer(serializers.ModelSerializer):
    """Serializes student notifications."""

    class Meta:
        model  = Notification
        fields = ["id", "title", "message", "ntype", "is_read", "created_at"]
        read_only_fields = fields
