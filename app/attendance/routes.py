import time
from datetime import datetime, timezone, date, timedelta
from datetime import time as datetime_time

from sqlalchemy import or_, and_

from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    request,
    g,
    abort,
    current_app,
    jsonify,
    session,
)

from flask_login import login_required, current_user
from webauthn import base64url_to_bytes

from app.extensions import db

from app.models import (
    AttendanceSettings,
    StaffAttendanceProfile,
    AttendanceRecord,
    AttendanceEvent,
    AttendanceCorrection,
    AttendanceBiometric,
    CompanyMembership,
    Branch,
    AttendanceShift,
    StaffShiftAssignment,
)

from . import attendance_bp

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.utils.company_settings import (
    get_company_settings,
    DEFAULT_TIMEZONE,
)


# ============================================================
# CONSTANTS
# ============================================================

WEEKDAYS = {
    0: "Monday",
    1: "Tuesday",
    2: "Wednesday",
    3: "Thursday",
    4: "Friday",
    5: "Saturday",
    6: "Sunday",
}

# ============================================================
# ATTENDANCE TIMEZONE HELPERS
# ============================================================

def get_company_timezone(company):

    settings = get_company_settings(company)

    timezone_name = (
        getattr(settings, "timezone", None)
        or DEFAULT_TIMEZONE
    )

    try:
        return ZoneInfo(timezone_name)

    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def get_company_now(company):

    return datetime.now(
        get_company_timezone(company)
    )


def make_datetime_aware(value, company):

    if not value:
        return None

    if value.tzinfo is None:
        return value.replace(
            tzinfo=get_company_timezone(company)
        )

    return value.astimezone(
        get_company_timezone(company)
    )


def parse_attendance_datetime(value, company):

    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(value)

    except (ValueError, TypeError):
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=get_company_timezone(company)
        )

    return parsed


@attendance_bp.app_template_filter("attendance_company_time")
def attendance_company_time_filter(value):
    """
    Display attendance timestamps in the company's configured timezone.

    PostgreSQL:
        timezone-aware timestamps are converted to company timezone.

    SQLite:
        Existing naive attendance timestamps are treated as company-local,
        preserving the existing local-development storage behaviour.
    """

    if not value:
        return ""

    company = getattr(g, "current_company", None)

    if company is None:
        return value.strftime("%I:%M %p")

    try:
        local_value = make_datetime_aware(value, company)

        if local_value is None:
            return ""

        settings = get_company_settings(company)

        time_format = (
            getattr(settings, "time_format", None)
            or "12h"
        )

        if time_format == "24h":
            return local_value.strftime("%H:%M")

        return local_value.strftime("%I:%M %p")

    except Exception:
        current_app.logger.exception(
            "Unable to format attendance timestamp."
        )
        return value.strftime("%I:%M %p")


# ============================================================
# ATTENDANCE SETTINGS AND PROFILE HELPERS
# ============================================================

def get_attendance_settings(company):
    settings = AttendanceSettings.query.filter_by(
        company_id=company.id
    ).first()

    if not settings:
        settings = AttendanceSettings(
            company_id=company.id
        )
        db.session.add(settings)
        db.session.commit()

    return settings


def get_staff_profile(company, user):
    return StaffAttendanceProfile.query.filter_by(
        company_id=company.id,
        user_id=user.id,
        is_enabled=True,
    ).first()


def get_employee_profile(company, user_id):
    membership = CompanyMembership.query.filter_by(
        company_id=company.id,
        user_id=user_id,
        status="active",
    ).first()

    if not membership:
        return None

    return StaffAttendanceProfile.query.filter_by(
        company_id=company.id,
        user_id=user_id,
        is_enabled=True,
    ).first()


def get_clocking_branch(company, settings, branch_id=None):
    """
    Resolve the branch selected by the attendance officer.

    Branch-scoped officers can only use their current branch.

    Company-wide officers can select another active branch
    only when cross-branch clocking is enabled.
    """

    if g.current_branch:

        if g.current_branch.company_id != company.id:
            return None

        if branch_id is not None:
            try:
                branch_id = int(branch_id)
            except (TypeError, ValueError):
                return None

            if branch_id != g.current_branch.id:
                return None

        return Branch.query.filter_by(
            id=g.current_branch.id,
            company_id=company.id,
            is_active=True,
        ).first()

    can_view_company = current_user.has_permission(
        "view_company",
        company=company,
    )

    if not can_view_company:
        return None

    if not settings.allow_cross_branch_clocking:
        return None

    if branch_id is None:
        branch_id = request.form.get(
            "branch_id",
            type=int,
        )

    try:
        branch_id = int(branch_id)
    except (TypeError, ValueError):
        return None

    return Branch.query.filter_by(
        id=branch_id,
        company_id=company.id,
        is_active=True,
    ).first()


# ============================================================
# ATTENDANCE EVENT HELPER
# ============================================================

def record_attendance_event(
    attendance,
    employee_id,
    initiated_by,
    event_type,
    verification_method,
    branch_id,
    notes=None,
):
    """
    user_id = employee whose attendance is being recorded.

    initiated_by = officer who initiated the operation.

    initiated_by may be None for system-generated events.
    """

    user_agent = request.user_agent.string or ""

    source = (
        "mobile_browser"
        if request.user_agent.platform
        in ("android", "iphone", "ipad")
        else "browser"
    )

    event = AttendanceEvent(
        attendance_id=attendance.id,
        company_id=attendance.company_id,
        user_id=employee_id,
        initiated_by=initiated_by,
        branch_id=branch_id,
        event_type=event_type,
        verification_method=verification_method,
        source=source,
        ip_address=request.remote_addr,
        user_agent=user_agent[:500],
        notes=notes,
    )

    db.session.add(event)


# ============================================================
# ATTENDANCE ADMINISTRATION HELPERS
# ============================================================

def attendance_admin_permission(permission):
    company = g.current_company

    if not company:
        abort(403)

    if not current_user.has_permission(
        permission,
        company=company,
    ):
        abort(403)

    return company


def get_company_attendance_record(company, attendance_id):
    query = AttendanceRecord.query.filter_by(
        id=attendance_id,
        company_id=company.id,
    )

    if g.current_branch:
        query = query.filter_by(
            branch_id=g.current_branch.id
        )

    return query.first_or_404()


def get_company_correction(company, correction_id):
    query = AttendanceCorrection.query.filter_by(
        id=correction_id,
        company_id=company.id,
    )

    if g.current_branch:
        query = query.join(
            AttendanceRecord,
            AttendanceCorrection.attendance_id
            == AttendanceRecord.id,
        ).filter(
            AttendanceRecord.branch_id
            == g.current_branch.id
        )

    return query.first_or_404()


# ============================================================
# WORKING DAY HELPERS
# ============================================================

def get_valid_working_days(raw_days):
    """
    Convert submitted weekday values into unique integers.

    Monday = 0
    Tuesday = 1
    ...
    Sunday = 6
    """

    if not isinstance(raw_days, list):
        return None

    try:
        days = sorted({
            int(day)
            for day in raw_days
        })
    except (ValueError, TypeError):
        return None

    if any(day not in WEEKDAYS for day in days):
        return None

    return days


def get_shift_working_day_names(shift):
    days = shift.working_days or []

    return [
        WEEKDAYS[day]
        for day in days
        if day in WEEKDAYS
    ]


def is_shift_working_day(shift, attendance_date):
    if not shift:
        return False

    return attendance_date.weekday() in (
        shift.working_days or []
    )


# ============================================================
# SHIFT ASSIGNMENT HELPERS
# ============================================================

def get_employee_shift_assignment(
    company_id,
    employee_id,
    attendance_date,
    branch_id=None,
):
    """
    Find the assignment applicable to an employee.

    A branch-specific assignment takes priority.

    Legacy assignments with branch_id=None remain supported.
    """

    query = StaffShiftAssignment.query.filter(
        StaffShiftAssignment.company_id == company_id,
        StaffShiftAssignment.user_id == employee_id,
        StaffShiftAssignment.effective_from <= attendance_date,
        or_(
            StaffShiftAssignment.effective_until.is_(None),
            StaffShiftAssignment.effective_until >= attendance_date,
        ),
    )

    if branch_id is not None:
        query = query.filter(
            or_(
                StaffShiftAssignment.branch_id == branch_id,
                StaffShiftAssignment.branch_id.is_(None),
            )
        )

    assignments = query.order_by(
        StaffShiftAssignment.effective_from.desc(),
        StaffShiftAssignment.id.desc(),
    ).all()

    if branch_id is not None:
        for assignment in assignments:
            if assignment.branch_id == branch_id:
                return assignment

    for assignment in assignments:
        if assignment.branch_id is None:
            return assignment

    return None


