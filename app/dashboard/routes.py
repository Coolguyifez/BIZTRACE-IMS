

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from flask import (
    Blueprint,
    abort,
    g,
    render_template,
    session,
)

from flask_login import login_required, current_user

from sqlalchemy import func

from app.company_admin.decorators import (
    company_permission_required,
)

from app.extensions import db

from app.models import (
    Sale,
    Purchase,
    Expense,
    Payment,
    Product,
    Branch,
    BranchStock,
)

from app.utils.company_settings import (
    company_now,
    get_company_timezone,
)


dashboard_bp = Blueprint(
    "dashboard",
    __name__
)


# =============================================================
# DATE / TIME HELPERS
# =============================================================

def company_day_boundaries(target_date=None):
    """
    Return company-local calendar day boundaries
    converted to UTC.
    """

    company_timezone = get_company_timezone()

    if target_date is None:
        target_date = company_now().date()

    local_start = datetime.combine(
        target_date,
        datetime.min.time(),
        tzinfo=company_timezone
    )

    local_end = local_start + timedelta(days=1)

    return (
        local_start.astimezone(timezone.utc),
        local_end.astimezone(timezone.utc),
    )


def company_month_boundaries(year, month):
    """
    Return company-local month boundaries
    converted to UTC.
    """

    company_timezone = get_company_timezone()

    local_start = datetime(
        year,
        month,
        1,
        tzinfo=company_timezone
    )

    if month == 12:
        local_end = datetime(
            year + 1,
            1,
            1,
            tzinfo=company_timezone
        )
    else:
        local_end = datetime(
            year,
            month + 1,
            1,
            tzinfo=company_timezone
        )

    return (
        local_start.astimezone(timezone.utc),
        local_end.astimezone(timezone.utc),
    )


def company_year_boundaries(year):
    """
    Return company-local year boundaries
    converted to UTC.
    """

    company_timezone = get_company_timezone()

    local_start = datetime(
        year,
        1,
        1,
        tzinfo=company_timezone
    )

    local_end = datetime(
        year + 1,
        1,
        1,
        tzinfo=company_timezone
    )

    return (
        local_start.astimezone(timezone.utc),
        local_end.astimezone(timezone.utc),
    )


# =============================================================
# DASHBOARD
# =============================================================

