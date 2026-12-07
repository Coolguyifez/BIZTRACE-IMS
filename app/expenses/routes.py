
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    request,
    current_app,
    g,
    session,
)

from flask_login import login_required, current_user

from app.company_admin.decorators import company_permission_required
from app.extensions import db

from app.models import Expense, ExpenseCategory

from app.notifications.service import (
    notify_success,
    check_financial_alerts,
)

from app.utils.company_settings import (
    format_currency,
    get_company_timezone,
)

from app.utils.document_numbers import generate_expense_number

from .forms import ExpenseForm, ExpenseCategoryForm


expenses_bp = Blueprint(
    "expenses",
    __name__,
    url_prefix="/expenses",
)


# =========================================================
# BRANCH AND COMPANY-WIDE VIEW HELPERS
# =========================================================

def get_expense_company():
    """Return the currently selected company."""
    return getattr(g, "current_company", None)


def get_expense_branch():
    """Return the currently selected branch."""
    return getattr(g, "current_branch", None)


def is_company_wide_view():
    """Check whether the user is in Company-Wide View."""
    return session.get("active_view", "branch") == "company"


def require_expense_branch():
    """
    Ensure that the user is operating inside a valid branch.

    Expense creation, editing and deletion are branch-level
    operations and cannot be performed in Company-Wide View.
    """

    company = get_expense_company()
    branch = get_expense_branch()

    if not company:
        flash(
            "Please select a company first.",
            "warning",
        )

        return None, None, redirect(
            url_for("dashboard.index")
        )

    if is_company_wide_view():
        flash(
            "Select a specific branch before performing this expense operation.",
            "warning",
        )

        return company, None, redirect(
            url_for("expenses.expenses")
        )

    if not branch or branch.company_id != company.id:
        flash(
            "Please select a valid branch before performing this expense operation.",
            "warning",
        )

        return company, None, redirect(
            url_for("expenses.expenses")
        )

    return company, branch, None


def get_expense_or_404(expense_id, company_id):
    """
    Retrieve an expense belonging to the active company.

    In Branch View, restrict access to expenses belonging
    to the currently selected branch.

    In Company-Wide View, allow access to all expenses
    belonging to the active company.
    """

    query = Expense.query.filter(
        Expense.id == expense_id,
        Expense.company_id == company_id,
    )

    if not is_company_wide_view():
        branch = get_expense_branch()

        if not branch or branch.company_id != company_id:
            from flask import abort
            abort(404)

        query = query.filter(
            Expense.branch_id == branch.id
        )

    return query.first_or_404()


# =========================================================
# DATETIME HELPERS
# =========================================================

def now_utc():
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def now_company():
    """Return the current datetime in the company's timezone."""
    return datetime.now(get_company_timezone())


def ensure_utc(value):
    """
    Normalize a datetime to timezone-aware UTC.

    SQLite may return naive datetime values.
    Naive database timestamps are treated as UTC.
    """

    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def company_date_to_utc(value):
    """
    Convert a company-local date into the beginning
    of that date in UTC.
    """

    if value is None:
        return None

    company_tz = get_company_timezone()

    local_datetime = datetime.combine(
        value,
        datetime.min.time(),
    ).replace(tzinfo=company_tz)

    return local_datetime.astimezone(timezone.utc)


def company_day_boundaries(value=None):
    """
    Return the beginning and end of a company-local calendar
    day, converted to UTC.

    The end is exclusive.
    """

    company_tz = get_company_timezone()

    if value is None:
        current_company = datetime.now(company_tz)
        local_date = current_company.date()
    else:
        local_date = value

    start_company = datetime.combine(
        local_date,
        datetime.min.time(),
    ).replace(tzinfo=company_tz)

    end_company = start_company + timedelta(days=1)

    return (
        start_company.astimezone(timezone.utc),
        end_company.astimezone(timezone.utc),
    )


def company_month_boundaries(year, month):
    """Return company-local month boundaries converted to UTC."""

    company_tz = get_company_timezone()

    start_company = datetime(
        year,
        month,
        1,
        tzinfo=company_tz,
    )

    if month == 12:
        end_company = datetime(
            year + 1,
            1,
            1,
            tzinfo=company_tz,
        )
    else:
        end_company = datetime(
            year,
            month + 1,
            1,
            tzinfo=company_tz,
        )

    return (
        start_company.astimezone(timezone.utc),
        end_company.astimezone(timezone.utc),
    )


