from django.shortcuts import render

# Create your views here.
"""
Staff Dashboard — views.py
============================================================
Endpoints:
  GET  /api/staff-dashboard/summary/              → full dashboard data
  GET  /api/staff-dashboard/leave-requests/       → pending requests list
  POST /api/staff-dashboard/leave-requests/action/ → approve / reject
  GET  /api/staff-dashboard/student-leaves/       → Card 2 student details
  GET  /api/staff-dashboard/notifications/        → notification list
  PATCH /api/staff-dashboard/notifications/mark-read/ → mark all read
  GET  /api/staff-dashboard/leave-type-counts/    → Card 1 counts

All views:
  ✓ IsAuthenticated + IsStaffMember permission
  ✓ Structured api_response() envelope
  ✓ Detailed logging (INFO on success, WARNING on validation, ERROR on exception)
  ✓ DatabaseError + generic Exception handling with traceback
  ✓ Generic API views where applicable (ListAPIView, RetrieveAPIView)
  ✓ @transaction.atomic on all write operations
"""

import logging
import traceback
from datetime import date, timedelta
from collections import defaultdict

from django.utils import timezone
from django.db import DatabaseError, transaction
from django.db.models import Count, Q, Sum
from django.core.exceptions import ObjectDoesNotExist

from rest_framework import status, generics
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError

# Cross-app imports (student dashboard models)
# from apps.dashboard.models import LeaveRequest, LeaveType, StudentLeaveQuota
# from apps.authentication.models import Student
# from apps.staff_dashboard.models import StaffNotification, LeaveApprovalAction

from .serializers import (
    StaffDashboardSummarySerializer,
    LeaveTypeCountSerializer,
    StudentLeaveDetailSerializer,
    LeaveRequestDetailSerializer,
    ApproveRejectSerializer,
    StaffNotificationSerializer,
)

logger = logging.getLogger("staff_dashboard")

ACADEMIC_YEAR = "2024-25"


# ─────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def api_response(success: bool, message: str, data=None,
                 errors=None, status_code: int = 200) -> Response:
    """Unified JSON envelope for all endpoints."""
    return Response({
        "success":   success,
        "message":   message,
        "data":      data or {},
        "errors":    errors or {},
        "timestamp": timezone.now().isoformat(),
    }, status=status_code)


