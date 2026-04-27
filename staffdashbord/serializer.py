"""
Staff Dashboard — serializers.py
============================================================
Serializers:
  StaffDashboardSummarySerializer  — aggregated card data
  LeaveRequestDetailSerializer     — full request with student info
  LeaveTypeCountSerializer         — Card 1: per-type counts
  StudentLeaveDetailSerializer     — Card 2: per-student leave details
  ApproveRejectSerializer          — validate approve/reject action
  StaffNotificationSerializer      — notification list
  LeaveApprovalActionSerializer    — audit log read-only
"""

import logging
from django.utils import timezone
from django.db import transaction
from rest_framework import serializers

logger = logging.getLogger("staff_dashboard")


# ─────────────────────────────────────────────────────────────────────────────
#  FORWARD-COMPATIBLE IMPORTS
#  (these models live in the student dashboard app)
# ─────────────────────────────────────────────────────────────────────────────
# from apps.dashboard.models import LeaveRequest, LeaveType, StudentLeaveQuota
# from apps.staff_dashboard.models import StaffNotification, LeaveApprovalAction

# For self-contained demo we use string paths; in real project use direct imports.


# ─────────────────────────────────────────────────────────────────────────────
#  CARD 1 — LEAVE TYPE COUNTS
# ─────────────────────────────────────────────────────────────────────────────

class LeaveTypeCountSerializer(serializers.Serializer):
    """
    Serializes aggregated counts per leave type for Card 1.

    Input (built in view):
        {
          "code":        "MEDICAL",
          "name":        "Medical Leave",
          "color_hex":   "#e05260",
          "icon_name":   "medical",
          "total":       15,
          "pending":     4,
          "approved":    9,
          "rejected":    2,
        }
    """

    code         = serializers.CharField(max_length=20)
    name         = serializers.CharField(max_length=80)
    color_hex    = serializers.CharField(max_length=7)
    icon_name    = serializers.CharField(max_length=40)
    total        = serializers.IntegerField(min_value=0)
    pending      = serializers.IntegerField(min_value=0)
    approved     = serializers.IntegerField(min_value=0)
    rejected     = serializers.IntegerField(min_value=0)
    cancelled    = serializers.IntegerField(min_value=0, default=0)

    def validate(self, attrs):
        """Sanity-check: sub-counts must not exceed total."""
        sub_total = attrs["pending"] + attrs["approved"] + attrs["rejected"] + attrs.get("cancelled", 0)
        if sub_total != attrs["total"]:
            logger.warning(
                f"[Serializer] LeaveTypeCount mismatch for {attrs['code']}: "
                f"total={attrs['total']} vs sum={sub_total}"
            )
        return attrs


# ─────────────────────────────────────────────────────────────────────────────
#  CARD 2 — STUDENT LEAVE DETAILS
# ─────────────────────────────────────────────────────────────────────────────

class StudentLeaveDetailSerializer(serializers.Serializer):
    """
    Per-student leave summary shown in Card 2.
    Aggregated across all leave types for the staff's class.
    """

    student_id      = serializers.UUIDField()
    register_number = serializers.CharField(max_length=20)
    full_name       = serializers.CharField(max_length=120)
    standard        = serializers.CharField(max_length=5)
    section         = serializers.CharField(max_length=2)

    # Leave counts per type
    medical_taken   = serializers.IntegerField(min_value=0, default=0)
    monthly_taken   = serializers.IntegerField(min_value=0, default=0)
    lop_taken       = serializers.IntegerField(min_value=0, default=0)
    total_taken     = serializers.IntegerField(min_value=0, default=0)
    total_allowed   = serializers.IntegerField(min_value=0, default=36)
    remaining       = serializers.IntegerField(min_value=0, default=36)

    # Request status breakdown
    pending_count   = serializers.IntegerField(min_value=0, default=0)
    approved_count  = serializers.IntegerField(min_value=0, default=0)
    rejected_count  = serializers.IntegerField(min_value=0, default=0)

    # Latest request info
    last_request_date   = serializers.DateField(allow_null=True, default=None)
    last_request_status = serializers.CharField(max_length=10, allow_null=True, default=None)
    last_request_type   = serializers.CharField(max_length=80, allow_null=True, default=None)


# ─────────────────────────────────────────────────────────────────────────────
#  LEAVE REQUEST DETAIL  (for the request list / modal)
# ─────────────────────────────────────────────────────────────────────────────