def company_year_boundaries(year):
    """Return company-local year boundaries converted to UTC."""

    company_tz = get_company_timezone()

    start_company = datetime(
        year,
        1,
        1,
        tzinfo=company_tz,
    )

    end_company = datetime(
        year + 1,
        1,
        1,
        tzinfo=company_tz,
    )

    return (
        start_company.astimezone(timezone.utc),
        end_company.astimezone(timezone.utc),
    )


def company_week_boundaries():
    """
    Return the beginning and end of the current company-local
    week. Sunday remains the first day of the week.
    """

    company_tz = get_company_timezone()

    current_company = datetime.now(company_tz)

    days_since_sunday = (
        current_company.weekday() + 1
    ) % 7

    today_start_company = current_company.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    week_start_company = (
        today_start_company
        - timedelta(days=days_since_sunday)
    )

    week_end_company = (
        week_start_company + timedelta(days=7)
    )

    return (
        week_start_company.astimezone(timezone.utc),
        week_end_company.astimezone(timezone.utc),
    )


# =========================================================
# EXPENSE DATE HELPER
# =========================================================

def get_expense_company_date(expense_date):
    """
    Get the company-local calendar date of an expense.

    Expense dates are stored as UTC datetimes.
    """

    if not expense_date:
        return None

    if isinstance(expense_date, datetime):
        return (
            ensure_utc(expense_date)
            .astimezone(get_company_timezone())
            .date()
        )

    if hasattr(expense_date, "date"):
        return expense_date.date()

    return expense_date


# =========================================================
# BRANCH-SPECIFIC FINANCIAL NOTIFICATION HELPER
# =========================================================

def run_expense_financial_alerts(expense, user_id=None):
    """
    Recalculate financial performance for the branch
    associated with the expense.

    Calculates the financial position for the company-local
    calendar day associated with the expense.

    IMPORTANT:
        branch_id is passed explicitly.

    This prevents the financial checker from accidentally
    calculating company-wide figures when an expense belongs
    to a specific branch.
    """

    company = get_expense_company()

    if not company:
        raise ValueError(
            "No active company is selected."
        )

    if expense.company_id != company.id:
        raise ValueError(
            "The expense does not belong to the active company."
        )

    if not expense.branch_id:
        raise ValueError(
            "The expense has no associated branch."
        )

    financial_date = get_expense_company_date(
        expense.expense_date
    )

    if not financial_date:
        raise ValueError(
            "The expense has no valid expense date."
        )

    start_datetime, end_datetime = company_day_boundaries(
        financial_date
    )

    current_app.logger.info(
        "BIZTRACE EXPENSE FINANCIAL ALERT: "
        "company=%s branch=%s expense=%s date=%s",
        company.id,
        expense.branch_id,
        expense.id,
        financial_date,
    )

    return check_financial_alerts(
        company_id=company.id,
        branch_id=expense.branch_id,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        user_id=user_id,
    )


# =========================================================
# BRANCH-SPECIFIC FINANCIAL ALERT FOR A DATE
# =========================================================

def run_branch_financial_alerts_for_date(
    company_id,
    branch_id,
    financial_date,
    user_id=None,
):
    """
    Recalculate financial performance for a particular
    company-local date and branch.

    Used when an expense is edited or deleted.
    """

    if not company_id or not branch_id or not financial_date:
        return None

    start_datetime, end_datetime = company_day_boundaries(
        financial_date
    )

    current_app.logger.info(
        "BIZTRACE BRANCH FINANCIAL ALERT: "
        "company=%s branch=%s date=%s",
        company_id,
        branch_id,
        financial_date,
    )

    return check_financial_alerts(
        company_id=company_id,
        branch_id=branch_id,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        user_id=user_id,
    )


# =========================================================
# EXPENSE LIST
# =========================================================