@dashboard_bp.route("/dashboard")
@login_required
@company_permission_required("view_dashboard")
def dashboard():

    # =========================================================
    # ACTIVE COMPANY AND OPERATING VIEW
    # =========================================================

    company = getattr(
        g,
        "current_company",
        None
    )

    branch = getattr(
        g,
        "current_branch",
        None
    )

    # System Administrator does not use a company dashboard.
    if company is None:
        return render_template(
            "dashboard.html",
            user=current_user
        )

    company_id = company.id

    active_view = session.get(
        "active_view",
        "branch"
    )

    if active_view not in ("company", "branch"):
        active_view = "branch"

    # ---------------------------------------------------------
    # COMPANY-WIDE VIEW PERMISSION
    # ---------------------------------------------------------

    if active_view == "company":

        if not current_user.has_permission(
            "view_company",
            company=company
        ):
            abort(403)

        branch_view = False
        branch_id = None

    # ---------------------------------------------------------
    # BRANCH VIEW VALIDATION
    # ---------------------------------------------------------

    else:

        branch_view = True

        if branch is None:
            abort(403)

        if branch.company_id != company_id:
            abort(403)

        if not branch.is_active:
            abort(403)

        branch_id = branch.id

    # =========================================================
    # REUSABLE COMPANY / BRANCH QUERY SCOPE
    # =========================================================

    def scoped_query(model):
        """
        Apply the selected company and operating-view scope.

        Company-Wide View:
            All records belonging to the selected company,
            including records with a NULL branch_id.

        Branch View:
            Only records belonging to the selected company
            and selected branch.
        """

        query = model.query.filter(
            model.company_id == company_id
        )

        if branch_view:
            query = query.filter(
                model.branch_id == branch_id
            )

        return query

    # =========================================================
    # COMPANY DATE / TIME
    # =========================================================

    now_company = company_now()

    today = now_company.date()

    start_of_today, tomorrow = company_day_boundaries(
        today
    )

    start_of_month, start_of_next_month = (
        company_month_boundaries(
            today.year,
            today.month
        )
    )

    # =========================================================
    # REUSABLE FINANCIAL AGGREGATION HELPER
    # =========================================================

    def branch_sum(
        model,
        amount_column,
        date_column,
        start_date,
        end_date
    ):
        """
        Calculate financial totals within the selected
        company and operating view.
        """

        query = scoped_query(model)

        result = (
            query
            .with_entities(
                func.coalesce(
                    func.sum(amount_column),
                    0
                )
            )
            .filter(
                date_column >= start_date,
                date_column < end_date
            )
            .scalar()
        )

        return result or 0

    # =========================================================
    # SALES
    # =========================================================

    total_sales = branch_sum(
        Sale,
        Sale.total,
        Sale.sale_date,
        start_of_month,
        start_of_next_month
    )

    today_sales = branch_sum(
        Sale,
        Sale.total,
        Sale.sale_date,
        start_of_today,
        tomorrow
    )

    total_sales_count = (
        scoped_query(Sale)
        .filter(
            Sale.sale_date >= start_of_month,
            Sale.sale_date < start_of_next_month
        )
        .count()
    )

    # =========================================================
    # PURCHASES
    # =========================================================

    total_purchases = branch_sum(
        Purchase,
        Purchase.total,
        Purchase.purchase_date,
        start_of_month,
        start_of_next_month
    )

    today_purchases = branch_sum(
        Purchase,
        Purchase.total,
        Purchase.purchase_date,
        start_of_today,
        tomorrow
    )

    # =========================================================
    # EXPENSES
    # =========================================================

    total_expenses = branch_sum(
        Expense,
        Expense.amount,
        Expense.expense_date,
        start_of_month,
        start_of_next_month
    )

    today_expenses = branch_sum(
        Expense,
        Expense.amount,
        Expense.expense_date,
        start_of_today,
        tomorrow
    )

    # =========================================================
    # RECEIVABLES
    # =========================================================

    receivables = (
        scoped_query(Sale)
        .with_entities(
            func.coalesce(
                func.sum(Sale.balance),
                0
            )
        )
        .filter(
            Sale.balance > 0
        )
        .scalar()
        or 0
    )

    # =========================================================
    # PAYABLES
    # =========================================================

    payables = (
        scoped_query(Purchase)
        .with_entities(
            func.coalesce(
                func.sum(Purchase.balance),
                0
            )
        )
        .filter(
            Purchase.balance > 0
        )
        .scalar()
        or 0
    )

    # =========================================================
    # INVENTORY
    # =========================================================

    product_count = (
        Product.query
        .filter(
            Product.company_id == company_id,
            Product.is_active.is_(True)
        )
        .count()
    )

    # ---------------------------------------------------------
    # LOAD STOCK RECORDS
    # ---------------------------------------------------------

    stock_query = (
        BranchStock.query
        .join(BranchStock.product)
        .join(BranchStock.branch)
        .filter(
            Product.company_id == company_id,
            Product.is_active.is_(True),
            Branch.company_id == company_id,
            Branch.is_active.is_(True)
        )
    )

    if branch_view:
        stock_query = stock_query.filter(
            BranchStock.branch_id == branch_id
        )

    branch_stocks = stock_query.all()

    # ---------------------------------------------------------
    # AGGREGATE INVENTORY PER PRODUCT
    # ---------------------------------------------------------

    inventory_by_product = {}

    inventory_value = Decimal("0")

    inventory_retail_value = Decimal("0")

    for stock in branch_stocks:

        product = stock.product

        quantity = Decimal(
            str(stock.quantity or 0)
        )

        reserved_quantity = Decimal(
            str(stock.reserved_quantity or 0)
        )

        minimum_stock = Decimal(
            str(stock.minimum_stock or 0)
        )

        purchase_price = Decimal(
            str(product.purchase_price or 0)
        )

        selling_price = Decimal(
            str(product.selling_price or 0)
        )

        inventory_value += (
            quantity * purchase_price
        )

        inventory_retail_value += (
            quantity * selling_price
        )

        product_id = product.id

        if product_id not in inventory_by_product:

            inventory_by_product[product_id] = {
                "product": product,
                "quantity": Decimal("0"),
                "reserved_quantity": Decimal("0"),
                "minimum_stock": Decimal("0"),
            }

        inventory_by_product[product_id]["quantity"] += (
            quantity
        )

        inventory_by_product[product_id]["reserved_quantity"] += (
            reserved_quantity
        )

        inventory_by_product[product_id]["minimum_stock"] += (
            minimum_stock
        )

    # ---------------------------------------------------------
    # LOW-STOCK PRODUCTS
    # ---------------------------------------------------------

    low_stock_products = []

    for product_data in inventory_by_product.values():

        product = product_data["product"]

        quantity = product_data["quantity"]

        reserved_quantity = (
            product_data["reserved_quantity"]
        )

        minimum_stock = product_data["minimum_stock"]

        available_quantity = max(
            quantity - reserved_quantity,
            Decimal("0")
        )

        is_low_stock = (
            quantity <= minimum_stock
        )

        if is_low_stock:

            low_stock_products.append(
                SimpleNamespace(
                    id=product.id,
                    name=product.name,
                    sku=product.sku,
                    barcode=product.barcode,
                    unit=product.unit,
                    quantity=quantity,
                    reserved_quantity=reserved_quantity,
                    minimum_stock=minimum_stock,
                    available_quantity=available_quantity,
                    is_low_stock=is_low_stock,
                    product=product
                )
            )

    low_stock_count = len(
        low_stock_products
    )

    # =========================================================
    # SIMPLE PROFIT
    # =========================================================

    # This is not a complete accounting profit calculation.
    # Historical COGS is not available here.

    gross_profit = Decimal(
        str(total_sales)
    )

    net_result = (
        Decimal(str(total_sales))
        -
        Decimal(str(total_expenses))
    )

    # =========================================================
    # RECENT SALES
    # =========================================================

    recent_sales = (
        scoped_query(Sale)
        .order_by(
            Sale.sale_date.desc()
        )
        .limit(6)
        .all()
    )

    # =========================================================
    # RECENT PURCHASES
    # =========================================================

    recent_purchases = (
        scoped_query(Purchase)
        .order_by(
            Purchase.purchase_date.desc()
        )
        .limit(6)
        .all()
    )

    # =========================================================
    # RECENT PAYMENTS
    # =========================================================

    recent_payments = (
        scoped_query(Payment)
        .order_by(
            Payment.payment_date.desc()
        )
        .limit(6)
        .all()
    )

    # =========================================================
    # SALES AND PURCHASES CHART DATA
    # =========================================================

    chart_data = {

        "daily": {
            "labels": [],
            "sales": [],
            "purchases": []
        },

        "weekly": {
            "labels": [],
            "sales": [],
            "purchases": []
        },

        "monthly": {
            "labels": [],
            "sales": [],
            "purchases": []
        },

        "yearly": {
            "labels": [],
            "sales": [],
            "purchases": []
        }

    }

    # =========================================================
    # DAILY — LAST 7 DAYS
    # =========================================================

    for offset in range(6, -1, -1):

        chart_date = (
            today - timedelta(days=offset)
        )

        chart_start, chart_end = (
            company_day_boundaries(chart_date)
        )

        sales_amount = branch_sum(
            Sale,
            Sale.total,
            Sale.sale_date,
            chart_start,
            chart_end
        )

        purchase_amount = branch_sum(
            Purchase,
            Purchase.total,
            Purchase.purchase_date,
            chart_start,
            chart_end
        )

        chart_data["daily"]["labels"].append(
            chart_date.strftime("%a")
        )

        chart_data["daily"]["sales"].append(
            float(sales_amount)
        )

        chart_data["daily"]["purchases"].append(
            float(purchase_amount)
        )

    # =========================================================
    # WEEKLY — LAST 8 WEEKS
    # =========================================================

    current_week_start = (
        today - timedelta(days=today.weekday())
    )

    for offset in range(7, -1, -1):

        week_start_date = (
            current_week_start
            - timedelta(weeks=offset)
        )

        week_end_date = (
            week_start_date + timedelta(days=7)
        )

        week_start, _ = company_day_boundaries(
            week_start_date
        )

        week_end, _ = company_day_boundaries(
            week_end_date
        )

        sales_amount = branch_sum(
            Sale,
            Sale.total,
            Sale.sale_date,
            week_start,
            week_end
        )

        purchase_amount = branch_sum(
            Purchase,
            Purchase.total,
            Purchase.purchase_date,
            week_start,
            week_end
        )

        chart_data["weekly"]["labels"].append(
            week_start_date.strftime("%d %b")
        )

        chart_data["weekly"]["sales"].append(
            float(sales_amount)
        )

        chart_data["weekly"]["purchases"].append(
            float(purchase_amount)
        )

    # =========================================================
    # MONTHLY — LAST 12 MONTHS
    # =========================================================

    for offset in range(11, -1, -1):

        month_index = (
            today.year * 12
            + (today.month - 1)
            - offset
        )

        year = month_index // 12

        month = (month_index % 12) + 1

        month_start, month_end = (
            company_month_boundaries(
                year,
                month
            )
        )

        sales_amount = branch_sum(
            Sale,
            Sale.total,
            Sale.sale_date,
            month_start,
            month_end
        )

        purchase_amount = branch_sum(
            Purchase,
            Purchase.total,
            Purchase.purchase_date,
            month_start,
            month_end
        )

        chart_label = datetime(
            year,
            month,
            1
        ).strftime("%b %Y")

        chart_data["monthly"]["labels"].append(
            chart_label
        )

        chart_data["monthly"]["sales"].append(
            float(sales_amount)
        )

        chart_data["monthly"]["purchases"].append(
            float(purchase_amount)
        )

    # =========================================================
    # YEARLY — LAST 5 YEARS
    # =========================================================

    for offset in range(4, -1, -1):

        year = today.year - offset

        year_start, year_end = (
            company_year_boundaries(year)
        )

        sales_amount = branch_sum(
            Sale,
            Sale.total,
            Sale.sale_date,
            year_start,
            year_end
        )

        purchase_amount = branch_sum(
            Purchase,
            Purchase.total,
            Purchase.purchase_date,
            year_start,
            year_end
        )

        chart_data["yearly"]["labels"].append(
            str(year)
        )

        chart_data["yearly"]["sales"].append(
            float(sales_amount)
        )

        chart_data["yearly"]["purchases"].append(
            float(purchase_amount)
        )

    # =========================================================
    # PAYMENT SUMMARY
    # Customer payments received during current month.
    # Supplier payments are excluded.
    # =========================================================

    monthly_payments = (
        scoped_query(Payment)
        .with_entities(
            func.coalesce(
                func.sum(Payment.amount),
                0
            )
        )
        .filter(
            Payment.sale_id.isnot(None),
            Payment.payment_date >= start_of_month,
            Payment.payment_date < start_of_next_month
        )
        .scalar()
        or 0
    )

    # =========================================================
    # RENDER DASHBOARD
    # =========================================================

    return render_template(
        "dashboard.html",

        user=current_user,

        # -----------------------------------------------------
        # Operating View
        # -----------------------------------------------------

        active_view=active_view,
        is_company_wide=(not branch_view),

        # -----------------------------------------------------
        # Summary
        # -----------------------------------------------------

        today_sales=today_sales,
        total_sales=total_sales,
        total_sales_count=total_sales_count,

        today_purchases=today_purchases,
        total_purchases=total_purchases,

        today_expenses=today_expenses,
        total_expenses=total_expenses,

        receivables=receivables,
        payables=payables,

        monthly_payments=monthly_payments,

        # -----------------------------------------------------
        # Inventory
        # -----------------------------------------------------

        product_count=product_count,
        low_stock_count=low_stock_count,
        low_stock_products=low_stock_products[:5],

        inventory_value=inventory_value,
        inventory_retail_value=inventory_retail_value,

        # -----------------------------------------------------
        # Profit
        # -----------------------------------------------------

        net_result=net_result,

        # -----------------------------------------------------
        # Activity
        # -----------------------------------------------------

        recent_sales=recent_sales,
        recent_purchases=recent_purchases,
        recent_payments=recent_payments,

        # -----------------------------------------------------
        # Charts
        # -----------------------------------------------------

        chart_data=chart_data
    )


# =============================================================
# TEMPORARY COMPANY / BRANCH CONTEXT DIAGNOSTIC
# =============================================================

from flask import jsonify


@dashboard_bp.route("/debug/company-context")
@login_required
def debug_company_context():

    company = getattr(g, "current_company", None)
    branch = getattr(g, "current_branch", None)

    return jsonify({
        "company_id": company.id if company else None,
        "company_name": company.name if company else None,

        "branch_id": branch.id if branch else None,
        "branch_name": branch.name if branch else None,
    })