def get_attendance_shift_status(
    shift,
    attendance_date,
    clock_in_at,
):
    if not shift:
        return "present"

    scheduled_start = datetime.combine(
        attendance_date,
        shift.start_time,
    ).replace(
        tzinfo=clock_in_at.tzinfo
    )

    allowed_start = scheduled_start + timedelta(
        minutes=shift.grace_minutes or 0
    )

    return (
        "late"
        if clock_in_at > allowed_start
        else "present"
    )


def get_open_overnight_attendance(
    company_id,
    employee_id,
    attendance_date,
):
    previous_date = attendance_date - timedelta(days=1)

    attendance = AttendanceRecord.query.filter_by(
        company_id=company_id,
        user_id=employee_id,
        attendance_date=previous_date,
    ).filter(
        AttendanceRecord.clock_in_at.isnot(None),
        AttendanceRecord.clock_out_at.is_(None),
        AttendanceRecord.shift_id.isnot(None),
    ).with_for_update().first()

    if not attendance or not attendance.shift:
        return None

    if attendance.shift.end_time <= attendance.shift.start_time:
        return attendance

    return None


# ============================================================
# STAFF ATTENDANCE DASHBOARD
# ============================================================


@attendance_bp.route("/")
@login_required
def dashboard():
    company = g.current_company

    if not company:
        abort(403)

    can_manage = current_user.has_permission(
        "manage_attendance",
        company=company,
    )

    can_view = current_user.has_permission(
        "view_attendance",
        company=company,
    )

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile and not can_manage and not can_view:
        abort(403)

    settings = get_attendance_settings(company)

    # Use the timezone configured in Company Settings.
    company_timezone = get_company_timezone(company)

    # Calculate today's date using the company's timezone.
    today = get_company_now(company).date()

    attendance = None

    if profile:
        attendance = AttendanceRecord.query.filter_by(
            company_id=company.id,
            user_id=current_user.id,
            attendance_date=today,
        ).first()

    branches = Branch.query.filter_by(
        company_id=company.id,
        is_active=True,
    ).order_by(
        Branch.name.asc()
    ).all()

    return render_template(
        "attendance/dashboard.html",
        settings=settings,
        profile=profile,
        attendance=attendance,
        branches=branches,
        today=today,
        can_manage_attendance=can_manage,

        # IMPORTANT: Use CompanySetting timezone.
        company_timezone=company_timezone.key,

        company_wide=(
            g.current_branch is None
            and current_user.has_permission(
                "view_company",
                company=company,
            )
        ),

        current_branch=g.current_branch,
    )


# ============================================================
# ADMINISTRATOR-CONTROLLED ATTENDANCE TERMINAL
# ============================================================


# ============================================================
# ATTENDANCE TERMINAL
# ============================================================

@attendance_bp.route("/terminal")
@login_required
def terminal():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    settings = get_attendance_settings(company)

    if not settings.is_enabled:
        flash(
            "Attendance is currently disabled.",
            "warning",
        )
        return redirect(
            url_for("attendance.dashboard")
        )

    if not settings.require_biometric:
        flash(
            "Enable required biometric verification in attendance settings before using the attendance terminal.",
            "warning",
        )
        return redirect(
            url_for("attendance.settings")
        )

    can_view_company = current_user.has_permission(
        "view_company",
        company=company,
    )

    # A user without a selected branch must have company-wide
    # access and cross-branch clocking enabled.
    if (
        not g.current_branch
        and not (
            can_view_company
            and settings.allow_cross_branch_clocking
        )
    ):
        flash(
            "Select an active branch before opening the attendance terminal.",
            "warning",
        )
        return redirect(
            url_for("attendance.dashboard")
        )

    # ========================================================
    # LOAD ACTIVE EMPLOYEES
    # ========================================================

    profiles = StaffAttendanceProfile.query.filter_by(
        company_id=company.id,
        is_enabled=True,
    ).order_by(
        StaffAttendanceProfile.employee_number.asc()
    ).all()

    active_profiles = []

    for profile in profiles:

        membership = CompanyMembership.query.filter_by(
            company_id=company.id,
            user_id=profile.user_id,
            status="active",
        ).first()

        if membership and profile.user:
            active_profiles.append(profile)

    # ========================================================
    # LOAD ACCESSIBLE BRANCHES
    # ========================================================

    branches_query = Branch.query.filter_by(
        company_id=company.id,
        is_active=True,
    )

    if g.current_branch:

        # Branch-scoped officers are restricted to their
        # currently selected branch.
        branches_query = branches_query.filter_by(
            id=g.current_branch.id
        )

    else:

        # Company-wide terminal access is allowed only when
        # cross-branch clocking is enabled.
        if not (
            can_view_company
            and settings.allow_cross_branch_clocking
        ):
            branches_query = branches_query.filter(
                Branch.id == -1
            )

    branches = branches_query.order_by(
        Branch.name.asc()
    ).all()

    if not branches:
        flash(
            "No accessible active branch is available for attendance clocking.",
            "warning",
        )
        return redirect(
            url_for("attendance.dashboard")
        )

    return render_template(
        "attendance/terminal.html",
        profiles=active_profiles,
        company_timezone=get_company_timezone(company).key,
        branches=branches,
        settings=settings,
        current_branch=g.current_branch,
    )


# ============================================================
# LEGACY SELF-SERVICE CLOCKING IS BLOCKED
# ============================================================

@attendance_bp.route("/clock-in", methods=["POST"])
@login_required
def clock_in():
    flash(
        "Clock-in must be initiated by an authorised attendance officer.",
        "warning",
    )
    return redirect(url_for("attendance.dashboard"))


@attendance_bp.route("/clock-out", methods=["POST"])
@login_required
def clock_out():
    flash(
        "Clock-out must be initiated by an authorised attendance officer.",
        "warning",
    )
    return redirect(url_for("attendance.dashboard"))


# ============================================================
# PERSONAL ATTENDANCE HISTORY
# ============================================================

@attendance_bp.route("/history")
@login_required
def history():
    company = g.current_company

    if not company:
        abort(403)

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile:
        abort(403)

    records = AttendanceRecord.query.filter_by(
        company_id=company.id,
        user_id=current_user.id,
    ).order_by(
        AttendanceRecord.attendance_date.desc()
    ).all()

    correction_requests = AttendanceCorrection.query.filter_by(
        company_id=company.id,
        requested_by=current_user.id,
    ).order_by(
        AttendanceCorrection.created_at.desc(),
        AttendanceCorrection.id.desc(),
    ).all()

    corrections_by_attendance = {}

    for correction in correction_requests:
        corrections_by_attendance.setdefault(
            correction.attendance_id,
            correction,
        )

    return render_template(
        "attendance/history.html",
        records=records,
        corrections_by_attendance=corrections_by_attendance,
    )


# ============================================================
# ATTENDANCE SETTINGS
# ============================================================

@attendance_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    attendance_settings = get_attendance_settings(company)

    if request.method == "POST":
        attendance_settings.is_enabled = (
            request.form.get("is_enabled") == "on"
        )

        attendance_settings.allow_face_verification = (
            request.form.get("allow_face_verification") == "on"
        )

        attendance_settings.allow_fingerprint_verification = (
            request.form.get("allow_fingerprint_verification") == "on"
        )

        attendance_settings.allow_cross_branch_clocking = (
            request.form.get("allow_cross_branch_clocking") == "on"
        )

        attendance_settings.require_biometric = (
            request.form.get("require_biometric") == "on"
        )

        if (
            attendance_settings.require_biometric
            and not (
                attendance_settings.allow_face_verification
                or attendance_settings.allow_fingerprint_verification
            )
        ):
            flash(
                "Enable at least one supported verification method before requiring biometric verification.",
                "warning",
            )
            return redirect(url_for("attendance.settings"))

        attendance_settings.updated_at = datetime.now(
            timezone.utc
        )

        db.session.commit()

        flash(
            "Attendance settings updated successfully.",
            "success",
        )
        return redirect(url_for("attendance.settings"))

    return render_template(
        "attendance/settings.html",
        settings=attendance_settings,
    )


