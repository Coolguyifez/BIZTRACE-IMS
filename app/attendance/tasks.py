
from datetime import datetime, timedelta

from flask import current_app

from app.extensions import db

from app.models import (
    AttendanceSettings,
    AttendanceRecord,
    AttendanceEvent,
    StaffAttendanceProfile,
    StaffShiftAssignment,
    CompanyMembership,
)

from .routes import (
    get_company_now,
    make_datetime_aware,
)


# ============================================================
# SHIFT CUTOFF
# ============================================================

def get_shift_cutoff(shift, attendance_date, company):
    """
    Calculate the local shift-end cutoff, including grace minutes.

    Supports overnight shifts.

    Example:
        Start: 10:00 PM
        End:    6:00 AM
        Grace: 15 minutes

        Cutoff: 6:15 AM the following day.
    """

    cutoff_date = attendance_date

    # An end time earlier than or equal to the start time
    # means the shift ends on the following day.
    if shift.end_time <= shift.start_time:
        cutoff_date += timedelta(days=1)

    cutoff = datetime.combine(
        cutoff_date,
        shift.end_time,
    )

    cutoff += timedelta(
        minutes=max(0, shift.grace_minutes or 0)
    )

    return make_datetime_aware(
        cutoff,
        company,
    )


# ============================================================
# WORKING DAY VALIDATION
# ============================================================

def is_shift_working_day(shift, attendance_date):
    """
    Monday = 0 ... Sunday = 6.
    """

    working_days = shift.working_days or []

    return attendance_date.weekday() in working_days


# ============================================================
# EMPLOYEE ELIGIBILITY
# ============================================================

def is_employee_attendance_eligible(
    company_id,
    user_id,
):
    """
    An employee must have:

    1. An enabled attendance profile.
    2. An active company membership.
    """

    profile = StaffAttendanceProfile.query.filter_by(
        company_id=company_id,
        user_id=user_id,
        is_enabled=True,
    ).first()

    if profile is None:
        return False

    membership = CompanyMembership.query.filter_by(
        company_id=company_id,
        user_id=user_id,
        status="active",
    ).first()

    return membership is not None


# ============================================================
# PENDING ABSENCE DETECTION
# ============================================================

def get_pending_absence_candidates(
    company,
    now=None,
):
    """
    Identify employees who:

    - Have an active attendance profile.
    - Have an active company membership.
    - Have an active shift assignment for today.
    - Are scheduled to work today.
    - Have passed their shift-end cutoff.
    - Have no attendance record for today.

    IMPORTANT:
    This function does NOT mark employees absent.

    It only returns candidates for an authorized attendance
    officer to review and confirm.
    """

    if now is None:
        now = get_company_now(company)

    attendance_date = now.date()

    candidates = []

    assignments = StaffShiftAssignment.query.filter_by(
        company_id=company.id,
    ).filter(
        StaffShiftAssignment.effective_from <= attendance_date,
        db.or_(
            StaffShiftAssignment.effective_until.is_(None),
            StaffShiftAssignment.effective_until >= attendance_date,
        ),
    ).all()

    for assignment in assignments:

        shift = assignment.shift

        if shift is None or not shift.is_active:
            continue

        if not is_shift_working_day(
            shift,
            attendance_date,
        ):
            continue

        if not is_employee_attendance_eligible(
            company.id,
            assignment.user_id,
        ):
            continue

        cutoff = get_shift_cutoff(
            shift,
            attendance_date,
            company,
        )

        if now < cutoff:
            continue

        existing_record = AttendanceRecord.query.filter_by(
            company_id=company.id,
            user_id=assignment.user_id,
            attendance_date=attendance_date,
        ).first()

        if existing_record is not None:
            continue

        candidates.append({
            "company_id": company.id,
            "user_id": assignment.user_id,
            "employee": assignment.user,
            "employee_id": assignment.user_id,
            "assignment_id": assignment.id,
            "shift": shift,
            "shift_id": shift.id,
            "branch": assignment.branch,
            "branch_id": assignment.branch_id,
            "branch_unassigned": assignment.branch_id is None,
            "attendance_date": attendance_date,
            "cutoff": cutoff,
            "status": "pending_confirmation",
        })

    return candidates


# ============================================================
# AUTOMATIC INCOMPLETE ATTENDANCE PROCESSING
# ============================================================

def process_incomplete_attendance(company, now=None):
    """
    Automatically mark clocked-in records as incomplete
    when their scheduled shift cutoff has passed without
    a clock-out.

    Original arrival_status is preserved.
    """

    if now is None:
        now = get_company_now(company)

    marked_count = 0

    records = AttendanceRecord.query.filter_by(
        company_id=company.id,
    ).filter(
        AttendanceRecord.clock_in_at.isnot(None),
        AttendanceRecord.clock_out_at.is_(None),
        AttendanceRecord.shift_id.isnot(None),
        AttendanceRecord.status.notin_([
            "incomplete",
            "absent",
        ]),
    ).all()

    for record in records:

        shift = record.shift

        if shift is None:
            continue

        cutoff = get_shift_cutoff(
            shift,
            record.attendance_date,
            company,
        )

        if now < cutoff:
            continue

        # Preserve the original arrival classification.
        if record.arrival_status is None:

            if record.status in ("present", "late"):
                record.arrival_status = record.status

        # Do not overwrite arrival_status.
        record.status = "incomplete"

        record.updated_at = datetime.now(
            cutoff.tzinfo
        )

        event = AttendanceEvent(
            attendance_id=record.id,
            company_id=record.company_id,
            user_id=record.user_id,
            branch_id=record.branch_id,
            initiated_by=None,
            event_type="incomplete_marked",
            verification_method=None,
            source="system",
            ip_address=None,
            user_agent=None,
            notes=(
                "Automatically marked incomplete because "
                "the scheduled shift-end cutoff passed "
                "without a recorded clock-out."
            ),
        )

        db.session.add(event)

        marked_count += 1

    return marked_count


# ============================================================
# MAIN ATTENDANCE MONITORING PROCESS
# ============================================================

def process_attendance_monitoring():
    """
    Main entry point used by:

        flask attendance process

    Processes every company with attendance enabled.
    """

    results = {
        "companies_processed": 0,
        "incomplete_marked": 0,
        "pending_absences": 0,
        "errors": 0,
    }

    attendance_settings = AttendanceSettings.query.filter_by(
        is_enabled=True,
    ).all()

    for settings in attendance_settings:

        company = settings.company

        if company is None or not company.is_active:
            continue

        try:

            now = get_company_now(company)

            # ------------------------------------------------
            # 1. Process incomplete attendance
            # ------------------------------------------------

            incomplete_count = process_incomplete_attendance(
                company,
                now,
            )

            # ------------------------------------------------
            # 2. Detect pending absence candidates
            # ------------------------------------------------

            pending_candidates = get_pending_absence_candidates(
                company,
                now,
            )

            # ------------------------------------------------
            # 3. Commit company changes
            # ------------------------------------------------

            db.session.commit()

            results["companies_processed"] += 1

            results["incomplete_marked"] += incomplete_count

            results["pending_absences"] += len(
                pending_candidates
            )

            current_app.logger.info(
                "Attendance monitoring completed for company %s. "
                "Incomplete=%s, PendingAbsences=%s",
                company.id,
                incomplete_count,
                len(pending_candidates),
            )

        except Exception:

            db.session.rollback()

            results["errors"] += 1

            current_app.logger.exception(
                "Attendance monitoring failed for company %s.",
                company.id,
            )

    return results