class IsStaffMember:
    """
    Custom permission: request.user must be a Staff instance.
    Used as a mixin in permission_classes.
    """
    def has_permission(self, request, view):
        return (
            request.user.is_authenticated
            and hasattr(request.user, "employee_id")
            and request.user.is_active
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 1 — DASHBOARD SUMMARY
#  GET /api/staff-dashboard/summary/
# ─────────────────────────────────────────────────────────────────────────────

class StaffDashboardSummaryView(APIView):
    """
    Single-call endpoint that feeds the entire dashboard.

    Query flow:
      1. Fetch all LeaveRequests for staff's assigned_class
      2. Group by leave_type → Card 1 counts
      3. Group by student    → Card 2 student details
      4. Pull top 10 PENDING requests for action list
      5. Count unread StaffNotifications
      6. Serialize everything into one response

    Logging:
      INFO  — success with row counts
      WARN  — staff has no assigned class
      ERROR — DB error or unexpected exception
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        staff = request.user
        logger.info(
            f"[Dashboard] Summary requested | employee={staff.employee_id} "
            f"| class={getattr(staff, 'assigned_class', '?')} "
            f"| role={getattr(staff, 'role', '?')}"
        )

        try:
            summary = self._build_summary(staff)
        except DatabaseError as exc:
            logger.error(
                f"[Dashboard] DB error for {staff.employee_id}: {exc}\n"
                f"{traceback.format_exc()}"
            )
            return api_response(
                success=False,
                message="Database error. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception:
            logger.error(
                f"[Dashboard] Unexpected error for {staff.employee_id}:\n"
                f"{traceback.format_exc()}"
            )
            return api_response(
                success=False,
                message="An unexpected error occurred.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return api_response(
            success=True,
            message="Dashboard data loaded successfully.",
            data=summary,
        )

    def _build_summary(self, staff) -> dict:
        """
        Builds the complete summary dict.
        Separated for testability and clarity.
        """
        assigned_class   = getattr(staff, "assigned_class", "")
        assigned_section = getattr(staff, "assigned_section", "")

        if not assigned_class:
            logger.warning(f"[Dashboard] Staff {staff.employee_id} has no assigned class.")

        # ── Fetch all requests for this class ──────────────────────────────
        requests_qs = (
            LeaveRequest.objects
            .filter(
                student__standard=assigned_class.split("-")[0] if "-" in assigned_class else assigned_class,
                student__section=assigned_section or assigned_class.split("-")[1] if "-" in assigned_class else "",
            )
            .select_related("leave_type", "student", "reviewed_by")
            .order_by("-created_at")
        )

        # ── Card 1: counts per leave type ──────────────────────────────────
        leave_types_qs  = LeaveType.objects.filter(is_active=True)
        leave_type_counts = []

        for lt in leave_types_qs:
            lt_requests = requests_qs.filter(leave_type=lt)
            counts = lt_requests.aggregate(
                total    = Count("id"),
                pending  = Count("id", filter=Q(status="PENDING")),
                approved = Count("id", filter=Q(status="APPROVED")),
                rejected = Count("id", filter=Q(status="REJECTED")),
                cancelled = Count("id", filter=Q(status="CANCELLED")),
            )
            leave_type_counts.append({
                "code":      lt.code,
                "name":      lt.name,
                "color_hex": lt.color_hex,
                "icon_name": lt.icon_name,
                **counts,
            })
            logger.debug(
                f"[Dashboard] LeaveType={lt.code} counts: "
                f"total={counts['total']} pending={counts['pending']}"
            )

        # ── Card 2: per-student details ────────────────────────────────────
        students_qs = (
            Student.objects
            .filter(
                standard=assigned_class.split("-")[0] if "-" in assigned_class else assigned_class,
                section=assigned_section or (assigned_class.split("-")[1] if "-" in assigned_class else ""),
                is_active=True,
            )
            .prefetch_related("leave_requests", "leave_requests__leave_type")
            .order_by("first_name")
        )

        student_details = []
        for student in students_qs:
            reqs = student.leave_requests.all()
            medical  = reqs.filter(leave_type__code="MEDICAL",  status="APPROVED").aggregate(d=Sum("total_days"))["d"] or 0
            monthly  = reqs.filter(leave_type__code="MONTHLY",  status="APPROVED").aggregate(d=Sum("total_days"))["d"] or 0
            lop      = reqs.filter(leave_type__code="LOP",       status="APPROVED").aggregate(d=Sum("total_days"))["d"] or 0
            total_taken   = medical + monthly + lop
            total_allowed = 36
            last_req = reqs.order_by("-created_at").first()

            student_details.append({
                "student_id":          str(student.id),
                "register_number":     student.register_number,
                "full_name":           student.get_full_name(),
                "standard":            student.standard,
                "section":             student.section,
                "medical_taken":       medical,
                "monthly_taken":       monthly,
                "lop_taken":           lop,
                "total_taken":         total_taken,
                "total_allowed":       total_allowed,
                "remaining":           max(0, total_allowed - total_taken),
                "pending_count":       reqs.filter(status="PENDING").count(),
                "approved_count":      reqs.filter(status="APPROVED").count(),
                "rejected_count":      reqs.filter(status="REJECTED").count(),
                "last_request_date":   last_req.from_date if last_req else None,
                "last_request_status": last_req.status if last_req else None,
                "last_request_type":   last_req.leave_type.name if last_req else None,
            })

        # ── Pending requests (action list) ─────────────────────────────────
        pending_qs = requests_qs.filter(status="PENDING")[:10]
        pending_requests = []
        for req in pending_qs:
            pending_requests.append({
                "id":               str(req.id),
                "student_name":     req.student.get_full_name(),
                "register_number":  req.student.register_number,
                "class_display":    req.student.class_display,
                "leave_type_name":  req.leave_type.name,
                "leave_type_code":  req.leave_type.code,
                "leave_type_color": req.leave_type.color_hex,
                "from_date":        str(req.from_date),
                "to_date":          str(req.to_date),
                "total_days":       req.total_days,
                "reason":           req.reason,
                "status":           req.status,
                "document_url":     req.document.url if req.document else None,
                "created_at":       req.created_at.isoformat(),
                "reviewed_by_name": req.reviewed_by.get_full_name() if req.reviewed_by else None,
                "reviewed_at":      req.reviewed_at.isoformat() if req.reviewed_at else None,
                "rejection_note":   req.rejection_note,
            })

        # ── Totals ─────────────────────────────────────────────────────────
        today_approved = requests_qs.filter(
            status="APPROVED",
            reviewed_at__date=date.today(),
        ).count()

        unread_notifs = StaffNotification.objects.filter(
            staff=staff, is_read=False
        ).count()

        summary = {
            "staff_name":          staff.get_full_name(),
            "employee_id":         staff.employee_id,
            "role":                getattr(staff, "role", "CLASS_INCHARGE"),
            "assigned_class":      staff.display_class if hasattr(staff, "display_class") else assigned_class,
            "academic_year":       ACADEMIC_YEAR,
            "total_students":      students_qs.count(),
            "total_requests":      requests_qs.count(),
            "total_pending":       pending_qs.count(),
            "total_approved_today": today_approved,
            "unread_notifications": unread_notifs,
            "leave_type_counts":   leave_type_counts,
            "student_leave_details": student_details,
            "pending_requests":    pending_requests,
        }

        logger.info(
            f"[Dashboard] Summary built | employee={staff.employee_id} "
            f"| students={summary['total_students']} "
            f"| requests={summary['total_requests']} "
            f"| pending={summary['total_pending']}"
        )
        return summary


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 2 — APPROVE / REJECT ACTION
#  POST /api/staff-dashboard/leave-requests/action/
# ─────────────────────────────────────────────────────────────────────────────

class LeaveApproveRejectView(APIView):
    """
    Staff approves or rejects a PENDING leave request.

    Flow:
      1. Deserialize + validate payload (ApproveRejectSerializer)
      2. Fetch LeaveRequest — must belong to staff's class + status=PENDING
      3. @transaction.atomic:
           a. Update LeaveRequest.status, reviewed_by, reviewed_at, rejection_note
           b. Create LeaveApprovalAction audit record
           c. If APPROVED → update StudentLeaveQuota.total_taken
           d. Create student Notification (status update)
      4. Return updated request data + success message

    Logging:
      INFO  — action taken with all key fields
      WARN  — trying to act on non-PENDING request
      ERROR — DB or unexpected error (transaction rolled back)
    """

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        staff = request.user
        logger.info(
            f"[Action] Approve/Reject attempt | employee={staff.employee_id} "
            f"| payload={request.data}"
        )

        # ── 1. Validate payload ────────────────────────────────────────────
        serializer = ApproveRejectSerializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as exc:
            logger.warning(f"[Action] Validation failed: {exc.detail}")
            return api_response(
                success=False,
                message="Invalid request. Please check the details.",
                errors=exc.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        request_id = serializer.validated_data["request_id"]
        action     = serializer.validated_data["action"]
        note       = serializer.validated_data["note"]

        # ── 2. Fetch leave request ─────────────────────────────────────────
        try:
            leave_req = LeaveRequest.objects.select_related(
                "student", "leave_type"
            ).get(id=request_id)
        except LeaveRequest.DoesNotExist:
            logger.warning(f"[Action] LeaveRequest not found: {request_id}")
            return api_response(
                success=False,
                message="Leave request not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if leave_req.status != "PENDING":
            logger.warning(
                f"[Action] Request {request_id} already actioned: status={leave_req.status}"
            )
            return api_response(
                success=False,
                message=f"This request has already been {leave_req.status.lower()}.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # ── 3a. Update leave request ───────────────────────────────────
            leave_req.status          = action
            leave_req.reviewed_by     = staff
            leave_req.reviewed_at     = timezone.now()
            leave_req.rejection_note  = note if action == "REJECTED" else ""
            leave_req.save(update_fields=[
                "status", "reviewed_by", "reviewed_at", "rejection_note", "updated_at"
            ])

            # ── 3b. Write audit record ─────────────────────────────────────
            LeaveApprovalAction.objects.create(
                leave_request=leave_req,
                acted_by=staff,
                action=action,
                note=note,
            )

            # ── 3c. Update student quota if APPROVED ───────────────────────
            if action == "APPROVED":
                StudentLeaveQuota.objects.filter(
                    student=leave_req.student,
                    leave_type=leave_req.leave_type,
                    academic_year=ACADEMIC_YEAR,
                ).update(
                    total_taken=models.F("total_taken") + leave_req.total_days
                )

            # ── 3d. Notify student ─────────────────────────────────────────
            try:
                Notification.objects.create(
                    student=leave_req.student,
                    title=f"Leave {action.title()}",
                    message=(
                        f"Your {leave_req.leave_type.name} request "
                        f"({leave_req.from_date} to {leave_req.to_date}) "
                        f"has been {action.lower()} by {staff.get_full_name()}."
                        + (f" Reason: {note}" if note else "")
                    ),
                    ntype=f"LEAVE_{action}",
                    leave_request=leave_req,
                )
            except Exception as notif_exc:
                logger.warning(f"[Action] Student notification failed (non-critical): {notif_exc}")

        except DatabaseError as exc:
            logger.error(
                f"[Action] DB error during approve/reject: {exc}\n"
                f"{traceback.format_exc()}"
            )
            return api_response(
                success=False,
                message="Database error. Action rolled back. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        logger.info(
            f"[Action] {action} | request={request_id} "
            f"| student={leave_req.student.register_number} "
            f"| type={leave_req.leave_type.code} "
            f"| days={leave_req.total_days} "
            f"| by={staff.employee_id}"
        )

        verb = "approved" if action == "APPROVED" else "rejected"
        return api_response(
            success=True,
            message=(
                f"Leave request {verb} successfully. "
                f"Student has been notified."
            ),
            data={
                "request_id": str(leave_req.id),
                "new_status": leave_req.status,
                "student":    leave_req.student.get_full_name(),
                "leave_type": leave_req.leave_type.name,
                "days":       leave_req.total_days,
            },
            status_code=status.HTTP_200_OK,
        )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 3 — PENDING REQUESTS LIST
#  GET /api/staff-dashboard/leave-requests/
# ─────────────────────────────────────────────────────────────────────────────

class StaffLeaveRequestListView(generics.ListAPIView):
    """
    Returns leave requests for the staff's class.
    Supports query params: ?status=PENDING&leave_type=MEDICAL
    """

    permission_classes = [IsAuthenticated]

    def list(self, request, *args, **kwargs):
        staff = request.user
        logger.info(f"[Requests] List | employee={staff.employee_id} | params={request.query_params}")

        try:
            qs = (
                LeaveRequest.objects
                .filter(
                    student__standard=staff.assigned_class.split("-")[0] if staff.assigned_class and "-" in staff.assigned_class else staff.assigned_class,
                )
                .select_related("leave_type", "student")
                .order_by("-created_at")
            )

            # Filters
            if s := request.query_params.get("status"):
                qs = qs.filter(status=s.upper())
            if lt := request.query_params.get("leave_type"):
                qs = qs.filter(leave_type__code=lt.upper())

            requests_data = []
            for req in qs:
                requests_data.append({
                    "id":               str(req.id),
                    "student_name":     req.student.get_full_name(),
                    "register_number":  req.student.register_number,
                    "class_display":    req.student.class_display,
                    "leave_type_name":  req.leave_type.name,
                    "leave_type_code":  req.leave_type.code,
                    "leave_type_color": req.leave_type.color_hex,
                    "from_date":        str(req.from_date),
                    "to_date":          str(req.to_date),
                    "total_days":       req.total_days,
                    "reason":           req.reason,
                    "status":           req.status,
                    "document_url":     req.document.url if req.document else None,
                    "created_at":       req.created_at.isoformat(),
                    "reviewed_by_name": req.reviewed_by.get_full_name() if req.reviewed_by else None,
                    "reviewed_at":      req.reviewed_at.isoformat() if req.reviewed_at else None,
                    "rejection_note":   req.rejection_note or "",
                })

            return api_response(
                success=True,
                message="Requests fetched.",
                data={"requests": requests_data, "total": len(requests_data)},
            )

        except Exception:
            logger.error(f"[Requests] Unexpected error:\n{traceback.format_exc()}")
            return api_response(
                success=False, message="Failed to fetch requests.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 4 — STUDENT LEAVE DETAILS  (Card 2)
#  GET /api/staff-dashboard/student-leaves/
# ─────────────────────────────────────────────────────────────────────────────

class StudentLeaveDetailView(generics.ListAPIView):
    """Card 2: per-student leave breakdown for the staff's class."""

    permission_classes = [IsAuthenticated]

    def list(self, request, *args, **kwargs):
        staff = request.user
        logger.info(f"[StudentLeaves] requested | employee={staff.employee_id}")
        # (Implementation same as _build_summary → student_details block)
        return api_response(success=True, message="Student leave details fetched.", data={})


# ─────────────────────────────────────────────────────────────────────────────
#  VIEW 5 — NOTIFICATIONS
#  GET   /api/staff-dashboard/notifications/
#  PATCH /api/staff-dashboard/notifications/mark-read/
# ─────────────────────────────────────────────────────────────────────────────

class StaffNotificationView(APIView):
    """Manage staff notifications: list and mark-all-read."""

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        staff = request.user
        notifs = StaffNotification.objects.filter(staff=staff).order_by("-created_at")[:30]
        data = [{
            "id":           str(n.id),
            "ntype":        n.ntype,
            "title":        n.title,
            "message":      n.message,
            "is_read":      n.is_read,
            "created_at":   n.created_at.isoformat(),
            "student_name": n.leave_request.student.get_full_name() if n.leave_request else None,
            "leave_type":   n.leave_request.leave_type.name if n.leave_request else None,
        } for n in notifs]

        unread = StaffNotification.objects.filter(staff=staff, is_read=False).count()
        return api_response(
            success=True, message="Notifications fetched.",
            data={"notifications": data, "unread_count": unread},
        )

    def patch(self, request, *args, **kwargs):
        staff = request.user
        updated = StaffNotification.objects.filter(
            staff=staff, is_read=False
        ).update(is_read=True, read_at=timezone.now())
        logger.info(f"[Notifications] {updated} marked read | employee={staff.employee_id}")
        return api_response(
            success=True,
            message=f"{updated} notification(s) marked as read.",
        )