
from app import create_app
from app.extensions import db
from app.models import (
    AttendanceSettings,
    StaffShiftAssignment,
    AttendanceRecord,
    StaffAttendanceProfile,
    CompanyMembership,
)
from app.attendance.tasks import (
    get_pending_absence_candidates,
    get_shift_cutoff,
    is_shift_working_day,
    is_employee_attendance_eligible,
)
from app.attendance.routes import get_company_now


app = create_app()

with app.app_context():

    for settings in AttendanceSettings.query.filter_by(is_enabled=True).all():

        company = settings.company

        if not company:
            continue

        now = get_company_now(company)
        today = now.date()

        print("\n======================================")
        print("COMPANY:", company.id)
        print("COMPANY ACTIVE:", company.is_active)
        print("CURRENT TIME:", now)
        print("TODAY:", today)
        print("WEEKDAY:", today.weekday())
        print("======================================")

        assignments = StaffShiftAssignment.query.filter_by(
            company_id=company.id
        ).filter(
            StaffShiftAssignment.effective_from <= today,
            db.or_(
                StaffShiftAssignment.effective_until.is_(None),
                StaffShiftAssignment.effective_until >= today,
            ),
        ).all()

        print("ACTIVE-DATE ASSIGNMENTS:", len(assignments))

        for assignment in assignments:

            shift = assignment.shift
            employee = assignment.user

            profile = StaffAttendanceProfile.query.filter_by(
                company_id=company.id,
                user_id=assignment.user_id,
                is_enabled=True,
            ).first()

            membership = CompanyMembership.query.filter_by(
                company_id=company.id,
                user_id=assignment.user_id,
                status="active",
            ).first()

            record = AttendanceRecord.query.filter_by(
                company_id=company.id,
                user_id=assignment.user_id,
                attendance_date=today,
            ).first()

            print("\n--------------------------------------")
            print("ASSIGNMENT:", assignment.id)
            print("EMPLOYEE:", employee.username if employee else assignment.user_id)
            print("BRANCH:", assignment.branch_id)
            print("SHIFT:", shift.name if shift else None)
            print("SHIFT ACTIVE:", shift.is_active if shift else None)
            print("WORKING DAYS:", shift.working_days if shift else None)

            print(
                "TODAY IS WORKING DAY:",
                is_shift_working_day(shift, today) if shift else False
            )

            print(
                "EMPLOYEE ELIGIBLE:",
                is_employee_attendance_eligible(company.id, assignment.user_id)
            )

            print("PROFILE ENABLED:", bool(profile))
            print("ACTIVE MEMBERSHIP:", bool(membership))
            print("EXISTING RECORD:", record.id if record else None)

            if shift:
                cutoff = get_shift_cutoff(shift, today, company)
                print("SHIFT CUTOFF:", cutoff)
                print("CUTOFF PASSED:", now >= cutoff)

        candidates = get_pending_absence_candidates(company, now)

        print("\nFINAL PENDING CANDIDATES:", len(candidates))

        for candidate in candidates:
            print(
                "EMPLOYEE:", candidate["employee_id"],
                "| SHIFT:", candidate["shift"].name,
                "| BRANCH:", candidate["branch_id"],
            )
