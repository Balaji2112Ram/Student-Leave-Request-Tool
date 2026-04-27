from django.shortcuts import render

# Create your views here.
"""
Student Dashboard - API Views
All dashboard endpoints: summary, leave types, create request, notifications
"""

import logging
import traceback
from django.utils import timezone
from django.db import DatabaseError, transaction
from django.core.exceptions import ObjectDoesNotExist
from rest_framework import status, generics
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.exceptions import ValidationError

from .models import LeaveType, StudentLeaveQuota, LeaveRequest, Notification
from .serializers import (
    LeaveTypeSerializer,
    StudentLeaveQuotaSerializer,
    LeaveRequestListSerializer,
    LeaveRequestCreateSerializer,
    NotificationSerializer,
)

logger = logging.getLogger(__name__)

ACADEMIC_YEAR = "2024-25"


# ──────────────────────────────────────────────────────────────
#  HELPER: unified response format (same as auth app)
# ──────────────────────────────────────────────────────────────

def api_response(success, message, data=None, errors=None, status_code=200):
    return Response(
        {
            "success":   success,
            "message":   message,
            "data":      data or {},
            "errors":    errors or {},
            "timestamp": timezone.now().isoformat(),
        },
        status=status_code,
    )


# ──────────────────────────────────────────────────────────────
#  VIEW 1: Dashboard Summary
#  GET /api/dashboard/summary/
# ──────────────────────────────────────────────────────────────