# ============================================================
# STAFF ATTENDANCE PROFILES
# ============================================================

@attendance_bp.route("/staff", methods=["GET", "POST"])
@login_required
def staff():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    if request.method == "POST":
        user_id = request.form.get(
            "user_id",
            type=int,
        )

        employee_number = (
            request.form.get("employee_number") or ""
        ).strip()

        if not user_id:
            flash("Select a staff member.", "warning")
            return redirect(url_for("attendance.staff"))

        membership = CompanyMembership.query.filter_by(
            company_id=company.id,
            user_id=user_id,
            status="active",
        ).first()

        if not membership:
            flash(
                "The selected user is not an active member of this company.",
                "danger",
            )
            return redirect(url_for("attendance.staff"))

        existing = StaffAttendanceProfile.query.filter_by(
            company_id=company.id,
            user_id=user_id,
        ).first()

        if employee_number:
            duplicate_number = StaffAttendanceProfile.query.filter(
                StaffAttendanceProfile.company_id == company.id,
                StaffAttendanceProfile.employee_number == employee_number,
                StaffAttendanceProfile.user_id != user_id,
            ).first()

            if duplicate_number:
                flash(
                    f"Employee number '{employee_number}' is already assigned to another staff member.",
                    "danger",
                )
                return redirect(url_for("attendance.staff"))

        if existing:
            existing.employee_number = employee_number or None
            existing.is_enabled = True
            message = "Staff attendance profile updated."
        else:
            profile = StaffAttendanceProfile(
                company_id=company.id,
                user_id=user_id,
                employee_number=employee_number or None,
                is_enabled=True,
            )
            db.session.add(profile)
            message = "Staff attendance profile created."

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception(
                "Could not save staff attendance profile."
            )
            flash(
                "Could not save the attendance profile. Check the employee number and try again.",
                "danger",
            )
            return redirect(url_for("attendance.staff"))

        flash(message, "success")
        return redirect(url_for("attendance.staff"))

    profiles = StaffAttendanceProfile.query.filter_by(
        company_id=company.id,
    ).order_by(
        StaffAttendanceProfile.id.desc()
    ).all()

    enrolled_user_ids = {
        profile.user_id
        for profile in profiles
    }

    memberships = CompanyMembership.query.filter_by(
        company_id=company.id,
        status="active",
    ).all()

    available_staff = [
        membership.user
        for membership in memberships
        if membership.user
        and membership.user.id not in enrolled_user_ids
    ]

    return render_template(
        "attendance/staff.html",
        profiles=profiles,
        available_staff=available_staff,
    )


# ============================================================
# ENABLE / DISABLE STAFF ATTENDANCE PROFILE
# ============================================================

@attendance_bp.route(
    "/staff/<int:profile_id>/toggle",
    methods=["POST"],
)
@login_required
def toggle_staff_profile(profile_id):
    company = attendance_admin_permission(
        "manage_attendance"
    )

    profile = StaffAttendanceProfile.query.filter_by(
        id=profile_id,
        company_id=company.id,
    ).first_or_404()

    profile.is_enabled = not profile.is_enabled

    db.session.commit()

    flash(
        "Staff attendance access updated.",
        "success",
    )
    return redirect(url_for("attendance.staff"))


# ============================================================
# ATTENDANCE SHIFT MANAGEMENT
# ============================================================

@attendance_bp.route("/shifts", methods=["GET", "POST"])
@login_required
def shifts():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    if request.method == "POST":
        name = (
            request.form.get("name") or ""
        ).strip()

        raw_start = (
            request.form.get("start_time") or ""
        ).strip()

        raw_end = (
            request.form.get("end_time") or ""
        ).strip()

        raw_grace = (
            request.form.get("grace_minutes") or "0"
        ).strip()

        working_days = get_valid_working_days(
            request.form.getlist("working_days")
        )

        if not name or not raw_start or not raw_end:
            flash(
                "Enter the shift name, start time and end time.",
                "warning",
            )
            return redirect(url_for("attendance.shifts"))

        if working_days is None or not working_days:
            flash(
                "Select at least one working day for this shift.",
                "warning",
            )
            return redirect(url_for("attendance.shifts"))

        try:
            start_time = datetime_time.fromisoformat(raw_start)
            end_time = datetime_time.fromisoformat(raw_end)
            grace_minutes = int(raw_grace)
        except (ValueError, TypeError):
            flash(
                "Enter valid shift times and grace minutes.",
                "danger",
            )
            return redirect(url_for("attendance.shifts"))

        if start_time == end_time:
            flash(
                "The shift start and end times cannot be identical.",
                "warning",
            )
            return redirect(url_for("attendance.shifts"))

        if grace_minutes < 0:
            flash(
                "Grace minutes cannot be negative.",
                "warning",
            )
            return redirect(url_for("attendance.shifts"))

        existing = AttendanceShift.query.filter(
            AttendanceShift.company_id == company.id,
            db.func.lower(AttendanceShift.name) == name.lower(),
        ).first()

        if existing:
            flash(
                "A shift with this name already exists.",
                "warning",
            )
            return redirect(url_for("attendance.shifts"))

        shift = AttendanceShift(
            company_id=company.id,
            name=name,
            start_time=start_time,
            end_time=end_time,
            grace_minutes=grace_minutes,
            working_days=working_days,
            is_active=True,
        )

        db.session.add(shift)
        db.session.commit()

        flash(
            "Attendance shift created successfully.",
            "success",
        )
        return redirect(url_for("attendance.shifts"))

    shifts_list = AttendanceShift.query.filter_by(
        company_id=company.id,
    ).order_by(
        AttendanceShift.is_active.desc(),
        AttendanceShift.name.asc(),
    ).all()

    return render_template(
        "attendance/shifts.html",
        shifts=shifts_list,
        weekdays=WEEKDAYS,
        get_shift_working_day_names=get_shift_working_day_names,
    )


# ============================================================
# EDIT ATTENDANCE SHIFT
# ============================================================

@attendance_bp.route(
    "/shifts/<int:shift_id>/edit",
    methods=["GET", "POST"],
)
@login_required
def edit_shift(shift_id):
    company = attendance_admin_permission(
        "manage_attendance"
    )

    shift = AttendanceShift.query.filter_by(
        id=shift_id,
        company_id=company.id,
    ).first_or_404()

    if request.method == "POST":
        name = (
            request.form.get("name") or ""
        ).strip()

        raw_start = (
            request.form.get("start_time") or ""
        ).strip()

        raw_end = (
            request.form.get("end_time") or ""
        ).strip()

        raw_grace = (
            request.form.get("grace_minutes") or "0"
        ).strip()

        working_days = get_valid_working_days(
            request.form.getlist("working_days")
        )

        if not name or not raw_start or not raw_end:
            flash(
                "Enter the shift name, start time and end time.",
                "warning",
            )
            return redirect(
                url_for("attendance.edit_shift", shift_id=shift.id)
            )

        if working_days is None or not working_days:
            flash(
                "Select at least one working day for this shift.",
                "warning",
            )
            return redirect(
                url_for("attendance.edit_shift", shift_id=shift.id)
            )

        try:
            start_time = datetime_time.fromisoformat(raw_start)
            end_time = datetime_time.fromisoformat(raw_end)
            grace_minutes = int(raw_grace)
        except (ValueError, TypeError):
            flash(
                "Enter valid shift times and grace minutes.",
                "danger",
            )
            return redirect(
                url_for("attendance.edit_shift", shift_id=shift.id)
            )

        if start_time == end_time or grace_minutes < 0:
            flash(
                "Check the shift times and grace minutes.",
                "warning",
            )
            return redirect(
                url_for("attendance.edit_shift", shift_id=shift.id)
            )

        duplicate = AttendanceShift.query.filter(
            AttendanceShift.company_id == company.id,
            AttendanceShift.id != shift.id,
            db.func.lower(AttendanceShift.name) == name.lower(),
        ).first()

        if duplicate:
            flash(
                "Another shift already uses this name.",
                "warning",
            )
            return redirect(
                url_for("attendance.edit_shift", shift_id=shift.id)
            )

        shift.name = name
        shift.start_time = start_time
        shift.end_time = end_time
        shift.grace_minutes = grace_minutes
        shift.working_days = working_days

        db.session.commit()

        flash(
            "Attendance shift updated successfully.",
            "success",
        )
        return redirect(url_for("attendance.shifts"))

    return render_template(
        "attendance/edit_shift.html",
        shift=shift,
        weekdays=WEEKDAYS,
    )