@expenses_bp.route("/")
@login_required
@company_permission_required("view_expenses")
def expenses():

    search = request.args.get(
        "q",
        "",
        type=str,
    ).strip()

    period = request.args.get(
        "period",
        "all",
        type=str,
    )

    month = request.args.get(
        "month",
        type=int,
    )

    year = request.args.get(
        "year",
        type=int,
    )

    # -----------------------------------------------------
    # ACTIVE COMPANY AND VIEW
    # -----------------------------------------------------

    company = get_expense_company()

    if not company:
        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("dashboard.index")
        )

    company_id = company.id
    company_wide = is_company_wide_view()
    branch = get_expense_branch()

    # -----------------------------------------------------
    # BASE EXPENSE QUERY
    # -----------------------------------------------------

    query = Expense.query.filter(
        Expense.company_id == company_id
    )

    # -----------------------------------------------------
    # BRANCH VIEW
    # -----------------------------------------------------

    if not company_wide:

        if not branch or branch.company_id != company_id:
            flash(
                "Please select a valid branch to view expenses.",
                "warning",
            )

            return redirect(
                url_for("dashboard.index")
            )

        query = query.filter(
            Expense.branch_id == branch.id
        )

    # -----------------------------------------------------
    # SEARCH
    # -----------------------------------------------------

    if search:
        query = query.filter(
            db.or_(
                Expense.expense_number.ilike(
                    f"%{search}%"
                ),
                Expense.description.ilike(
                    f"%{search}%"
                ),
                Expense.reference.ilike(
                    f"%{search}%"
                ),
            )
        )

    # -----------------------------------------------------
    # COMPANY-LOCAL DATE
    # -----------------------------------------------------

    current_company = now_company()

    selected_month = month or current_company.month
    selected_year = year or current_company.year

    # -----------------------------------------------------
    # PERIOD FILTER
    # -----------------------------------------------------

    if period == "daily":

        start_date, end_date = company_day_boundaries()

        query = query.filter(
            Expense.expense_date >= start_date,
            Expense.expense_date < end_date,
        )

    elif period == "weekly":

        start_date, end_date = company_week_boundaries()

        query = query.filter(
            Expense.expense_date >= start_date,
            Expense.expense_date < end_date,
        )

    elif period == "monthly":

        if not 1 <= selected_month <= 12:
            selected_month = current_company.month

        if not 2000 <= selected_year <= 2100:
            selected_year = current_company.year

        start_date, end_date = company_month_boundaries(
            selected_year,
            selected_month,
        )

        query = query.filter(
            Expense.expense_date >= start_date,
            Expense.expense_date < end_date,
        )

    elif period == "yearly":

        if not 2000 <= selected_year <= 2100:
            selected_year = current_company.year

        start_date, end_date = company_year_boundaries(
            selected_year
        )

        query = query.filter(
            Expense.expense_date >= start_date,
            Expense.expense_date < end_date,
        )

    # -----------------------------------------------------
    # RESULTS
    # -----------------------------------------------------

    expenses_list = (
        query
        .order_by(
            Expense.expense_date.desc(),
            Expense.id.desc(),
        )
        .all()
    )

    total_amount = sum(
        (
            Decimal(str(expense.amount or 0))
            for expense in expenses_list
        ),
        Decimal("0.00"),
    )

    # -----------------------------------------------------
    # YEARS
    # -----------------------------------------------------

    years = range(
        current_company.year - 5,
        current_company.year + 1,
    )

    # -----------------------------------------------------
    # RENDER
    # -----------------------------------------------------

    return render_template(
        "expenses/expenses.html",
        expenses=expenses_list,
        total_amount=total_amount,
        search=search,
        period=period,
        month=selected_month,
        year=selected_year,
        years=years,
        company_wide=company_wide,
        current_branch=branch,
    )


# =========================================================
# NEW EXPENSE
# =========================================================

