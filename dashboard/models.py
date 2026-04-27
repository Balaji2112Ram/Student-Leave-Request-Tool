from django.db import models

# Create your models here.
"""
Student Dashboard - Models
Leave quota, leave requests, notifications
"""

import uuid
import logging
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
#  LEAVE TYPE CONFIGURATION
# ──────────────────────────────────────────────────────────────

class LeaveType(models.Model):
    """
    Master table for leave categories.
    Admin configures: Medical Leave, Monthly Leave, LOP Leave
    """

    LEAVE_CODES = [
        ("MEDICAL",  "Medical Leave"),
        ("MONTHLY",  "Monthly Leave"),
        ("LOP",      "Loss of Pay Leave"),
    ]

    COLOR_MAP = [
        ("#e05260", "Red"),
        ("#1e6bbf", "Blue"),
        ("#f0a500", "Amber"),
        ("#4caf8a", "Green"),
    ]

    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code        = models.CharField(max_length=20, unique=True, choices=LEAVE_CODES)
    name        = models.CharField(max_length=80)
    description = models.TextField(blank=True)
    max_days    = models.PositiveSmallIntegerField(
        default=12,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Maximum allowed days per academic year"
    )
    icon_name   = models.CharField(max_length=40, default="calendar", help_text="Frontend icon key")
    color_hex   = models.CharField(max_length=7, default="#1e6bbf")
    is_active   = models.BooleanField(default=True)
    requires_document = models.BooleanField(default=False, help_text="Does this need a supporting doc?")
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        db_table     = "leave_types"
        ordering     = ["name"]
        verbose_name = "Leave Type"

    def __str__(self):
        return f"{self.code} – {self.name} (max {self.max_days} days)"


# ──────────────────────────────────────────────────────────────
#  STUDENT LEAVE QUOTA  (per academic year)
# ──────────────────────────────────────────────────────────────

class StudentLeaveQuota(models.Model):
    """
    Tracks how many leaves each student has used / remaining
    for each leave type in a given academic year.
    """

    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student       = models.ForeignKey(
        "authentication.Student",
        on_delete=models.CASCADE,
        related_name="leave_quotas"
    )
    leave_type    = models.ForeignKey(LeaveType, on_delete=models.CASCADE, related_name="quotas")
    academic_year = models.CharField(max_length=10, default="2024-25", help_text="e.g. 2024-25")
    total_allowed = models.PositiveSmallIntegerField(default=12)
    total_taken   = models.PositiveSmallIntegerField(default=0)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        db_table        = "student_leave_quotas"
        unique_together = ("student", "leave_type", "academic_year")
        verbose_name    = "Student Leave Quota"

    def __str__(self):
        return (
            f"{self.student.register_number} | "
            f"{self.leave_type.code} | "
            f"{self.total_taken}/{self.total_allowed} days"
        )

    @property
    def remaining(self):
        return max(0, self.total_allowed - self.total_taken)

    @property
    def usage_percent(self):
        if self.total_allowed == 0:
            return 0
        return round((self.total_taken / self.total_allowed) * 100, 1)

    def clean(self):
        if self.total_taken > self.total_allowed:
            raise ValidationError("Total taken cannot exceed total allowed leaves.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


# ──────────────────────────────────────────────────────────────
#  LEAVE REQUEST
# ──────────────────────────────────────────────────────────────

class LeaveRequest(models.Model):
    """
    Individual leave request raised by a student.
    Goes through: PENDING → APPROVED / REJECTED
    """

    STATUS_CHOICES = [
        ("PENDING",  "Pending"),
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
        ("CANCELLED","Cancelled"),
    ]

    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student     = models.ForeignKey(
        "authentication.Student",
        on_delete=models.CASCADE,
        related_name="leave_requests"
    )
    leave_type  = models.ForeignKey(LeaveType, on_delete=models.PROTECT, related_name="requests")
    from_date   = models.DateField()
    to_date     = models.DateField()
    reason      = models.TextField(max_length=500)
    status      = models.CharField(max_length=10, choices=STATUS_CHOICES, default="PENDING")
    document    = models.FileField(upload_to="leave_documents/", blank=True, null=True)

    # Staff action
    reviewed_by     = models.ForeignKey(
        "authentication.Staff",
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="reviewed_requests"
    )
    reviewed_at     = models.DateTimeField(null=True, blank=True)
    rejection_note  = models.TextField(blank=True)

    # Timestamps
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "leave_requests"
        ordering = ["-created_at"]
        verbose_name = "Leave Request"

    def __str__(self):
        return (
            f"{self.student.register_number} | "
            f"{self.leave_type.code} | "
            f"{self.from_date} → {self.to_date} | {self.status}"
        )

    @property
    def total_days(self):
        delta = (self.to_date - self.from_date).days + 1
        return max(1, delta)

    def clean(self):
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValidationError({"to_date": "End date must be after start date."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        logger.debug(f"LeaveRequest saved: {self.id} | status={self.status}")


# ──────────────────────────────────────────────────────────────
#  NOTIFICATION
# ──────────────────────────────────────────────────────────────

class Notification(models.Model):
    """
    In-app notifications for students (status updates etc.)
    """

    TYPE_CHOICES = [
        ("LEAVE_APPROVED", "Leave Approved"),
        ("LEAVE_REJECTED", "Leave Rejected"),
        ("LEAVE_PENDING",  "Leave Submitted"),
        ("GENERAL",        "General"),
    ]

    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student     = models.ForeignKey(
        "authentication.Student",
        on_delete=models.CASCADE,
        related_name="notifications"
    )
    title       = models.CharField(max_length=120)
    message     = models.TextField(max_length=500)
    ntype       = models.CharField(max_length=20, choices=TYPE_CHOICES, default="GENERAL")
    is_read     = models.BooleanField(default=False)
    leave_request = models.ForeignKey(
        LeaveRequest, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="notifications"
    )
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notifications"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.ntype}] → {self.student.register_number}: {self.title}"