class LeaveRequestDetailSerializer(serializers.Serializer):
    """
    Full detail of a single leave request — shown in the request modal.
    """

    id               = serializers.UUIDField()
    student_name     = serializers.CharField(max_length=120)
    register_number  = serializers.CharField(max_length=20)
    class_display    = serializers.CharField(max_length=20)
    leave_type_name  = serializers.CharField(max_length=80)
    leave_type_code  = serializers.CharField(max_length=20)
    leave_type_color = serializers.CharField(max_length=7)
    from_date        = serializers.DateField()
    to_date          = serializers.DateField()
    total_days       = serializers.IntegerField(min_value=1)
    reason           = serializers.CharField(max_length=500)
    status           = serializers.ChoiceField(choices=["PENDING", "APPROVED", "REJECTED", "CANCELLED"])
    document_url     = serializers.URLField(allow_null=True, default=None)
    created_at       = serializers.DateTimeField()
    reviewed_by_name = serializers.CharField(max_length=120, allow_null=True, default=None)
    reviewed_at      = serializers.DateTimeField(allow_null=True, default=None)
    rejection_note   = serializers.CharField(max_length=500, allow_blank=True, default="")


# ─────────────────────────────────────────────────────────────────────────────
#  APPROVE / REJECT ACTION
# ─────────────────────────────────────────────────────────────────────────────

class ApproveRejectSerializer(serializers.Serializer):
    """
    Validates the payload when staff approves or rejects a leave request.

    Required:
      action   — "APPROVED" | "REJECTED"
    Optional:
      note     — rejection reason (required when action == REJECTED)
    """

    ACTION_CHOICES = [("APPROVED", "Approved"), ("REJECTED", "Rejected")]

    request_id = serializers.UUIDField(
        error_messages={"required": "Leave request ID is required.", "invalid": "Invalid request ID format."}
    )
    action     = serializers.ChoiceField(
        choices=ACTION_CHOICES,
        error_messages={
            "required":      "Action is required.",
            "invalid_choice": "Action must be either 'APPROVED' or 'REJECTED'.",
        }
    )
    note       = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        default="",
    )

    def validate(self, attrs):
        action = attrs.get("action")
        note   = attrs.get("note", "").strip()

        # Rejection note is mandatory
        if action == "REJECTED" and not note:
            raise serializers.ValidationError(
                {"note": "A rejection reason is required when rejecting a leave request."}
            )

        attrs["note"] = note
        logger.debug(
            f"[Serializer] ApproveReject validated: "
            f"request_id={attrs['request_id']} action={action}"
        )
        return attrs


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF NOTIFICATION
# ─────────────────────────────────────────────────────────────────────────────

class StaffNotificationSerializer(serializers.Serializer):
    """Read-only serializer for staff notification items."""

    id            = serializers.UUIDField()
    ntype         = serializers.CharField(max_length=20)
    title         = serializers.CharField(max_length=120)
    message       = serializers.CharField(max_length=500)
    is_read       = serializers.BooleanField()
    created_at    = serializers.DateTimeField()
    student_name  = serializers.CharField(max_length=120, allow_null=True, default=None)
    leave_type    = serializers.CharField(max_length=80,  allow_null=True, default=None)


# ─────────────────────────────────────────────────────────────────────────────
#  FULL DASHBOARD SUMMARY
# ─────────────────────────────────────────────────────────────────────────────

class StaffDashboardSummarySerializer(serializers.Serializer):
    """
    Top-level serializer for GET /api/staff-dashboard/summary/

    Bundles:
      • Staff profile snippet
      • Card 1: per-leave-type counts
      • Card 2: per-student leave details
      • Pending requests list
      • Notification count
    """

    # Staff info
    staff_name         = serializers.CharField()
    employee_id        = serializers.CharField()
    role               = serializers.CharField()
    assigned_class     = serializers.CharField()
    academic_year      = serializers.CharField()

    # Summary totals
    total_students          = serializers.IntegerField()
    total_requests          = serializers.IntegerField()
    total_pending           = serializers.IntegerField()
    total_approved_today    = serializers.IntegerField()
    unread_notifications    = serializers.IntegerField()

    # Card 1
    leave_type_counts  = LeaveTypeCountSerializer(many=True)

    # Card 2
    student_leave_details = StudentLeaveDetailSerializer(many=True)

    # Pending requests (for action list)
    pending_requests   = LeaveRequestDetailSerializer(many=True)