from django.db import models

# Create your models here.


"""
Student Leave Management System - Models
Django ORM models for Student authentication and profile
"""

import uuid
import logging
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.utils import timezone
from django.core.validators import RegexValidator
from authentication.models import Student

logger = logging.getLogger(__name__)


class StudentManager(BaseUserManager):
    """Custom manager for Student user model"""

    def create_user(self, register_number, email, password=None, **extra_fields):
        """Create and return a regular student user"""
        if not register_number:
            raise ValueError("Register number is required")
        if not email:
            raise ValueError("Email address is required")

        email = self.normalize_email(email)
        extra_fields.setdefault("is_active", True)

        student = self.model(
            register_number=register_number,
            email=email,
            **extra_fields
        )
        student.set_password(password)
        student.save(using=self._db)

        logger.info(f"New student account created: {register_number}")
        return student

    def create_superuser(self, register_number, email, password=None, **extra_fields):
        """Create superuser (admin)"""
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(register_number, email, password, **extra_fields)


class Students(models.Model):
    """
    Custom Student User Model
    Uses register_number as the unique identifier for authentication
    """

    SECTION_CHOICES = [
        ("A", "Section A"),
        ("B", "Section B"),
        ("C", "Section C"),
        ("D", "Section D"),
    ]

    STANDARD_CHOICES = [
        ("6", "6th Standard"),
        ("7", "7th Standard"),
        ("8", "8th Standard"),
        ("9", "9th Standard"),
        ("10", "10th Standard"),
        ("11", "11th Standard"),
        ("12", "12th Standard"),
    ]

    # Primary fields
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    register_number = models.CharField(
        max_length=20,
        unique=True,
        validators=[RegexValidator(r"^\d{6,20}$", "Register number must be 6-20 digits")],
        help_text="Unique student register number"
    )
    email = models.EmailField(unique=True, help_text="School email address")

    # Personal info
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    phone_number = models.CharField(
        max_length=10,
        validators=[RegexValidator(r"^\d{10}$", "Phone must be 10 digits")],
        blank=True, null=True
    )

    # Academic info
    standard = models.CharField(max_length=5, choices=STANDARD_CHOICES)
    section = models.CharField(max_length=2, choices=SECTION_CHOICES)
    department = models.CharField(max_length=100, blank=True)

    # Profile
    profile_photo = models.ImageField(upload_to="students/photos/", blank=True, null=True)
    date_of_birth = models.DateField(blank=True, null=True)

    # Auth fields
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)
    last_login_ip = models.GenericIPAddressField(blank=True, null=True)

    # Relations
    class_incharge = models.ForeignKey(
    Student,
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name="students"
)

    objects = StudentManager()

    USERNAME_FIELD = "register_number"
    REQUIRED_FIELDS = ["email", "first_name", "last_name"]

    class Meta:
        db_table = "students"
        verbose_name = "Student"
        verbose_name_plural = "Students"
        ordering = ["standard", "section", "first_name"]

    def __str__(self):
        return f"{self.register_number} - {self.get_full_name()}"

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def class_display(self):
        return f"Std {self.standard} - Sec {self.section}"


class Staff(models.Model):
    """Staff / Class Incharge model"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee_id = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=10)
    subject = models.CharField(max_length=100)
    assigned_class = models.CharField(max_length=10)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "staff"
        verbose_name = "Staff"

    def __str__(self):
        return f"{self.employee_id} - {self.name}"


class LoginAuditLog(models.Model):
    """Track all login attempts for security auditing"""

    STATUS_CHOICES = [
        ("SUCCESS", "Login Successful"),
        ("FAILED", "Login Failed"),
        ("BLOCKED", "Account Blocked"),
        ("LOGOUT", "Logged Out"),
    ]

    student = models.ForeignKey(
        Students, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="login_logs"
    )
    register_number = models.CharField(max_length=20)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    failure_reason = models.CharField(max_length=200, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "login_audit_logs"
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.register_number} - {self.status} at {self.timestamp}"