class DashboardSummaryView(generics.GenericAPIView):
    """
    Returns everything the student dashboard needs in a single call:
      • student profile snippet
      • leave quota per type (taken / remaining / %)
      • last 5 leave requests
      • unread notification count
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        student = request.user
        logger.info(f"Dashboard summary requested | student={student.register_number}")

        try:
            # ── Leave quotas ────────────────────────────────────
            quotas = StudentLeaveQuota.objects.filter(
                student=student,
                academic_year=ACADEMIC_YEAR,
            ).select_related("leave_type").order_by("leave_type__name")

            quota_data = StudentLeaveQuotaSerializer(quotas, many=True).data

            # ── Totals ──────────────────────────────────────────
            total_taken   = sum(q.total_taken   for q in quotas)
            total_allowed = sum(q.total_allowed for q in quotas)

            # ── Recent requests (last 5) ────────────────────────
            recent = LeaveRequest.objects.filter(
                student=student
            ).select_related("leave_type").order_by("-created_at")[:5]

            recent_data = LeaveRequestListSerializer(recent, many=True).data

            # ── Unread notifications ────────────────────────────
            unread_count = Notification.objects.filter(
                student=student, is_read=False
            ).count()

            # ── Leave type cards ────────────────────────────────
            leave_types = LeaveType.objects.filter(is_active=True).order_by("name")
            leave_type_data = LeaveTypeSerializer(leave_types, many=True).data

            summary = {
                "student_name":          student.get_full_name(),
                "register_number":       student.register_number,
                "class_display":         student.class_display,
                "academic_year":         ACADEMIC_YEAR,
                "total_leaves_taken":    total_taken,
                "total_leaves_allowed":  total_allowed,
                "unread_notifications":  unread_count,
                "quotas":                quota_data,
                "leave_types":           leave_type_data,
                "recent_requests":       recent_data,
            }

            logger.debug(
                f"Dashboard data built | student={student.register_number} | "
                f"quotas={len(quota_data)} | recent={len(recent_data)} | "
                f"unread={unread_count}"
            )

            return api_response(
                success=True,
                message="Dashboard data loaded successfully.",
                data=summary,
            )

        except DatabaseError as e:
            logger.error(f"DB error in DashboardSummaryView: {e}\n{traceback.format_exc()}")
            return api_response(
                success=False,
                message="Unable to load dashboard. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        except Exception as e:
            logger.error(f"Unexpected error in DashboardSummaryView: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="An unexpected error occurred.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ──────────────────────────────────────────────────────────────
#  VIEW 2: Leave Types List
#  GET /api/dashboard/leave-types/
# ──────────────────────────────────────────────────────────────

class LeaveTypeListView(generics.g):
    """Returns all active leave types (Medical, Monthly, LOP)."""

    permission_classes  = [IsAuthenticated]
    serializer_class    = LeaveTypeSerializer
    queryset            = LeaveType.objects.filter(is_active=True).order_by("name")

    def list(self, request, *args, **kwargs):
        logger.info(f"LeaveTypes list | student={request.user.register_number}")
        try:
            queryset = self.get_queryset()
            data = LeaveTypeSerializer(queryset, many=True).data
            return api_response(
                success=True,
                message="Leave types fetched.",
                data={"leave_types": data, "count": len(data)},
            )
        except Exception as e:
            logger.error(f"LeaveTypeListView error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="Failed to fetch leave types.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ──────────────────────────────────────────────────────────────
#  VIEW 3: Student Leave Quotas
#  GET /api/dashboard/my-quota/
# ──────────────────────────────────────────────────────────────

class MyLeaveQuotaView(APIView):
    """Returns the current student's quota for each leave type."""

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        student = request.user
        logger.info(f"Quota fetch | student={student.register_number}")

        try:
            quotas = StudentLeaveQuota.objects.filter(
                student=student,
                academic_year=ACADEMIC_YEAR,
            ).select_related("leave_type")

            data = StudentLeaveQuotaSerializer(quotas, many=True).data
            return api_response(
                success=True,
                message="Leave quota fetched.",
                data={"quotas": data, "academic_year": ACADEMIC_YEAR},
            )

        except Exception as e:
            logger.error(f"MyLeaveQuotaView error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="Failed to fetch quota.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ──────────────────────────────────────────────────────────────
#  VIEW 4: Leave Request — Create + List
#  GET  /api/dashboard/leave-requests/    → my requests
#  POST /api/dashboard/leave-requests/    → raise new request
# ──────────────────────────────────────────────────────────────

class LeaveRequestView(APIView):
    """
    GET  → list student's own requests (filterable by status/type)
    POST → submit a new leave request
    """

    permission_classes = [IsAuthenticated]
    parser_classes     = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, *args, **kwargs):
        student = request.user
        logger.info(f"LeaveRequest list | student={student.register_number}")

        try:
            qs = LeaveRequest.objects.filter(
                student=student
            ).select_related("leave_type").order_by("-created_at")

            # Optional filters from query params
            status_filter = request.query_params.get("status")
            type_filter   = request.query_params.get("leave_type")

            if status_filter:
                qs = qs.filter(status=status_filter.upper())
            if type_filter:
                qs = qs.filter(leave_type__code=type_filter.upper())

            data = LeaveRequestListSerializer(qs, many=True).data
            return api_response(
                success=True,
                message="Leave requests fetched.",
                data={"requests": data, "total": len(data)},
            )

        except Exception as e:
            logger.error(f"LeaveRequestView GET error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="Failed to fetch leave requests.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        student = request.user
        logger.info(
            f"LeaveRequest create attempt | student={student.register_number} "
            f"| payload={request.data}"
        )

        serializer = LeaveRequestCreateSerializer(
            data=request.data,
            context={"request": request}
        )

        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as e:
            logger.warning(
                f"LeaveRequest validation failed | student={student.register_number} | "
                f"errors={e.detail}"
            )
            return api_response(
                success=False,
                message="Please fix the errors below.",
                errors=e.detail,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            logger.error(f"Unexpected validation error: {traceback.format_exc()}")
            return api_response(
                success=False,
                message="An unexpected error occurred during validation.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            leave_request = serializer.save()
        except DatabaseError as e:
            logger.error(f"DB error saving LeaveRequest: {e}")
            return api_response(
                success=False,
                message="Failed to save leave request. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # ── Create notification for student (submitted confirmation) ──
        try:
            Notification.objects.create(
                student=student,
                title="Leave Request Submitted",
                message=(
                    f"Your {leave_request.leave_type.name} request for "
                    f"{leave_request.total_days} day(s) "
                    f"({leave_request.from_date} to {leave_request.to_date}) "
                    f"has been submitted and is pending approval."
                ),
                ntype="LEAVE_PENDING",
                leave_request=leave_request,
            )
        except Exception as e:
            logger.warning(f"Notification creation failed (non-critical): {e}")

        response_data = LeaveRequestListSerializer(leave_request).data
        logger.info(
            f"LeaveRequest created SUCCESS | id={leave_request.id} | "
            f"student={student.register_number} | type={leave_request.leave_type.code} | "
            f"days={leave_request.total_days}"
        )

        return api_response(
            success=True,
            message=(
                f"Your {leave_request.leave_type.name} request has been submitted! "
                f"Your class teacher will review it shortly."
            ),
            data=response_data,
            status_code=status.HTTP_201_CREATED,
        )


# ──────────────────────────────────────────────────────────────
#  VIEW 5: Cancel Leave Request
#  DELETE /api/dashboard/leave-requests/<id>/cancel/
# ──────────────────────────────────────────────────────────────

class CancelLeaveRequestView(APIView):
    """Student cancels their own PENDING leave request."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk, *args, **kwargs):
        student = request.user
        logger.info(f"Cancel request | student={student.register_number} | request_id={pk}")

        try:
            leave_req = LeaveRequest.objects.get(
                id=pk, student=student
            )
        except LeaveRequest.DoesNotExist:
            logger.warning(f"Cancel: request {pk} not found for student {student.register_number}")
            return api_response(
                success=False,
                message="Leave request not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if leave_req.status != "PENDING":
            return api_response(
                success=False,
                message=f"Only pending requests can be cancelled. Current status: {leave_req.status}.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        leave_req.status = "CANCELLED"
        leave_req.save(update_fields=["status", "updated_at"])
        logger.info(f"Request {pk} cancelled by student {student.register_number}")

        return api_response(
            success=True,
            message="Leave request cancelled successfully.",
        )


# ──────────────────────────────────────────────────────────────
#  VIEW 6: Notifications
#  GET   /api/dashboard/notifications/
#  PATCH /api/dashboard/notifications/mark-read/
# ──────────────────────────────────────────────────────────────

class NotificationListView(APIView):
    """Returns student notifications, newest first."""

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        student = request.user
        notifs = Notification.objects.filter(student=student).order_by("-created_at")[:20]
        data = NotificationSerializer(notifs, many=True).data
        unread = Notification.objects.filter(student=student, is_read=False).count()

        return api_response(
            success=True,
            message="Notifications fetched.",
            data={"notifications": data, "unread_count": unread},
        )

    def patch(self, request, *args, **kwargs):
        """Mark all notifications as read."""
        student = request.user
        updated = Notification.objects.filter(student=student, is_read=False).update(is_read=True)
        logger.info(f"Marked {updated} notifications read | student={student.register_number}")
        return api_response(
            success=True,
            message=f"{updated} notification(s) marked as read.",
        )

