from django.db import models

# Create your models here.
"""
Staff Login System — models.py
=====================================
Custom Staff user model with:
  - Role-based access (Class Incharge / HOD / Admin)
  - Employee ID as login username
  - Assigned class tracking
  - Login audit log (IP, user agent, timestamp, status)
  - Account lockout after N failed attempts
"""

import uuid
import logging
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.utils import timezone
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError

logger = logging.getLogger("staff_auth")


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF MANAGER
# ─────────────────────────────────────────────────────────────────────────────

class StaffManager(BaseUserManager):
    """Custom manager — uses employee_id as the unique login identifier."""

    def create_user(self, employee_id: str, email: str, password=None, **extra_fields):
        if not employee_id:
            raise ValueError("Employee ID is required.")
        if not email:
            raise ValueError("Email address is required.")

        email = self.normalize_email(email)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("is_staff_member", True)

        staff = self.model(
            employee_id=employee_id.strip().upper(),
            email=email,
            **extra_fields,
        )
        staff.set_password(password)
        staff.save(using=self._db)
        logger.info(f"[StaffManager] New staff created: {employee_id}")
        return staff

    def create_superuser(self, employee_id: str, email: str, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", "ADMIN")
        return self.create_user(employee_id, email, password, **extra_fields)


# ─────────────────────────────────────────────────────────────────────────────
#  DEPARTMENT  (lookup table)
# ─────────────────────────────────────────────────────────────────────────────

class Department(models.Model):
    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, unique=True)

    class Meta:
        db_table = "departments"
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} – {self.name}"


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF  (Custom AbstractBaseUser)
# ─────────────────────────────────────────────────────────────────────────────

class Staff(AbstractBaseUser, PermissionsMixin):
    """
    Reporting Staff / Class Incharge user model.

    Authentication: employee_id + password  →  JWT tokens
    Roles:
      CLASS_INCHARGE  – can approve/reject leaves for assigned class
      HOD             – can view department-wide leave stats
      ADMIN           – full access
    """

    ROLE_CHOICES = [
        ("CLASS_INCHARGE", "Class Incharge"),
        ("HOD",            "Head of Department"),
        ("ADMIN",          "Administrator"),
    ]

    DESIGNATION_CHOICES = [
        ("TEACHER",         "Teacher"),
        ("SENIOR_TEACHER",  "Senior Teacher"),
        ("HOD",             "Head of Department"),
        ("PRINCIPAL",       "Principal"),
        ("VICE_PRINCIPAL",  "Vice Principal"),
    ]

    # ── Primary fields ────────────────────────────────────────────────────────
    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee_id = models.CharField(
        max_length=20,
        unique=True,
        validators=[RegexValidator(r"^[A-Za-z0-9\-]+$", "Employee ID: letters, numbers, hyphens only.")],
        help_text="Unique staff employee ID used for login.",
    )
    email       = models.EmailField(unique=True)

    # ── Personal info ─────────────────────────────────────────────────────────
    first_name  = models.CharField(max_length=60)
    last_name   = models.CharField(max_length=60)
    phone       = models.CharField(
        max_length=10,
        validators=[RegexValidator(r"^\d{10}$", "Phone must be exactly 10 digits.")],
        blank=True,
    )
    profile_photo = models.ImageField(upload_to="staff/photos/", blank=True, null=True)

    # ── Role & assignment ─────────────────────────────────────────────────────
    role            = models.CharField(max_length=20, choices=ROLE_CHOICES, default="CLASS_INCHARGE")
    designation     = models.CharField(max_length=20, choices=DESIGNATION_CHOICES, default="TEACHER")
    department      = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="staff_members",
    )
    subject         = models.CharField(max_length=100, blank=True)

    # Class assignment — e.g. "10-A", "9-B"
    assigned_class  = models.CharField(max_length=10, blank=True, help_text="e.g. 10-A")
    assigned_section = models.CharField(max_length=5, blank=True)

    # ── Auth & security ───────────────────────────────────────────────────────
    is_active         = models.BooleanField(default=True)
    is_staff          = models.BooleanField(default=False)          # Django admin access
    is_staff_member   = models.BooleanField(default=True)           # Is a school staff
    is_account_locked = models.BooleanField(default=False)
    failed_attempts   = models.PositiveSmallIntegerField(default=0)
    locked_at         = models.DateTimeField(null=True, blank=True)
    last_login_ip     = models.GenericIPAddressField(null=True, blank=True)
    date_joined       = models.DateTimeField(default=timezone.now)

    objects = StaffManager()

    USERNAME_FIELD  = "employee_id"
    REQUIRED_FIELDS = ["email", "first_name", "last_name"]

    class Meta:
        db_table     = "staff"
        verbose_name = "Staff"
        ordering     = ["first_name", "last_name"]

    def __str__(self):
        return f"{self.employee_id} – {self.get_full_name()} ({self.get_role_display()})"

    # ── Helpers ───────────────────────────────────────────────────────────────

    def get_full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def display_class(self) -> str:
        if self.assigned_class and self.assigned_section:
            return f"Class {self.assigned_class} – Section {self.assigned_section}"
        return self.assigned_class or "—"

    def increment_failed_attempts(self) -> None:
        """Increment failed login counter; lock after 5 consecutive failures."""
        self.failed_attempts += 1
        if self.failed_attempts >= 5:
            self.is_account_locked = True
            self.locked_at = timezone.now()
            logger.warning(
                f"[Security] Staff account LOCKED after 5 failures: {self.employee_id}"
            )
        self.save(update_fields=["failed_attempts", "is_account_locked", "locked_at"])

    def reset_failed_attempts(self) -> None:
        """Reset counter on successful login."""
        if self.failed_attempts > 0 or self.is_account_locked:
            self.failed_attempts   = 0
            self.is_account_locked = False
            self.locked_at         = None
            self.save(update_fields=["failed_attempts", "is_account_locked", "locked_at"])

    def unlock_account(self) -> None:
        """Manual unlock by admin."""
        self.reset_failed_attempts()
        logger.info(f"[Admin] Account unlocked: {self.employee_id}")

    def clean(self):
        if self.phone and not self.phone.isdigit():
            raise ValidationError({"phone": "Phone number must contain only digits."})


# ─────────────────────────────────────────────────────────────────────────────
#  STAFF LOGIN AUDIT LOG
# ─────────────────────────────────────────────────────────────────────────────

class StaffLoginAuditLog(models.Model):
    """
    Immutable audit record for every login attempt.
    Used for:
      - Security review
      - Detecting brute-force
      - Compliance / HR audit trail
    """

    STATUS_CHOICES = [
        ("SUCCESS",  "Login Successful"),
        ("FAILED",   "Login Failed"),
        ("LOCKED",   "Account Locked"),
        ("LOGOUT",   "Logged Out"),
        ("UNLOCKED", "Account Unlocked"),
    ]

    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    staff         = models.ForeignKey(
        Staff,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name="login_audit_logs",
    )
    employee_id   = models.CharField(max_length=20, db_index=True)
    ip_address    = models.GenericIPAddressField(null=True, blank=True)
    user_agent    = models.TextField(blank=True)
    status        = models.CharField(max_length=10, choices=STATUS_CHOICES)
    failure_reason = models.CharField(max_length=255, blank=True)
    session_token  = models.CharField(max_length=64, blank=True, help_text="Partial JWT jti for tracing")
    timestamp     = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "staff_login_audit_logs"
        ordering = ["-timestamp"]
        verbose_name = "Staff Login Audit Log"

    def __str__(self):
        return f"[{self.status}] {self.employee_id} @ {self.timestamp:%Y-%m-%d %H:%M:%S}"

