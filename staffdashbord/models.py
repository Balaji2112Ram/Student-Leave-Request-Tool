from django.db import models

# Create your models here.
"""
Staff Dashboard — models.py
============================================================
Models:
  LeaveRequestSummary  — cached aggregation per staff (perf optimisation)
  StaffNotification    — per-staff notification records
  LeaveApprovalAction  — immutable log of every approve / reject action

All models use:
  ✓ UUID primary keys
  ✓ auto_now / auto_now_add timestamps
  ✓ db_table explicit names
  ✓ __str__ for Django admin readability
  ✓ clean() hooks for business-rule validation
"""

import uuid
import logging
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError

logger = logging.getLogger("staff_dashboard")


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF NOTIFICATION
# ─────────────────────────────────────────────────────────────────────────────

class StaffNotification(models.Model):
    """
    Individual notification delivered to a reporting staff member.
    Created whenever:
      • A student submits a new leave request
      • A previously submitted request is auto-escalated

    Marked read when the staff opens the notification panel.
    """

    NTYPE_CHOICES = [
        ("NEW_REQUEST",    "New Leave Request"),
        ("REMINDER",       "Pending Reminder"),
        ("SYSTEM",         "System Notice"),
        ("ESCALATION",     "Escalated Request"),
    ]

    id           = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    staff        = models.ForeignKey(
        "staff_auth.Staff",
        on_delete=models.CASCADE,
        related_name="staff_notifications",
    )
    leave_request = models.ForeignKey(
        "dashboard.LeaveRequest",          # cross-app FK (student's leave request)
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="staff_notifications",
    )
    ntype        = models.CharField(max_length=20, choices=NTYPE_CHOICES, default="NEW_REQUEST")
    title        = models.CharField(max_length=120)
    message      = models.TextField(max_length=500)
    is_read      = models.BooleanField(default=False)
    created_at   = models.DateTimeField(auto_now_add=True)
    read_at      = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "staff_notifications"
        ordering = ["-created_at"]
        verbose_name = "Staff Notification"

    def __str__(self):
        return f"[{self.ntype}] → {self.staff.employee_id}: {self.title}"

    def mark_read(self):
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=["is_read", "read_at"])
            logger.debug(f"[Notification] Marked read: {self.id}")


# ─────────────────────────────────────────────────────────────────────────────
#  LEAVE APPROVAL ACTION  (immutable audit log)
# ─────────────────────────────────────────────────────────────────────────────

class LeaveApprovalAction(models.Model):
    """
    Immutable record of every approve / reject action taken by a staff member.
    Never deleted — used for HR audit and student history.

    Triggers:
      • StaffDashboardView POST (approve / reject)
      • Serializer calls create() on this model
    """

    ACTION_CHOICES = [
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
    ]

    id             = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    leave_request  = models.ForeignKey(
        "dashboard.LeaveRequest",
        on_delete=models.PROTECT,          # never delete a request that has audit
        related_name="approval_actions",
    )
    acted_by       = models.ForeignKey(
        "staff_auth.Staff",
        on_delete=models.SET_NULL,
        null=True,
        related_name="approval_actions",
    )
    action         = models.CharField(max_length=10, choices=ACTION_CHOICES)
    note           = models.TextField(blank=True, help_text="Optional note / rejection reason")
    acted_at       = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table     = "leave_approval_actions"
        ordering     = ["-acted_at"]
        verbose_name = "Leave Approval Action"

    def __str__(self):
        return (
            f"{self.action} | "
            f"request={self.leave_request_id} | "
            f"by={self.acted_by.employee_id if self.acted_by else 'N/A'} | "
            f"{self.acted_at:%Y-%m-%d %H:%M}"
        )

    def clean(self):
        if self.leave_request.status not in ("PENDING",):
            raise ValidationError(
                "Can only act on PENDING leave requests. "
                f"Current status: {self.leave_request.status}"
            )