@expenses_bp.route(
    "/new",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_expenses")
def new_expense():

    # -----------------------------------------------------
    # REQUIRE SELECTED BRANCH
    # -----------------------------------------------------

    company, branch, error_response = require_expense_branch()

    if error_response:
        return error_response

    form = ExpenseForm()

    # -----------------------------------------------------
    # COMPANY-WIDE EXPENSE CATEGORIES
    # -----------------------------------------------------

    categories = (
        ExpenseCategory.query
        .filter(
            ExpenseCategory.company_id == company.id
        )
        .order_by(
            ExpenseCategory.name.asc()
        )
        .all()
    )

    form.category_id.choices = [
        (category.id, category.name)
        for category in categories
    ]

    # -----------------------------------------------------
    # SAVE EXPENSE
    # -----------------------------------------------------

    if form.validate_on_submit():

        expense_date = company_date_to_utc(
            form.expense_date.data
        )

        expense = Expense(
            company_id=company.id,
            branch_id=branch.id,
            category_id=form.category_id.data,
            expense_number=generate_expense_number(),
            description=form.description.data.strip(),
            amount=form.amount.data,
            payment_method=form.payment_method.data,
            expense_date=expense_date,
            reference=(
                form.reference.data.strip()
                if form.reference.data
                else None
            ),
            notes=(
                form.notes.data.strip()
                if form.notes.data
                else None
            ),
            created_by=current_user.id,
        )

        db.session.add(expense)

        # -------------------------------------------------
        # COMMIT
        # -------------------------------------------------

        try:
            db.session.commit()

        except Exception as exc:
            db.session.rollback()

            current_app.logger.exception(
                "EXPENSE SAVE ERROR: %s",
                exc,
            )

            flash(
                "Unable to save the expense. Please try again.",
                "danger",
            )

            return render_template(
                "expenses/expense_form.html",
                form=form,
                expense=None,
                current_branch=branch,
            )

        # -------------------------------------------------
        # BRANCH-SPECIFIC EXPENSE NOTIFICATION
        # -------------------------------------------------

        try:
            notify_success(
                company_id=company.id,
                branch_id=expense.branch_id,
                title="Expense Recorded",
                message=(
                    f"Expense {expense.expense_number} "
                    f"was recorded successfully for "
                    f"{format_currency(expense.amount)}."
                ),
                notification_category="expense",
                user_id=current_user.id,
                link=url_for(
                    "expenses.view_expense",
                    expense_id=expense.id,
                ),
                reference_type="Expense",
                reference_id=expense.id,
            )

        except Exception as notification_error:
            current_app.logger.exception(
                "Expense notification failed for %s: %s",
                expense.expense_number,
                notification_error,
            )

        # -------------------------------------------------
        # BRANCH-SPECIFIC FINANCIAL ALERT
        # -------------------------------------------------

        try:
            run_expense_financial_alerts(
                expense=expense,
                user_id=current_user.id,
            )

        except Exception as financial_error:
            current_app.logger.exception(
                "Financial alert failed after creating "
                "expense %s: %s",
                expense.expense_number,
                financial_error,
            )

        flash(
            "Expense recorded successfully.",
            "success",
        )

        return redirect(
            url_for(
                "expenses.view_expense",
                expense_id=expense.id,
            )
        )

    # -----------------------------------------------------
    # RENDER FORM
    # -----------------------------------------------------

    return render_template(
        "expenses/expense_form.html",
        form=form,
        expense=None,
        current_branch=branch,
    )


# =========================================================
# VIEW EXPENSE
# =========================================================

@expenses_bp.route("/<int:expense_id>")
@login_required
@company_permission_required("view_expenses")
def view_expense(expense_id):

    company = get_expense_company()

    if not company:
        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("dashboard.index")
        )

    expense = get_expense_or_404(
        expense_id,
        company.id,
    )

    return render_template(
        "expenses/expense_view.html",
        expense=expense,
        company_wide=is_company_wide_view(),
        current_branch=get_expense_branch(),
    )


# =========================================================
# EDIT EXPENSE
# =========================================================