# ============================================================
# ACTIVATE / DEACTIVATE ATTENDANCE SHIFT
# ============================================================

@attendance_bp.route(
    "/shifts/<int:shift_id>/toggle",
    methods=["POST"],
)
@login_required
def toggle_shift(shift_id):
    company = attendance_admin_permission(
        "manage_attendance"
    )

    shift = AttendanceShift.query.filter_by(
        id=shift_id,
        company_id=company.id,
    ).first_or_404()

    shift.is_active = not shift.is_active

    db.session.commit()

    flash(
        "Attendance shift status updated.",
        "success",
    )
    return redirect(url_for("attendance.shifts"))


# ============================================================
# STAFF SHIFT ASSIGNMENTS
# ============================================================


# ============================================================
# STAFF SHIFT ASSIGNMENTS
# ============================================================

@attendance_bp.route(
    "/assignments",
    methods=["GET", "POST"],
)
@login_required
def assignments():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    if request.method == "POST":

        user_id = request.form.get(
            "user_id",
            type=int,
        )

        shift_id = request.form.get(
            "shift_id",
            type=int,
        )

        branch_id = request.form.get(
            "branch_id",
            type=int,
        )

        raw_start = (
            request.form.get("effective_from") or ""
        ).strip()

        raw_end = (
            request.form.get("effective_until") or ""
        ).strip()

        if not user_id or not shift_id or not branch_id or not raw_start:
            flash(
                "Select an employee, branch, shift and effective start date.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        try:
            effective_from = date.fromisoformat(raw_start)

            effective_until = (
                date.fromisoformat(raw_end)
                if raw_end
                else None
            )

        except ValueError:
            flash(
                "Enter valid assignment dates.",
                "danger",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        if (
            effective_until
            and effective_until < effective_from
        ):
            flash(
                "The assignment end date cannot be earlier than its start date.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        # ----------------------------------------------------
        # EMPLOYEE VALIDATION
        # ----------------------------------------------------

        profile = get_employee_profile(
            company,
            user_id,
        )

        if not profile:
            flash(
                "The selected employee does not have an active attendance profile.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        # ----------------------------------------------------
        # BRANCH ACCESS VALIDATION
        # ----------------------------------------------------

        if g.current_branch:

            # A branch-scoped administrator can only assign
            # employees to their currently selected branch.
            if branch_id != g.current_branch.id:
                abort(403)

        else:

            # Without an active branch, the administrator must
            # have company-wide access to select a branch.
            if not current_user.has_permission(
                "view_company",
                company=company,
            ):
                abort(403)

        branch = Branch.query.filter_by(
            id=branch_id,
            company_id=company.id,
            is_active=True,
        ).first()

        if not branch:
            flash(
                "Select a valid active company branch.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        # ----------------------------------------------------
        # SHIFT VALIDATION
        # ----------------------------------------------------

        shift = AttendanceShift.query.filter_by(
            id=shift_id,
            company_id=company.id,
            is_active=True,
        ).first()

        if not shift:
            flash(
                "Select a valid active shift.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        if not get_valid_working_days(
            shift.working_days
        ):
            flash(
                "This shift has no configured working days. Edit the shift and select its working days before assigning it.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        # ----------------------------------------------------
        # OVERLAPPING ASSIGNMENT VALIDATION
        # ----------------------------------------------------
        #
        # AttendanceRecord is unique by company, employee
        # and attendance date.
        #
        # Therefore, an employee cannot have overlapping
        # shift assignments at different branches either.
        #
        # This query also catches legacy assignments where
        # branch_id is NULL.
        # ----------------------------------------------------

        existing_assignments = StaffShiftAssignment.query.filter(
            StaffShiftAssignment.company_id == company.id,
            StaffShiftAssignment.user_id == user_id,

            StaffShiftAssignment.effective_from <= (
                effective_until or date.max
            ),

            or_(
                StaffShiftAssignment.effective_until.is_(None),
                StaffShiftAssignment.effective_until >= effective_from,
            ),
        ).all()

        if existing_assignments:
            flash(
                "This employee already has a shift assignment covering part or all of the selected date range. End the existing assignment before creating another.",
                "warning",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        # ----------------------------------------------------
        # CREATE ASSIGNMENT
        # ----------------------------------------------------

        assignment = StaffShiftAssignment(
            company_id=company.id,
            user_id=user_id,
            shift_id=shift.id,
            branch_id=branch.id,
            effective_from=effective_from,
            effective_until=effective_until,
        )

        try:
            db.session.add(assignment)
            db.session.commit()

        except Exception:
            db.session.rollback()

            current_app.logger.exception(
                "Failed to create staff shift assignment."
            )

            flash(
                "The shift assignment could not be saved. Please try again.",
                "danger",
            )
            return redirect(
                url_for("attendance.assignments")
            )

        flash(
            "Shift assigned to staff successfully.",
            "success",
        )

        return redirect(
            url_for("attendance.assignments")
        )

    # ========================================================
    # GET — LOAD EMPLOYEES
    # ========================================================

    profiles = StaffAttendanceProfile.query.filter_by(
        company_id=company.id,
        is_enabled=True,
    ).order_by(
        StaffAttendanceProfile.employee_number.asc(),
    ).all()

    active_profiles = []

    for profile in profiles:

        membership = CompanyMembership.query.filter_by(
            company_id=company.id,
            user_id=profile.user_id,
            status="active",
        ).first()

        if membership and profile.user:
            active_profiles.append(profile)

    # ========================================================
    # GET — LOAD ACTIVE SHIFTS
    # ========================================================

    active_shifts = AttendanceShift.query.filter_by(
        company_id=company.id,
        is_active=True,
    ).order_by(
        AttendanceShift.name.asc(),
    ).all()

    # ========================================================
    # GET — LOAD BRANCHES
    # ========================================================

    branches_query = Branch.query.filter_by(
        company_id=company.id,
        is_active=True,
    )

    if g.current_branch:

        branches_query = branches_query.filter_by(
            id=g.current_branch.id
        )

    elif not current_user.has_permission(
        "view_company",
        company=company,
    ):

        branches_query = branches_query.filter(
            Branch.id == -1
        )

    branches = branches_query.order_by(
        Branch.name.asc()
    ).all()

    # ========================================================
    # GET — LOAD ASSIGNMENT HISTORY
    # ========================================================

    assignment_query = StaffShiftAssignment.query.filter_by(
        company_id=company.id,
    )

    if g.current_branch:

        assignment_query = assignment_query.filter(
            or_(
                StaffShiftAssignment.branch_id == g.current_branch.id,
                StaffShiftAssignment.branch_id.is_(None),
            )
        )

    elif not current_user.has_permission(
        "view_company",
        company=company,
    ):

        assignment_query = assignment_query.filter(
            StaffShiftAssignment.branch_id == -1
        )

    assignment_list = assignment_query.order_by(
        StaffShiftAssignment.effective_from.desc(),
        StaffShiftAssignment.id.desc(),
    ).all()

    today = get_company_now(company).date()

    return render_template(
        "attendance/assignments.html",
        profiles=active_profiles,
        shifts=active_shifts,
        assignments=assignment_list,
        branches=branches,
        today=today,
        current_branch=g.current_branch,
    )


# ============================================================
# END A STAFF SHIFT ASSIGNMENT
# ============================================================

@attendance_bp.route(
    "/assignments/<int:assignment_id>/end",
    methods=["POST"],
)
@login_required
def end_shift_assignment(assignment_id):
    company = attendance_admin_permission(
        "manage_attendance"
    )

    assignment = StaffShiftAssignment.query.filter_by(
        id=assignment_id,
        company_id=company.id,
    ).first_or_404()

    if (
        g.current_branch
        and assignment.branch_id is not None
        and assignment.branch_id != g.current_branch.id
    ):
        abort(403)

    raw_end = (
        request.form.get("effective_until") or ""
    ).strip()

    try:
        effective_until = date.fromisoformat(raw_end)
    except ValueError:
        flash(
            "Enter a valid assignment end date.",
            "warning",
        )
        return redirect(url_for("attendance.assignments"))

    if effective_until < assignment.effective_from:
        flash(
            "The end date cannot be earlier than the assignment start date.",
            "warning",
        )
        return redirect(url_for("attendance.assignments"))

    if (
        assignment.effective_until
        and effective_until > assignment.effective_until
    ):
        flash(
            "The end date cannot extend beyond the existing assignment period.",
            "warning",
        )
        return redirect(url_for("attendance.assignments"))

    assignment.effective_until = effective_until

    db.session.commit()

    flash(
        "Staff shift assignment updated successfully.",
        "success",
    )
    return redirect(url_for("attendance.assignments"))


# ============================================================
# PENDING ABSENCE REVIEW
# ============================================================

@attendance_bp.route("/absences", methods=["GET"])
@login_required
def pending_absences():
    company = attendance_admin_permission("manage_attendance")

    # Company-wide access is required when no branch is selected.
    if (
        not g.current_branch
        and not current_user.has_permission(
            "view_company",
            company=company,
        )
    ):
        abort(403)

    from .tasks import get_pending_absence_candidates

    now = get_company_now(company)

    candidates = get_pending_absence_candidates(
        company,
        now=now,
    )

    # Apply the officer's branch scope.
    if g.current_branch:
        candidates = [
            item for item in candidates
            if item["branch_id"] == g.current_branch.id
        ]

    # A missing/inactive branch cannot be confirmed as absent.
    for item in candidates:
        branch = item.get("branch")

        item["can_confirm"] = bool(
            item["branch_id"]
            and branch
            and branch.company_id == company.id
            and branch.is_active
        )

    return render_template(
        "attendance/pending_absences.html",
        candidates=candidates,
        current_branch=g.current_branch,
        today=now.date(),
    )


# ============================================================
# CONFIRM AN EMPLOYEE'S ABSENCE
# ============================================================

@attendance_bp.route(
    "/absences/<int:assignment_id>/confirm",
    methods=["POST"],
)
@login_required
def confirm_absence(assignment_id):
    company = attendance_admin_permission("manage_attendance")

    if (
        not g.current_branch
        and not current_user.has_permission(
            "view_company",
            company=company,
        )
    ):
        abort(403)

    reason = (
        request.form.get("absence_reason") or ""
    ).strip()

    if not reason:
        flash(
            "Provide a reason before confirming this absence.",
            "warning",
        )
        return redirect(url_for("attendance.pending_absences"))

    from .tasks import get_pending_absence_candidates

    now = get_company_now(company)

    # Recalculate candidates instead of trusting submitted form data.
    candidates = get_pending_absence_candidates(
        company,
        now=now,
    )

    candidate = next(
        (
            item for item in candidates
            if item["assignment_id"] == assignment_id
        ),
        None,
    )

    if not candidate:
        flash(
            "This absence is no longer pending confirmation. "
            "The employee may already have an attendance record.",
            "warning",
        )
        return redirect(url_for("attendance.pending_absences"))

    branch = candidate.get("branch")

    if (
        not candidate["branch_id"]
        or not branch
        or branch.company_id != company.id
        or not branch.is_active
    ):
        flash(
            "This employee's shift assignment has no valid active branch. "
            "Correct the assignment before confirming an absence.",
            "danger",
        )
        return redirect(url_for("attendance.pending_absences"))

    if (
        g.current_branch
        and candidate["branch_id"] != g.current_branch.id
    ):
        abort(403)

    # Revalidate the employee's attendance profile and membership.
    profile = get_employee_profile(
        company,
        candidate["user_id"],
    )

    if not profile:
        flash(
            "The employee no longer has an active attendance profile.",
            "warning",
        )
        return redirect(url_for("attendance.pending_absences"))

    # Lock and recheck the unique employee/date attendance record.
    existing = AttendanceRecord.query.filter_by(
        company_id=company.id,
        user_id=candidate["user_id"],
        attendance_date=candidate["attendance_date"],
    ).with_for_update().first()

    if existing:
        flash(
            "An attendance record already exists for this employee "
            "on this date. No absence was created.",
            "warning",
        )
        return redirect(url_for("attendance.pending_absences"))

    try:
        attendance = AttendanceRecord(
            company_id=company.id,
            user_id=candidate["user_id"],
            branch_id=branch.id,
            shift_id=candidate["shift_id"],
            attendance_date=candidate["attendance_date"],
            clock_in_at=None,
            clock_out_at=None,
            status="absent",
            arrival_status=None,
            absence_reason=reason,
            absence_marked_by=current_user.id,
            absence_marked_at=now,
        )

        db.session.add(attendance)
        db.session.flush()

        # Record who confirmed the absence.
        record_attendance_event(
            attendance=attendance,
            employee_id=candidate["user_id"],
            initiated_by=current_user.id,
            event_type="absence_marked",
            verification_method=None,
            branch_id=branch.id,
            notes=reason,
        )

        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Could not confirm attendance absence for assignment %s.",
            assignment_id,
        )

        flash(
            "The absence could not be confirmed. "
            "The record may have been created by another officer. "
            "Refresh the pending absence list and check again.",
            "danger",
        )
        return redirect(url_for("attendance.pending_absences"))

    flash(
        f"{candidate['employee'].username if candidate['employee'] else 'Employee'} "
        "has been marked absent successfully.",
        "success",
    )

    return redirect(url_for("attendance.pending_absences"))



# ============================================================
# ALL STAFF ATTENDANCE RECORDS
# ============================================================

@attendance_bp.route("/records")
@login_required
def records():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    query = AttendanceRecord.query.filter_by(
        company_id=company.id,
    )

    if g.current_branch:
        query = query.filter_by(
            branch_id=g.current_branch.id
        )

    selected_user = request.args.get(
        "user_id",
        type=int,
    )

    selected_branch = request.args.get(
        "branch_id",
        type=int,
    )

    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    parsed_start = None
    parsed_end = None

    if selected_user:
        query = query.filter_by(
            user_id=selected_user
        )

    if selected_branch:
        if (
            g.current_branch
            and selected_branch != g.current_branch.id
        ):
            abort(403)

        valid_branch = Branch.query.filter_by(
            id=selected_branch,
            company_id=company.id,
            is_active=True,
        ).first()

        if not valid_branch:
            abort(404)

        query = query.filter_by(
            branch_id=selected_branch
        )

    if start_date:
        try:
            parsed_start = date.fromisoformat(start_date)
            query = query.filter(
                AttendanceRecord.attendance_date >= parsed_start
            )
        except ValueError:
            flash("Invalid start date.", "warning")
            start_date = None

    if end_date:
        try:
            parsed_end = date.fromisoformat(end_date)
            query = query.filter(
                AttendanceRecord.attendance_date <= parsed_end
            )
        except ValueError:
            flash("Invalid end date.", "warning")
            end_date = None

    if parsed_start and parsed_end and parsed_start > parsed_end:
        flash(
            "The start date cannot be later than the end date.",
            "warning",
        )
        return redirect(url_for("attendance.records"))

    attendance_records = query.order_by(
        AttendanceRecord.attendance_date.desc(),
        AttendanceRecord.clock_in_at.desc(),
    ).all()

    branches_query = Branch.query.filter_by(
        company_id=company.id,
        is_active=True,
    )

    if g.current_branch:
        branches_query = branches_query.filter_by(
            id=g.current_branch.id
        )

    branches = branches_query.order_by(
        Branch.name.asc()
    ).all()

    memberships = CompanyMembership.query.filter_by(
        company_id=company.id,
        status="active",
    ).all()

    staff_members = [
        membership.user
        for membership in memberships
        if membership.user
    ]

    return render_template(
        "attendance/records.html",
        records=attendance_records,
        branches=branches,
        staff_members=staff_members,
        selected_user=selected_user,
        selected_branch=selected_branch,
        start_date=start_date,
        end_date=end_date,
    )


# ============================================================
# STAFF ATTENDANCE CORRECTION REQUEST
# ============================================================

@attendance_bp.route(
    "/corrections/request/<int:attendance_id>",
    methods=["POST"],
)
@login_required
def request_correction(attendance_id):
    company = g.current_company

    if not company:
        abort(403)

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile:
        abort(403)

    attendance = AttendanceRecord.query.filter_by(
        id=attendance_id,
        company_id=company.id,
        user_id=current_user.id,
    ).first_or_404()

    existing_request = AttendanceCorrection.query.filter_by(
        company_id=company.id,
        attendance_id=attendance.id,
        status="pending",
    ).first()

    if existing_request:
        flash(
            "You already have a pending correction request for this attendance record.",
            "warning",
        )
        return redirect(url_for("attendance.history"))

    raw_clock_in = (
        request.form.get("new_clock_in") or ""
    ).strip()

    raw_clock_out = (
        request.form.get("new_clock_out") or ""
    ).strip()

    reason = (
        request.form.get("reason") or ""
    ).strip()

    if not reason:
        flash(
            "Provide a reason for the correction.",
            "warning",
        )
        return redirect(url_for("attendance.history"))

    if not raw_clock_in and not raw_clock_out:
        flash(
            "Enter at least one corrected attendance time.",
            "warning",
        )
        return redirect(url_for("attendance.history"))

    new_clock_in = (
        parse_attendance_datetime(raw_clock_in, company)
        if raw_clock_in else None
    )

    new_clock_out = (
        parse_attendance_datetime(raw_clock_out, company)
        if raw_clock_out else None
    )

    if raw_clock_in and not new_clock_in:
        flash(
            "The requested clock-in time is invalid.",
            "danger",
        )
        return redirect(url_for("attendance.history"))

    if raw_clock_out and not new_clock_out:
        flash(
            "The requested clock-out time is invalid.",
            "danger",
        )
        return redirect(url_for("attendance.history"))

    current_clock_in = make_datetime_aware(
        attendance.clock_in_at,
        company,
    )

    current_clock_out = make_datetime_aware(
        attendance.clock_out_at,
        company,
    )

    effective_clock_in = (
        new_clock_in
        if new_clock_in is not None
        else current_clock_in
    )

    effective_clock_out = (
        new_clock_out
        if new_clock_out is not None
        else current_clock_out
    )

    if (
        effective_clock_in
        and effective_clock_out
        and effective_clock_out <= effective_clock_in
    ):
        flash(
            "Clock-out must be later than clock-in.",
            "danger",
        )
        return redirect(url_for("attendance.history"))

    correction = AttendanceCorrection(
        company_id=company.id,
        attendance_id=attendance.id,
        requested_by=current_user.id,
        reason=reason,
        old_clock_in_at=attendance.clock_in_at,
        old_clock_out_at=attendance.clock_out_at,
        new_clock_in_at=effective_clock_in,
        new_clock_out_at=effective_clock_out,
        status="pending",
    )

    db.session.add(correction)
    db.session.commit()

    flash(
        "Your attendance correction request has been submitted successfully.",
        "success",
    )
    return redirect(url_for("attendance.history"))


# ============================================================
# ATTENDANCE CORRECTION REQUESTS
# ============================================================

@attendance_bp.route("/corrections")
@login_required
def corrections():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    query = AttendanceCorrection.query.filter_by(
        company_id=company.id,
    )

    if g.current_branch:
        query = query.join(
            AttendanceRecord,
            AttendanceCorrection.attendance_id
            == AttendanceRecord.id,
        ).filter(
            AttendanceRecord.branch_id == g.current_branch.id
        )

    correction_requests = query.order_by(
        AttendanceCorrection.created_at.desc()
    ).all()

    return render_template(
        "attendance/corrections.html",
        corrections=correction_requests,
    )


# ============================================================
# APPROVE / REJECT ATTENDANCE CORRECTION
# ============================================================

@attendance_bp.route(
    "/corrections/<int:correction_id>/review",
    methods=["POST"],
)
@login_required
def review_correction(correction_id):
    company = attendance_admin_permission(
        "manage_attendance"
    )

    correction = get_company_correction(
        company,
        correction_id,
    )

    attendance = get_company_attendance_record(
        company,
        correction.attendance_id,
    )

    if correction.status != "pending":
        flash(
            "This correction request has already been reviewed.",
            "warning",
        )
        return redirect(url_for("attendance.corrections"))

    if correction.requested_by == current_user.id:
        flash(
            "You cannot review your own attendance correction request.",
            "danger",
        )
        return redirect(url_for("attendance.corrections"))

    decision = request.form.get("decision")

    if decision not in ("approved", "rejected"):
        flash("Invalid correction decision.", "danger")
        return redirect(url_for("attendance.corrections"))

    if decision == "approved":
        new_clock_in = make_datetime_aware(
            correction.new_clock_in_at,
            company,
        )

        new_clock_out = make_datetime_aware(
            correction.new_clock_out_at,
            company,
        )

        if not new_clock_in and not new_clock_out:
            flash(
                "This correction request does not contain valid attendance times.",
                "danger",
            )
            return redirect(url_for("attendance.corrections"))

        if (
            new_clock_in
            and new_clock_out
            and new_clock_out <= new_clock_in
        ):
            flash(
                "The requested attendance times are invalid.",
                "danger",
            )
            return redirect(url_for("attendance.corrections"))

        attendance.clock_in_at = new_clock_in
        attendance.clock_out_at = new_clock_out

        if new_clock_in and new_clock_out:
            duration_seconds = (
                new_clock_out - new_clock_in
            ).total_seconds()

            attendance.total_minutes = max(
                0,
                int(duration_seconds // 60),
            )
        else:
            attendance.total_minutes = None

        # Recalculate punctuality using the stored shift.
        if new_clock_in and attendance.shift:
            arrival_status = get_attendance_shift_status(
                attendance.shift,
                attendance.attendance_date,
                new_clock_in,
            )
            attendance.arrival_status = arrival_status

            attendance.status = (
                arrival_status
                if new_clock_out
                else "incomplete"
            )

        elif new_clock_in:
            attendance.arrival_status = "present"
            attendance.status = (
                "present"
                if new_clock_out
                else "incomplete"
            )

    correction.status = decision
    correction.approved_by = current_user.id
    correction.reviewed_at = datetime.now(timezone.utc)

    db.session.commit()

    flash(
        "Attendance correction " + decision + " successfully.",
        "success",
    )
    return redirect(url_for("attendance.corrections"))


# ============================================================
# BIOMETRIC ENROLLMENT PAGE
# ============================================================

@attendance_bp.route(
    "/biometric",
    methods=["GET"],
)
@login_required
def biometric():
    company = g.current_company

    if not company:
        abort(403)

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile:
        abort(403)

    biometrics = AttendanceBiometric.query.filter_by(
        company_id=company.id,
        user_id=current_user.id,
        biometric_type="webauthn",
        is_active=True,
    ).order_by(
        AttendanceBiometric.enrolled_at.desc()
    ).all()

    return render_template(
        "attendance/biometric.html",
        profile=profile,
        biometrics=biometrics,
    )


# ============================================================
# BIOMETRIC ENROLLMENT — REGISTRATION OPTIONS
# ============================================================

@attendance_bp.route(
    "/biometric/register/options",
    methods=["POST"],
)
@login_required
def biometric_registration_options():
    company = g.current_company

    if not company:
        abort(403)

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile:
        return jsonify({
            "success": False,
            "message": "Your attendance profile is not active.",
        }), 403

    existing_biometrics = AttendanceBiometric.query.filter_by(
        company_id=company.id,
        user_id=current_user.id,
        biometric_type="webauthn",
        is_active=True,
    ).all()

    try:
        from .webauthn import (
            generate_biometric_registration_options,
            webauthn_options_to_json,
            encode_base64url,
        )

        options = generate_biometric_registration_options(
            company=company,
            user=current_user,
            existing_biometrics=existing_biometrics,
        )

        session["attendance_webauthn_registration"] = {
            "challenge": encode_base64url(options.challenge),
            "company_id": company.id,
            "user_id": current_user.id,
            "expires_at": time.time() + 300,
        }

        return current_app.response_class(
            webauthn_options_to_json(options),
            mimetype="application/json",
        )

    except Exception:
        current_app.logger.exception(
            "Could not generate biometric registration options."
        )

        return jsonify({
            "success": False,
            "message": "Could not start biometric enrollment.",
        }), 500


# ============================================================
# BIOMETRIC ENROLLMENT — VERIFY REGISTRATION
# ============================================================

@attendance_bp.route(
    "/biometric/register/verify",
    methods=["POST"],
)
@login_required
def biometric_registration_verify():
    company = g.current_company

    if not company:
        abort(403)

    profile = get_staff_profile(
        company,
        current_user,
    )

    if not profile:
        return jsonify({
            "success": False,
            "message": "Your attendance profile is not active.",
        }), 403

    registration_session = session.get(
        "attendance_webauthn_registration"
    )

    if not registration_session:
        return jsonify({
            "success": False,
            "message": "Registration session expired. Please try again.",
        }), 400

    if (
        registration_session.get("company_id") != company.id
        or registration_session.get("user_id") != current_user.id
        or registration_session.get("expires_at", 0) < time.time()
    ):
        session.pop(
            "attendance_webauthn_registration",
            None,
        )

        return jsonify({
            "success": False,
            "message": "Registration session expired. Please try again.",
        }), 400

    data = request.get_json(silent=True) or {}
    credential = data.get("credential")

    if not isinstance(credential, dict):
        return jsonify({
            "success": False,
            "message": "Invalid registration response.",
        }), 400

    try:
        from .webauthn import verify_biometric_registration

        verification = verify_biometric_registration(
            credential=credential,
            expected_challenge=base64url_to_bytes(
                registration_session["challenge"]
            ),
        )

        existing_credential = AttendanceBiometric.query.filter_by(
            credential_id=verification["credential_id"]
        ).first()

        if existing_credential:
            session.pop(
                "attendance_webauthn_registration",
                None,
            )

            return jsonify({
                "success": False,
                "message": "This passkey is already registered.",
            }), 409

        biometric = AttendanceBiometric(
            company_id=company.id,
            user_id=current_user.id,
            biometric_type="webauthn",
            credential_id=verification["credential_id"],
            public_key=verification["public_key"],
            sign_count=verification["sign_count"],
            is_active=True,
        )

        db.session.add(biometric)

        profile.biometric_enrolled = True
        profile.enrolled_at = datetime.now(timezone.utc)

        db.session.commit()

        session.pop(
            "attendance_webauthn_registration",
            None,
        )

        return jsonify({
            "success": True,
            "message": "Biometric credential enrolled successfully.",
        })

    except Exception:
        db.session.rollback()

        session.pop(
            "attendance_webauthn_registration",
            None,
        )

        current_app.logger.exception(
            "Biometric registration verification failed."
        )

        return jsonify({
            "success": False,
            "message": "Biometric enrollment failed. Please try again.",
        }), 400



# ============================================================
# ADMIN TERMINAL — AUTHENTICATION OPTIONS
# ============================================================

@attendance_bp.route(
    "/terminal/authenticate/options",
    methods=["POST"],
)
@login_required
def terminal_authentication_options():
    company = attendance_admin_permission(
        "manage_attendance"
    )

    settings = get_attendance_settings(company)

    if not settings.is_enabled or not settings.require_biometric:
        return jsonify({
            "success": False,
            "message": (
                "Attendance and required biometric verification "
                "must be enabled."
            ),
        }), 403

    # ========================================================
    # READ REQUEST DATA
    # ========================================================

    data = request.get_json(silent=True) or {}

    employee_id = data.get("employee_id")
    action = data.get("action")
    branch_id = data.get("branch_id")

    try:
        employee_id = int(employee_id)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "message": "Select a valid employee.",
        }), 400

    if action not in ("clock_in", "clock_out"):
        return jsonify({
            "success": False,
            "message": "Invalid attendance action.",
        }), 400

    # ========================================================
    # VALIDATE EMPLOYEE
    # ========================================================

    profile = get_employee_profile(
        company,
        employee_id,
    )

    if not profile:
        return jsonify({
            "success": False,
            "message": (
                "The selected employee does not have an active "
                "attendance profile."
            ),
        }), 404

    # ========================================================
    # VALIDATE OFFICER BRANCH ACCESS
    # ========================================================
    #
    # Branch-scoped officers can only use their current branch.
    #
    # Company-wide officers can select another active branch
    # only when cross-branch clocking is enabled.
    # ========================================================

    branch = get_clocking_branch(
        company,
        settings,
        branch_id=branch_id,
    )

    if not branch:
        return jsonify({
            "success": False,
            "message": (
                "You do not have permission to use the selected "
                "branch for attendance clocking. Select a valid "
                "accessible branch."
            ),
        }), 403

    # ========================================================
    # VALIDATE EMPLOYEE WEBAUTHN REGISTRATION
    # ========================================================

    biometrics = AttendanceBiometric.query.filter_by(
        company_id=company.id,
        user_id=employee_id,
        biometric_type="webauthn",
        is_active=True,
    ).all()

    if not biometrics:
        return jsonify({
            "success": False,
            "message": (
                "This employee has not registered a WebAuthn authenticator."
            ),
        }), 400

    # ========================================================
    # GENERATE AUTHENTICATION OPTIONS
    # ========================================================

    try:

        from .webauthn import (
            generate_biometric_authentication_options,
            webauthn_options_to_json,
            encode_base64url,
        )

        options = generate_biometric_authentication_options(
            biometrics
        )

        # ----------------------------------------------------
        # STORE VERIFIED OPERATION CONTEXT
        # ----------------------------------------------------
        #
        # The branch ID stored here is the validated branch,
        # not the untrusted value originally sent by the browser.
        #
        # Verification will validate this branch again.
        # ----------------------------------------------------

        session["attendance_terminal_authentication"] = {
            "challenge": encode_base64url(
                options.challenge
            ),

            "company_id": company.id,

            "employee_id": employee_id,

            "officer_id": current_user.id,

            "branch_id": branch.id,

            "action": action,

            "expires_at": time.time() + 120,
        }

        return current_app.response_class(
            webauthn_options_to_json(options),
            mimetype="application/json",
        )

    except Exception:

        session.pop(
            "attendance_terminal_authentication",
            None,
        )

        current_app.logger.exception(
            "Could not generate attendance terminal authentication options."
        )

        return jsonify({
            "success": False,
            "message": (
                "Could not start employee verification."
            ),
        }), 500


# ============================================================
# ADMIN TERMINAL — VERIFY AND RECORD ATTENDANCE
# ============================================================


# ============================================================
# TERMINAL — VERIFY EMPLOYEE AUTHENTICATION
# ============================================================

@attendance_bp.route(
    "/terminal/authenticate/verify",
    methods=["POST"],
)
@login_required
def terminal_authentication_verify():

    company = attendance_admin_permission(
        "manage_attendance"
    )

    settings = get_attendance_settings(company)

    if not settings.is_enabled or not settings.require_biometric:
        return jsonify({
            "success": False,
            "message": (
                "Attendance and required biometric verification "
                "must be enabled."
            ),
        }), 403

    # ========================================================
    # VALIDATE PENDING AUTHENTICATION SESSION
    # ========================================================

    authentication_session = session.get(
        "attendance_terminal_authentication"
    )

    if not authentication_session:
        return jsonify({
            "success": False,
            "message": (
                "The attendance verification session has expired. Start again."
            ),
        }), 400

    if (
        authentication_session.get("company_id") != company.id
        or authentication_session.get("officer_id") != current_user.id
        or authentication_session.get("expires_at", 0) < time.time()
    ):
        session.pop(
            "attendance_terminal_authentication",
            None,
        )

        return jsonify({
            "success": False,
            "message": (
                "The attendance verification session has expired. Start again."
            ),
        }), 400

    # Consume the pending operation before processing the response.
    session.pop(
        "attendance_terminal_authentication",
        None,
    )

    employee_id = authentication_session.get("employee_id")
    branch_id = authentication_session.get("branch_id")
    action = authentication_session.get("action")

    if action not in ("clock_in", "clock_out"):
        return jsonify({
            "success": False,
            "message": "Invalid attendance operation.",
        }), 400

    if not employee_id or not branch_id:
        return jsonify({
            "success": False,
            "message": (
                "The attendance session is missing employee or branch information."
            ),
        }), 400

    # ========================================================
    # REVALIDATE BRANCH ACCESS
    # ========================================================

    try:
        branch_id = int(branch_id)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "message": "Invalid attendance branch.",
        }), 400

    branch = get_clocking_branch(
        company,
        settings,
        branch_id=branch_id,
    )

    if not branch:
        return jsonify({
            "success": False,
            "message": (
                "You no longer have permission to use the selected "
                "branch for attendance clocking."
            ),
        }), 403

    # ========================================================
    # REVALIDATE EMPLOYEE
    # ========================================================

    profile = get_employee_profile(
        company,
        employee_id,
    )

    if not profile:
        return jsonify({
            "success": False,
            "message": (
                "The employee's attendance profile is no longer active."
            ),
        }), 403

    # ========================================================
    # VALIDATE AUTHENTICATOR RESPONSE
    # ========================================================

    data = request.get_json(silent=True) or {}

    credential = data.get("credential")

    if not isinstance(credential, dict):
        return jsonify({
            "success": False,
            "message": "Invalid authenticator response.",
        }), 400

    credential_id = credential.get("id")

    if not credential_id:
        return jsonify({
            "success": False,
            "message": (
                "The authenticator response has no credential ID."
            ),
        }), 400

    # ========================================================
    # VERIFY EMPLOYEE WEBAUTHN CREDENTIAL
    # ========================================================

    try:

        biometric = AttendanceBiometric.query.filter_by(
            company_id=company.id,
            user_id=employee_id,
            biometric_type="webauthn",
            credential_id=credential_id,
            is_active=True,
        ).with_for_update().first()

        if not biometric or not biometric.public_key:
            return jsonify({
                "success": False,
                "message": (
                    "This authenticator is not registered "
                    "to the selected employee."
                ),
            }), 403

        from .webauthn import verify_biometric_authentication

        verification = verify_biometric_authentication(
            credential=credential,
            expected_challenge=base64url_to_bytes(
                authentication_session["challenge"]
            ),
            biometric=biometric,
        )

        if not verification.get("user_verified"):
            return jsonify({
                "success": False,
                "message": (
                    "Employee identity verification was unsuccessful."
                ),
            }), 401

        biometric.sign_count = verification["new_sign_count"]

        # ====================================================
        # GET COMPANY LOCAL TIME
        # ====================================================

        now = get_company_now(company)
        attendance_date = now.date()

        attendance = AttendanceRecord.query.filter_by(
            company_id=company.id,
            user_id=employee_id,
            attendance_date=attendance_date,
        ).with_for_update().first()

        # ====================================================
        # CLOCK IN
        # ========================================================

        if action == "clock_in":

            if attendance and attendance.clock_in_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee has already clocked in today."
                    ),
                }), 409

            if attendance and attendance.clock_out_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee's attendance for today "
                        "is already completed."
                    ),
                }), 409

            # Do not overwrite a confirmed absence.
            if attendance and attendance.absence_marked_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee has already been marked absent. "
                        "Reverse the confirmed absence before recording "
                        "a clock-in."
                    ),
                }), 409

            # Prevent another shift while an overnight record is open.
            previous_attendance = get_open_overnight_attendance(
                company.id,
                employee_id,
                attendance_date,
            )

            if previous_attendance:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee still has an unfinished overnight "
                        "attendance record. Clock out of that shift before "
                        "starting another."
                    ),
                }), 409

            # ------------------------------------------------
            # GET ACTIVE EMPLOYEE SHIFT ASSIGNMENT
            # ------------------------------------------------

            assignment = StaffShiftAssignment.query.filter(
                StaffShiftAssignment.company_id == company.id,
                StaffShiftAssignment.user_id == employee_id,
                StaffShiftAssignment.effective_from <= attendance_date,
                or_(
                    StaffShiftAssignment.effective_until.is_(None),
                    StaffShiftAssignment.effective_until >= attendance_date,
                ),
            ).order_by(
                StaffShiftAssignment.effective_from.desc(),
                StaffShiftAssignment.id.desc(),
            ).with_for_update().first()

            # ------------------------------------------------
            # ENFORCE ASSIGNED BRANCH
            # ------------------------------------------------

            if (
                assignment
                and assignment.branch_id is not None
                and assignment.branch_id != branch.id
            ):

                assigned_branch = assignment.branch

                assigned_branch_name = (
                    assigned_branch.name
                    if assigned_branch
                    else "the employee's assigned branch"
                )

                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        f"This employee is assigned to {assigned_branch_name}. "
                        "Please select that branch for clock-in."
                    ),
                }), 409

            # ------------------------------------------------
            # VALIDATE ASSIGNED SHIFT
            # ------------------------------------------------

            assigned_shift = (
                assignment.shift
                if assignment
                else None
            )

            if assignment and not assigned_shift:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "The employee has an active shift assignment "
                        "without a valid shift. Please review the "
                        "employee's shift assignment."
                    ),
                }), 409

            if assigned_shift and not assigned_shift.is_active:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "The employee's assigned shift is inactive. "
                        "Please assign an active shift before clock-in."
                    ),
                }), 409

            if assigned_shift and not is_shift_working_day(
                assigned_shift,
                attendance_date,
            ):
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "The employee is not scheduled to work on this day "
                        "according to the assigned shift."
                    ),
                }), 409

            # ------------------------------------------------
            # DETERMINE ARRIVAL STATUS
            # ------------------------------------------------

            attendance_status = get_attendance_shift_status(
                assigned_shift,
                attendance_date,
                now,
            )

            # ------------------------------------------------
            # CREATE OR UPDATE ATTENDANCE RECORD
            # ------------------------------------------------

            if not attendance:

                attendance = AttendanceRecord(
                    company_id=company.id,
                    user_id=employee_id,
                    branch_id=branch.id,
                    shift_id=(
                        assigned_shift.id
                        if assigned_shift
                        else None
                    ),
                    attendance_date=attendance_date,
                    clock_in_at=now,
                    status=attendance_status,
                    arrival_status=attendance_status,
                    verification_method="webauthn",
                )

                db.session.add(attendance)
                db.session.flush()

            else:

                attendance.branch_id = branch.id

                attendance.shift_id = (
                    assigned_shift.id
                    if assigned_shift
                    else None
                )

                attendance.clock_in_at = now
                attendance.clock_out_at = None
                attendance.total_minutes = 0
                attendance.status = attendance_status
                attendance.arrival_status = attendance_status
                attendance.verification_method = "webauthn"

            # ------------------------------------------------
            # RECORD AUDIT EVENT
            # ------------------------------------------------

            record_attendance_event(
                attendance=attendance,
                employee_id=employee_id,
                initiated_by=current_user.id,
                event_type="clock_in",
                verification_method="webauthn",
                branch_id=branch.id,
            )

            success_message = (
                "Employee successfully clocked in."
            )

            if assigned_shift:
                success_message += (
                    f" Assigned shift: {assigned_shift.name}."
                )

            if attendance_status == "late":
                success_message += (
                    " The employee arrived late."
                )

        # ====================================================
        # CLOCK OUT
        # ====================================================

        else:

            # First look for today's attendance record.
            if not attendance or not attendance.clock_in_at:

                previous_attendance = get_open_overnight_attendance(
                    company.id,
                    employee_id,
                    attendance_date,
                )

                if previous_attendance:
                    attendance = previous_attendance

            if not attendance or not attendance.clock_in_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee has no open attendance record "
                        "to clock out of."
                    ),
                }), 409

            if attendance.clock_out_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "This employee has already clocked out."
                    ),
                }), 409

            # ------------------------------------------------
            # VERIFY ORIGINAL ATTENDANCE BRANCH
            # ------------------------------------------------

            if attendance.branch_id != branch.id:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "The selected terminal branch does not match "
                        "the branch where this attendance was started. "
                        "Select the original attendance branch to "
                        "complete clock-out."
                    ),
                }), 409

            # ------------------------------------------------
            # CALCULATE ATTENDANCE DURATION
            # ------------------------------------------------

            attendance.clock_in_at = make_datetime_aware(
                attendance.clock_in_at,
                company,
            )

            if now < attendance.clock_in_at:
                db.session.rollback()

                return jsonify({
                    "success": False,
                    "message": (
                        "Clock-out cannot occur before clock-in."
                    ),
                }), 409

            attendance.clock_out_at = now

            duration_seconds = (
                attendance.clock_out_at
                - attendance.clock_in_at
            ).total_seconds()

            attendance.total_minutes = max(
                0,
                int(duration_seconds // 60),
            )

            # Restore original arrival status if previously incomplete.
            attendance.status = (
                attendance.arrival_status or "present"
            )

            attendance.verification_method = "webauthn"

            # ------------------------------------------------
            # RECORD AUDIT EVENT
            # ------------------------------------------------

            record_attendance_event(
                attendance=attendance,
                employee_id=employee_id,
                initiated_by=current_user.id,
                event_type="clock_out",
                verification_method="webauthn",
                branch_id=attendance.branch_id,
            )

            success_message = (
                "Employee successfully clocked out."
            )

            if attendance.attendance_date < attendance_date:
                success_message += (
                    " Overnight attendance completed successfully."
                )

        # ====================================================
        # COMMIT
        # ====================================================

        db.session.commit()

        return jsonify({
            "success": True,
            "message": success_message,
        })

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Administrator-controlled biometric attendance failed."
        )

        return jsonify({
            "success": False,
            "message": (
                "Employee verification failed. "
                "No attendance was recorded."
            ),
        }), 400