@expenses_bp.route(
    "/<int:expense_id>/edit",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_expenses")
def edit_expense(expense_id):

    # -----------------------------------------------------
    # REQUIRE SELECTED BRANCH
    # -----------------------------------------------------

    company, branch, error_response = require_expense_branch()

    if error_response:
        return error_response

    # -----------------------------------------------------
    # BRANCH-SCOPED EXPENSE
    # -----------------------------------------------------

    expense = get_expense_or_404(
        expense_id,
        company.id,
    )

    form = ExpenseForm()

    # -----------------------------------------------------
    # COMPANY-WIDE CATEGORIES
    # -----------------------------------------------------

    categories = (
        ExpenseCategory.query
        .filter(
            ExpenseCategory.company_id == company.id
        )
        .order_by(
            ExpenseCategory.name.asc()
        )
        .all()
    )

    form.category_id.choices = [
        (category.id, category.name)
        for category in categories
    ]

    # -----------------------------------------------------
    # GET
    # -----------------------------------------------------

    if request.method == "GET":

        form.category_id.data = expense.category_id
        form.description.data = expense.description
        form.amount.data = expense.amount
        form.payment_method.data = expense.payment_method

        if expense.expense_date:
            local_expense_date = (
                ensure_utc(expense.expense_date)
                .astimezone(get_company_timezone())
            )

            form.expense_date.data = local_expense_date.date()

        form.reference.data = expense.reference
        form.notes.data = expense.notes

    # -----------------------------------------------------
    # POST
    # -----------------------------------------------------

    if form.validate_on_submit():

        # -------------------------------------------------
        # SAVE ORIGINAL VALUES
        # -------------------------------------------------

        original_expense_date = expense.expense_date

        original_financial_date = (
            get_expense_company_date(
                original_expense_date
            )
        )

        original_branch_id = expense.branch_id

        # -------------------------------------------------
        # UPDATE EXPENSE
        # -------------------------------------------------

        expense.category_id = form.category_id.data

        expense.description = form.description.data.strip()

        expense.amount = form.amount.data

        expense.payment_method = form.payment_method.data

        expense.expense_date = company_date_to_utc(
            form.expense_date.data
        )

        expense.reference = (
            form.reference.data.strip()
            if form.reference.data
            else None
        )

        expense.notes = (
            form.notes.data.strip()
            if form.notes.data
            else None
        )

        # branch_id is deliberately not changed.
        # An expense remains assigned to its original branch.

        # -------------------------------------------------
        # COMMIT
        # -------------------------------------------------

        try:
            db.session.commit()

        except Exception as exc:
            db.session.rollback()

            current_app.logger.exception(
                "EXPENSE EDIT ERROR: %s",
                exc,
            )

            flash(
                "Unable to update the expense. Please try again.",
                "danger",
            )

            return render_template(
                "expenses/expense_form.html",
                form=form,
                expense=expense,
                current_branch=branch,
            )

        # -------------------------------------------------
        # BRANCH-SPECIFIC EXPENSE NOTIFICATION
        # -------------------------------------------------

        try:
            notify_success(
                company_id=company.id,
                branch_id=expense.branch_id,
                title="Expense Updated",
                message=(
                    f"Expense {expense.expense_number} "
                    "was updated successfully."
                ),
                notification_category="expense",
                user_id=current_user.id,
                link=url_for(
                    "expenses.view_expense",
                    expense_id=expense.id,
                ),
                reference_type="Expense",
                reference_id=expense.id,
            )

        except Exception as notification_error:
            current_app.logger.exception(
                "Expense update notification failed for %s: %s",
                expense.expense_number,
                notification_error,
            )

        # -------------------------------------------------
        # RECALCULATE NEW EXPENSE DATE
        # -------------------------------------------------

        try:
            run_expense_financial_alerts(
                expense=expense,
                user_id=current_user.id,
            )

        except Exception as financial_error:
            current_app.logger.exception(
                "Financial alert failed after updating "
                "expense %s: %s",
                expense.expense_number,
                financial_error,
            )

        # -------------------------------------------------
        # RECALCULATE ORIGINAL DATE IF DATE CHANGED
        # -------------------------------------------------

        new_financial_date = (
            get_expense_company_date(
                expense.expense_date
            )
        )

        if (
            original_financial_date
            and new_financial_date
            and original_financial_date != new_financial_date
        ):

            try:
                run_branch_financial_alerts_for_date(
                    company_id=company.id,
                    branch_id=original_branch_id,
                    financial_date=original_financial_date,
                    user_id=current_user.id,
                )

            except Exception as financial_error:
                current_app.logger.exception(
                    "Original-date financial alert failed "
                    "after updating expense %s: %s",
                    expense.expense_number,
                    financial_error,
                )

        flash(
            "Expense updated successfully.",
            "success",
        )

        return redirect(
            url_for(
                "expenses.view_expense",
                expense_id=expense.id,
            )
        )

    # -----------------------------------------------------
    # RENDER FORM
    # -----------------------------------------------------

    return render_template(
        "expenses/expense_form.html",
        form=form,
        expense=expense,
        current_branch=branch,
    )


# =========================================================
# DELETE EXPENSE
# =========================================================

@expenses_bp.route(
    "/<int:expense_id>/delete",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_expenses")
def delete_expense(expense_id):

    # -----------------------------------------------------
    # REQUIRE SELECTED BRANCH
    # -----------------------------------------------------

    company, branch, error_response = require_expense_branch()

    if error_response:
        return error_response

    # -----------------------------------------------------
    # BRANCH-SCOPED EXPENSE
    # -----------------------------------------------------

    expense = get_expense_or_404(
        expense_id,
        company.id,
    )

    # -----------------------------------------------------
    # SAVE VALUES BEFORE DELETE
    # -----------------------------------------------------

    expense_number = expense.expense_number
    expense_date = expense.expense_date
    expense_branch_id = expense.branch_id

    expense_amount = Decimal(
        str(expense.amount or 0)
    )

    financial_date = get_expense_company_date(
        expense_date
    )

    # -----------------------------------------------------
    # DELETE
    # -----------------------------------------------------

    db.session.delete(expense)

    try:
        db.session.commit()

    except Exception as exc:
        db.session.rollback()

        current_app.logger.exception(
            "EXPENSE DELETE ERROR: %s",
            exc,
        )

        flash(
            "Unable to delete the expense. Please try again.",
            "danger",
        )

        return redirect(
            url_for("expenses.expenses")
        )

    # -----------------------------------------------------
    # BRANCH-SPECIFIC EXPENSE NOTIFICATION
    # -----------------------------------------------------

    try:
        notify_success(
            company_id=company.id,
            branch_id=expense_branch_id,
            title="Expense Deleted",
            message=(
                f"Expense {expense_number} was deleted successfully. "
                f"{format_currency(expense_amount)} "
                "was removed from expenses."
            ),
            notification_category="expense",
            user_id=current_user.id,
            link=url_for("expenses.expenses"),
            reference_type="Expense",
            reference_id=expense_id,
        )

    except Exception as notification_error:
        current_app.logger.exception(
            "Expense deletion notification failed for %s: %s",
            expense_number,
            notification_error,
        )

    # -----------------------------------------------------
    # RECALCULATE BRANCH FINANCIAL POSITION
    # -----------------------------------------------------

    if financial_date:

        try:
            run_branch_financial_alerts_for_date(
                company_id=company.id,
                branch_id=expense_branch_id,
                financial_date=financial_date,
                user_id=current_user.id,
            )

        except Exception as financial_error:
            current_app.logger.exception(
                "Financial alert failed after deleting "
                "expense %s: %s",
                expense_number,
                financial_error,
            )

    flash(
        "Expense deleted successfully.",
        "success",
    )

    return redirect(
        url_for("expenses.expenses")
    )


# =========================================================
# EXPENSE CATEGORIES
# =========================================================

@expenses_bp.route(
    "/categories",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_expenses")
def categories():

    company = get_expense_company()

    if not company:
        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("dashboard.index")
        )

    form = ExpenseCategoryForm()

    # -----------------------------------------------------
    # CREATE CATEGORY
    # -----------------------------------------------------

    if form.validate_on_submit():

        category = ExpenseCategory(
            company_id=company.id,
            name=form.name.data.strip(),
            description=(
                form.description.data.strip()
                if form.description.data
                else None
            ),
        )

        db.session.add(category)

        try:
            db.session.commit()

            flash(
                "Expense category created successfully.",
                "success",
            )

            return redirect(
                url_for("expenses.categories")
            )

        except Exception as exc:
            db.session.rollback()

            current_app.logger.exception(
                "EXPENSE CATEGORY CREATE ERROR: %s",
                exc,
            )

            flash(
                "Unable to create the expense category.",
                "danger",
            )

    # -----------------------------------------------------
    # COMPANY CATEGORIES
    # -----------------------------------------------------

    categories_list = (
        ExpenseCategory.query
        .filter_by(company_id=company.id)
        .order_by(ExpenseCategory.name.asc())
        .all()
    )

    return render_template(
        "expenses/expense_categories.html",
        form=form,
        categories=categories_list,
    )


# =========================================================
# DELETE EXPENSE CATEGORY
# =========================================================

@expenses_bp.route(
    "/categories/<int:category_id>/delete",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_expenses")
def delete_category(category_id):

    company = get_expense_company()

    if not company:
        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("dashboard.index")
        )

    # -----------------------------------------------------
    # COMPANY-SCOPED CATEGORY
    # -----------------------------------------------------

    category = (
        ExpenseCategory.query
        .filter(
            ExpenseCategory.id == category_id,
            ExpenseCategory.company_id == company.id,
        )
        .first_or_404()
    )

    # -----------------------------------------------------
    # PREVENT DELETING USED CATEGORY
    # -----------------------------------------------------

    if category.expenses:
        flash(
            "This category cannot be deleted because "
            "it is already used by an expense.",
            "warning",
        )

        return redirect(
            url_for("expenses.categories")
        )

    db.session.delete(category)

    try:
        db.session.commit()

        flash(
            "Expense category deleted successfully.",
            "success",
        )

    except Exception as exc:
        db.session.rollback()

        current_app.logger.exception(
            "EXPENSE CATEGORY DELETE ERROR: %s",
            exc,
        )

        flash(
            "Unable to delete the expense category.",
            "danger",
        )

    return redirect(
        url_for("expenses.categories")
    )
