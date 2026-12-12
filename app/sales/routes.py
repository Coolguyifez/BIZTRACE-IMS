from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from collections import defaultdict
from urllib.parse import quote

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
    g,
    session,
)

from flask_login import login_required, current_user

from app.extensions import db

from app.models import (
    Product,
    Service,
    Customer,
    Company,
    Sale,
    SaleItem,
    Payment,
    InventoryTransaction,
    Branch,
    BranchStock,
)

from app.notifications.service import (
    notify_success,
    notify_low_stock,
    check_financial_alerts,
)

from app.company_admin.decorators import company_permission_required

from app.utils.document_numbers import generate_invoice_number

from app.utils.company_settings import (
    get_current_company_settings,
    get_company_timezone,
    company_now,
    format_currency,
)

from .forms import SaleForm


sales_bp = Blueprint(
    "sales",
    __name__,
    url_prefix="/sales",
)


# ============================================================
# ACTIVE COMPANY AND BRANCH HELPERS
# ============================================================

def get_sales_company():
    return getattr(g, "current_company", None)


def get_sales_company_id():
    company = get_sales_company()
    return company.id if company else None


def is_company_wide_view():
    return session.get("active_view", "branch") == "company"


def get_sales_branch():
    return getattr(g, "current_branch", None)


def require_sales_branch():

    company = get_sales_company()
    branch = get_sales_branch()

    if not company:
        flash(
            "Please select a company before accessing Sales.",
            "warning",
        )
        return None

    if is_company_wide_view():
        flash(
            "Switch to a branch view before creating or modifying a sale.",
            "warning",
        )
        return None

    if not branch:
        flash(
            "Please select an active branch.",
            "warning",
        )
        return None

    if (
        branch.company_id != company.id
        or not branch.is_active
    ):
        flash(
            "The selected branch is invalid or inactive.",
            "danger",
        )
        return None

    return branch


def sale_is_accessible(sale):

    company = get_sales_company()

    if not company or sale.company_id != company.id:
        return False

    if is_company_wide_view():
        return True

    branch = get_sales_branch()

    return bool(
        branch
        and sale.branch_id == branch.id
    )


def sale_is_manageable(sale):

    branch = require_sales_branch()

    if not branch:
        return False

    return sale.branch_id == branch.id


def get_sales_company_settings():
    return get_current_company_settings()


# ============================================================
# DECIMAL HELPERS
# ============================================================

def parse_decimal(value, default=Decimal("0.00")):

    try:

        if value is None or str(value).strip() == "":
            return default

        result = Decimal(str(value))

        if not result.is_finite():
            return None

        return result

    except (
        InvalidOperation,
        ValueError,
        TypeError,
    ):
        return None


def decimal_value(value):
    return Decimal(str(value or 0))

# ============================================================
# VAT HELPERS
# ============================================================

def calculate_sale_vat(subtotal, discount, settings):
    """
    Calculate VAT using the company's VAT settings.

    VAT is calculated on:
        Subtotal - Discount

    Existing Sale.tax is preserved and remains the
    existing charges amount.

    VAT is stored separately in Sale.vat_amount.

    When VAT is disabled, VAT is always zero.
    """

    subtotal = decimal_value(subtotal)
    discount = decimal_value(discount)

    if not settings or not settings.vat_enabled:
        return Decimal("0.00")

    percentage = decimal_value(
        settings.vat_percentage
    )

    if percentage < 0 or percentage > 100:
        raise ValueError(
            "The configured VAT percentage must be between 0 and 100."
        )

    taxable_amount = max(
        subtotal - discount,
        Decimal("0.00"),
    )

    vat_amount = (
        taxable_amount * percentage / Decimal("100")
    )

    return vat_amount.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


# ============================================================
# BRANCH STOCK HELPERS
# ============================================================

def get_branch_stock(branch_id, product_id):

    return (
        BranchStock.query
        .filter_by(
            branch_id=branch_id,
            product_id=product_id,
        )
        .first()
    )


def get_or_create_branch_stock(branch_id, product_id):
    """
    Restore stock only when the original branch assignment exists.

    Do not recreate missing assignments automatically because
    doing so could expose an unassigned product in a branch.
    """

    stock = get_branch_stock(
        branch_id,
        product_id,
    )

    if not stock:
        raise ValueError(
            "The original branch product assignment is missing. "
            "Restore the assignment before reversing this transaction."
        )

    return stock


def get_branch_available_quantity(stock):

    if not stock:
        return Decimal("0")

    quantity = decimal_value(stock.quantity)
    reserved = decimal_value(stock.reserved_quantity)

    return max(
        quantity - reserved,
        Decimal("0"),
    )


def get_branch_product_price(stock):
    """
    Use the branch selling price.

    Fall back to the company catalogue price only if the
    branch selling price has not been configured.
    """

    if stock.branch_selling_price is not None:
        return decimal_value(stock.branch_selling_price)

    return decimal_value(stock.product.selling_price)


def get_branch_product_sku(stock):

    if stock.branch_sku:
        return stock.branch_sku

    return stock.product.sku or ""


def get_branch_product_barcode(stock):

    if stock.branch_barcode:
        return stock.branch_barcode

    return stock.product.barcode or ""



def get_branch_sale_products(branch_id, company_id):
    """
    Return only active, saleable products assigned to the selected branch.

    Saleable classifications:
        - standard
        - finished_good

    Raw materials and services are excluded.
    Attach branch-specific display values without modifying
    read-only Product model properties.
    """

    branch_stocks = (
        BranchStock.query
        .join(
            Product,
            Product.id == BranchStock.product_id,
        )
        .filter(
            BranchStock.branch_id == branch_id,
            Product.company_id == company_id,
            Product.is_active.is_(True),
            Product.classification.in_([
                "standard",
                "finished_good",
            ]),
        )
        .order_by(Product.name.asc())
        .all()
    )

    products = []

    for stock in branch_stocks:

        product = stock.product

        if not product:
            continue

        quantity = decimal_value(stock.quantity)
        reserved = decimal_value(stock.reserved_quantity)

        available = max(
            quantity - reserved,
            Decimal("0"),
        )

        # Branch-specific display attributes.
        product.display_sku = (
            stock.branch_sku or product.sku or ""
        )

        product.display_barcode = (
            stock.branch_barcode or product.barcode or ""
        )

        product.display_purchase_price = (
            stock.branch_purchase_price
            if stock.branch_purchase_price is not None
            else product.purchase_price
        )

        product.display_selling_price = (
            stock.branch_selling_price
            if stock.branch_selling_price is not None
            else product.selling_price
        )

        product.display_quantity = quantity
        product.display_reserved_quantity = reserved
        product.display_available_quantity = available

        product.display_minimum_stock = decimal_value(
            stock.minimum_stock
        )

        products.append(product)

    return products

def record_inventory_transaction(
    company_id,
    branch_id,
    product_id,
    transaction_type,
    quantity,
    reference_type,
    reference_id,
    notes,
    user_id,
):

    transaction = InventoryTransaction(
        company_id=company_id,
        branch_id=branch_id,
        product_id=product_id,
        transaction_type=transaction_type,
        quantity=quantity,
        reference_type=reference_type,
        reference_id=reference_id,
        notes=notes,
        created_by=user_id,
    )

    db.session.add(transaction)

    return transaction


# ============================================================
# DATE/TIME HELPERS
# ============================================================

def company_date_to_utc_start(selected_date):

    if not selected_date:
        return None

    company_timezone = get_company_timezone()

    local_start = datetime(
        selected_date.year,
        selected_date.month,
        selected_date.day,
        0,
        0,
        0,
        tzinfo=company_timezone,
    )

    return local_start.astimezone(timezone.utc)


def company_date_to_utc_end(selected_date):

    if not selected_date:
        return None

    return company_date_to_utc_start(
        selected_date + timedelta(days=1)
    )


def company_week_start_to_utc(week_start):
    return company_date_to_utc_start(week_start)


def company_month_start_to_utc(year, month):

    selected_date = datetime(
        year,
        month,
        1,
    ).date()

    return company_date_to_utc_start(selected_date)


def company_year_start_to_utc(year):

    selected_date = datetime(
        year,
        1,
        1,
    ).date()

    return company_date_to_utc_start(selected_date)


def get_company_day_range(value):

    if isinstance(value, datetime):

        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)

        company_timezone = get_company_timezone()

        local_value = value.astimezone(company_timezone)

        selected_date = local_value.date()

    else:
        selected_date = value

    start_datetime = company_date_to_utc_start(
        selected_date
    )

    end_datetime = (
        company_date_to_utc_end(selected_date)
        - timedelta(microseconds=1)
    )

    return start_datetime, end_datetime


# ============================================================
# PAYMENT DATA
# ============================================================

def get_payment_data():

    payment_ids = request.form.getlist("payment_id")
    methods = request.form.getlist("payment_method")
    amounts = request.form.getlist("payment_amount")

    bank_names = request.form.getlist("bank_name")
    account_names = request.form.getlist("account_name")
    account_numbers = request.form.getlist("account_number")
    references = request.form.getlist("payment_reference")

    if not methods and not amounts:
        return [], Decimal("0.00")

    if len(methods) != len(amounts):
        return None, "Invalid payment information submitted."

    while len(payment_ids) < len(methods):
        payment_ids.append("")

    while len(bank_names) < len(methods):
        bank_names.append("")

    while len(account_names) < len(methods):
        account_names.append("")

    while len(account_numbers) < len(methods):
        account_numbers.append("")

    while len(references) < len(methods):
        references.append("")

    valid_methods = {
        "Cash",
        "Bank Transfer",
        "POS",
        "Card",
        "Other",
    }

    payments = []
    total_paid = Decimal("0.00")

    for index, (method, amount_value) in enumerate(
        zip(methods, amounts)
    ):

        method = method.strip()

        if method not in valid_methods:
            return None, "Invalid payment method."

        amount = parse_decimal(amount_value)

        if amount is None:
            return None, "Invalid payment amount."

        if amount < 0:
            return None, "Payment amount cannot be negative."

        if amount == 0:
            continue

        payment_id = payment_ids[index].strip()

        if payment_id:

            try:
                payment_id = int(payment_id)

            except (ValueError, TypeError):
                return None, "Invalid payment information."

        else:
            payment_id = None

        bank_name = None
        account_name = None
        account_number = None
        reference = None

        if method == "Bank Transfer":

            bank_name = bank_names[index].strip() or None
            account_name = account_names[index].strip() or None
            account_number = account_numbers[index].strip() or None
            reference = references[index].strip() or None

        elif method == "POS":

            bank_name = bank_names[index].strip() or None
            reference = references[index].strip() or None

        else:
            reference = references[index].strip() or None

        payments.append({
            "id": payment_id,
            "method": method,
            "amount": amount,
            "bank_name": bank_name,
            "account_name": account_name,
            "account_number": account_number,
            "reference": reference,
        })

        total_paid += amount

    return payments, total_paid


# ============================================================
# SALE FORM RENDER HELPER
# ============================================================

def render_sale_form(
    form,
    sale,
    products,
    services,
    customers,
    settings,
):

    return render_template(
        "sales/sale_form.html",
        form=form,
        sale=sale,
        products=products,
        services=services,
        customers=customers,
        settings=settings,
    )


# ============================================================
# NOTIFICATIONS
# ============================================================

def process_sale_notifications(
    sale,
    sale_lines,
    user_id,
):

    try:

        notify_success(
            company_id=sale.company_id,
            branch_id=sale.branch_id,
            user_id=user_id,
            title="Sale Completed",
            message=(
                f"Sale {sale.invoice_number} "
                f"was completed successfully for "
                f"{format_currency(sale.total or 0)}."
            ),
            notification_category="sale",
            link=url_for(
                "sales.view_sale",
                sale_id=sale.id,
            ),
            reference_type="Sale",
            reference_id=sale.id,
        )
    except Exception:

        current_app.logger.exception(
            "Unable to create sale success notification for %s.",
            sale.invoice_number,
        )

    checked_products = set()

    for line in sale_lines:

        if line.get("item_type") != "product":
            continue

        product = line.get("product")

        if not product or product.id in checked_products:
            continue

        checked_products.add(product.id)

        try:

            stock = get_branch_stock(
                sale.branch_id,
                product.id,
            )

            if not stock:
                continue

            quantity = decimal_value(stock.quantity)
            minimum = decimal_value(stock.minimum_stock)

            if quantity <= minimum:

                notify_low_stock(
                    product=product,
                    user_id=user_id,
                )

        except Exception:

            current_app.logger.exception(
                "Unable to process low-stock notification."
            )

    try:

        start_datetime, end_datetime = get_company_day_range(
            sale.sale_date
        )

        check_financial_alerts(
            company_id=sale.company_id,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            user_id=user_id,
        )

    except Exception:

        current_app.logger.exception(
            "Unable to process financial alerts for sale %s.",
            sale.invoice_number,
        )


def process_sale_update_notifications(
    sale,
    sale_lines,
    user_id,
):

    try:

        notify_success(
            company_id=sale.company_id,
            branch_id=sale.branch_id,
            user_id=user_id,
            title="Sale Updated",
            message=(
                f"Sale {sale.invoice_number} "
                f"was updated successfully to "
                f"{format_currency(sale.total or 0)}."
            ),
            notification_category="sale",
            link=url_for(
                "sales.view_sale",
                sale_id=sale.id,
            ),
            reference_type="Sale",
            reference_id=sale.id,
        )
    except Exception:

        current_app.logger.exception(
            "Unable to create sale update notification for %s.",
            sale.invoice_number,
        )

    checked_products = set()

    for line in sale_lines:

        if line.get("item_type") != "product":
            continue

        product = line.get("product")

        if not product or product.id in checked_products:
            continue

        checked_products.add(product.id)

        try:

            stock = get_branch_stock(
                sale.branch_id,
                product.id,
            )

            if not stock:
                continue

            if (
                decimal_value(stock.quantity)
                <= decimal_value(stock.minimum_stock)
            ):

                notify_low_stock(
                    product=product,
                    user_id=user_id,
                )

        except Exception:

            current_app.logger.exception(
                "Unable to process low-stock notification after sale edit."
            )

    try:

        start_datetime, end_datetime = get_company_day_range(
            sale.sale_date
        )

        check_financial_alerts(
            company_id=sale.company_id,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            user_id=user_id,
        )

    except Exception:

        current_app.logger.exception(
            "Unable to process financial alerts after sale edit."
        )



# ============================================================
# SALES LIST
# ============================================================

@sales_bp.route("/")
@login_required
@company_permission_required("view_sales")
def sales():

    company = get_sales_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("dashboard.dashboard"))

    search = request.args.get("q", "").strip()
    period = request.args.get("period", "all").strip().lower()
    month = request.args.get("month", "").strip()
    year = request.args.get("year", "").strip()

    # --------------------------------------------------------
    # COMPANY-WIDE VIEW
    # --------------------------------------------------------

    company_wide_view = is_company_wide_view()

    query = Sale.query.filter(
        Sale.company_id == company.id
    )

    # --------------------------------------------------------
    # BRANCH FILTER
    # --------------------------------------------------------

    if not company_wide_view:

        branch = get_sales_branch()

        if not branch:
            flash(
                "Please select an active branch.",
                "warning",
            )
            return redirect(url_for("dashboard.dashboard"))

        query = query.filter(
            Sale.branch_id == branch.id
        )

    # --------------------------------------------------------
    # SEARCH
    # --------------------------------------------------------

    if search:

        query = query.filter(
            Sale.invoice_number.ilike(f"%{search}%")
        )

    # --------------------------------------------------------
    # DATE FILTERS
    # --------------------------------------------------------

    now = company_now()

    if period == "daily":

        selected_date = request.args.get("date", "").strip()

        if selected_date:

            try:

                selected = datetime.strptime(
                    selected_date,
                    "%Y-%m-%d",
                ).date()

            except ValueError:
                selected = now.date()

        else:
            selected = now.date()

        start_date = company_date_to_utc_start(selected)
        end_date = company_date_to_utc_end(selected)

        query = query.filter(
            Sale.sale_date >= start_date,
            Sale.sale_date < end_date,
        )

    elif period == "weekly":

        selected_week = request.args.get("week", "").strip()

        if selected_week:

            try:

                week_start = datetime.strptime(
                    selected_week,
                    "%Y-%m-%d",
                ).date()

            except ValueError:

                current_date = now.date()

                week_start = current_date - timedelta(
                    days=current_date.weekday()
                )

        else:

            current_date = now.date()

            week_start = current_date - timedelta(
                days=current_date.weekday()
            )

        start_date = company_week_start_to_utc(week_start)

        end_date = company_date_to_utc_start(
            week_start + timedelta(days=7)
        )

        query = query.filter(
            Sale.sale_date >= start_date,
            Sale.sale_date < end_date,
        )

    elif period == "monthly":

        try:

            selected_month = int(month)
            selected_year = int(year)

            if not 1 <= selected_month <= 12:
                raise ValueError

            if not 2000 <= selected_year <= 2100:
                raise ValueError

        except (ValueError, TypeError):

            selected_month = now.month
            selected_year = now.year

        start_date = company_month_start_to_utc(
            selected_year,
            selected_month,
        )

        if selected_month == 12:

            end_date = company_year_start_to_utc(
                selected_year + 1
            )

        else:

            end_date = company_month_start_to_utc(
                selected_year,
                selected_month + 1,
            )

        query = query.filter(
            Sale.sale_date >= start_date,
            Sale.sale_date < end_date,
        )

    elif period == "yearly":

        try:

            selected_year = int(year)

            if not 2000 <= selected_year <= 2100:
                raise ValueError

        except (ValueError, TypeError):
            selected_year = now.year

        start_date = company_year_start_to_utc(selected_year)
        end_date = company_year_start_to_utc(selected_year + 1)

        query = query.filter(
            Sale.sale_date >= start_date,
            Sale.sale_date < end_date,
        )

    # --------------------------------------------------------
    # FETCH SALES
    # --------------------------------------------------------

    sales = (
        query
        .order_by(
            Sale.sale_date.desc(),
            Sale.id.desc(),
        )
        .all()
    )

    # --------------------------------------------------------
    # AVAILABLE YEARS
    # --------------------------------------------------------

    years = list(
        range(
            now.year - 10,
            now.year + 1,
        )
    )

    settings = get_sales_company_settings()

    # --------------------------------------------------------
    # RENDER TEMPLATE
    # --------------------------------------------------------

    return render_template(
        "sales/sales.html",
        sales=sales,
        search=search,
        period=period,
        month=month,
        year=year,
        years=years,
        settings=settings,
        company_wide_view=company_wide_view,
    )


# ============================================================
# NEW SALE
# ============================================================

@sales_bp.route(
    "/new",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("view_sales")
def new_sale():

    company = get_sales_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("dashboard.dashboard"))

    branch = require_sales_branch()

    if not branch:
        return redirect(url_for("sales.sales"))

    company_id = company.id

    form = SaleForm()

    customers = (
        Customer.query
        .filter_by(
            company_id=company_id,
            is_active=True,
        )
        .order_by(Customer.name.asc())
        .all()
    )

    products = get_branch_sale_products(
        branch_id=branch.id,
        company_id=company_id,
    )

    services = (
        Service.query
        .filter_by(
            company_id=company_id,
            is_active=True,
        )
        .order_by(Service.name.asc())
        .all()
    )

    form.customer_id.choices = [
        (0, "Walk-in Customer")
    ] + [
        (customer.id, customer.name)
        for customer in customers
    ]

    settings = get_sales_company_settings()

    if request.method == "GET":

        form.customer_id.data = 0
        form.sale_date.data = company_now().date()

    if form.validate_on_submit():

        item_types = request.form.getlist("item_type")
        item_ids = request.form.getlist("item_id")
        quantities = request.form.getlist("quantity")

        if not item_types:

            flash(
                "Please add at least one product or service.",
                "warning",
            )

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        if not (
            len(item_types) == len(item_ids) == len(quantities)
        ):

            flash(
                "Invalid item information submitted.",
                "danger",
            )

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        sale_lines = []
        subtotal = Decimal("0.00")

        requested_quantities = defaultdict(
            lambda: Decimal("0")
        )

        # ----------------------------------------------------
        # VALIDATE ITEMS
        # ----------------------------------------------------

        for item_type, item_id_value, quantity_value in zip(
            item_types,
            item_ids,
            quantities,
        ):

            item_type = item_type.strip().lower()

            if item_type not in {"product", "service"}:

                flash("Invalid sale item type.", "danger")

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

            try:

                item_id = int(item_id_value)
                quantity = Decimal(str(quantity_value))

            except (
                ValueError,
                TypeError,
                InvalidOperation,
            ):

                flash("Invalid item or quantity.", "danger")

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

            if not quantity.is_finite() or quantity <= 0:

                flash(
                    "Item quantities must be greater than zero.",
                    "warning",
                )

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

            # ------------------------------------------------
            # PRODUCT
            # ------------------------------------------------

            if item_type == "product":

                product = (
                    Product.query
                    .filter_by(
                        id=item_id,
                        company_id=company_id,
                        is_active=True,
                    )
                    .first()
                )

                if not product:

                    flash(
                        "One of the selected products could not be found.",
                        "danger",
                    )

                    return render_sale_form(
                        form, None, products, services, customers, settings
                    )

                stock = get_branch_stock(
                    branch.id,
                    product.id,
                )

                if not stock:

                    flash(
                        f"{product.name} is not assigned to this branch.",
                        "danger",
                    )

                    return render_sale_form(
                        form, None, products, services, customers, settings
                    )

                available_quantity = get_branch_available_quantity(
                    stock
                )

                requested_quantities[product.id] += quantity

                if (
                    requested_quantities[product.id]
                    > available_quantity
                ):

                    flash(
                        f"Insufficient available stock for {product.name}. "
                        f"Available stock: {available_quantity:,.3f} "
                        f"{product.unit}.",
                        "warning",
                    )

                    return render_sale_form(
                        form, None, products, services, customers, settings
                    )

                unit_price = get_branch_product_price(stock)

                line_total = quantity * unit_price

                sale_lines.append({
                    "item_type": "product",
                    "product": product,
                    "stock": stock,
                    "sku": get_branch_product_sku(stock),
                    "barcode": get_branch_product_barcode(stock),
                    "service": None,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total": line_total,
                })

                subtotal += line_total

            # ------------------------------------------------
            # SERVICE
            # ------------------------------------------------

            else:

                service = (
                    Service.query
                    .filter_by(
                        id=item_id,
                        company_id=company_id,
                        is_active=True,
                    )
                    .first()
                )

                if not service:

                    flash(
                        "One of the selected services could not be found.",
                        "danger",
                    )

                    return render_sale_form(
                        form, None, products, services, customers, settings
                    )

                unit_price = decimal_value(service.price)

                line_total = quantity * unit_price

                sale_lines.append({
                    "item_type": "service",
                    "product": None,
                    "stock": None,
                    "service": service,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total": line_total,
                })

                subtotal += line_total

        # ====================================================
        # FINANCIAL CALCULATIONS
        # ====================================================

        discount = decimal_value(form.discount.data)
        tax = decimal_value(form.tax.data)

        if discount < 0:

            flash("Discount cannot be negative.", "warning")

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        if tax < 0:

            flash("Charges cannot be negative.", "warning")

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        if discount > subtotal:

            flash(
                "Discount cannot be greater than the subtotal.",
                "warning",
            )

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        # ----------------------------------------------------
        # VAT
        # ----------------------------------------------------

        try:

            vat_amount = calculate_sale_vat(
                subtotal=subtotal,
                discount=discount,
                settings=settings,
            )

        except ValueError as error:

            flash(str(error), "danger")

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        # ----------------------------------------------------
        # TOTAL
        #
        # Subtotal - Discount + Charges + VAT
        # ----------------------------------------------------

        total = (
            subtotal
            - discount
            + tax
            + vat_amount
        )

        # ====================================================
        # PAYMENTS
        # ====================================================

        payments, payment_result = get_payment_data()

        if payments is None:

            flash(payment_result, "danger")

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        total_paid = payment_result

        # ====================================================
        # DUPLICATE PAYMENT REFERENCES
        # ====================================================

        for payment_data in payments:

            reference = payment_data.get("reference")

            if not reference:
                continue

            existing_payment = (
                Payment.query
                .filter(
                    Payment.company_id == company_id,
                    Payment.reference == reference,
                )
                .first()
            )

            if existing_payment:

                flash(
                    f"Payment reference '{reference}' already exists.",
                    "danger",
                )

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

        if total_paid > total:

            flash(
                "Total payment cannot be greater than the sale total.",
                "warning",
            )

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        balance = total - total_paid

        if total_paid <= 0:
            payment_status = "Unpaid"

        elif total_paid < total:
            payment_status = "Partially Paid"

        else:
            payment_status = "Paid"

        # ====================================================
        # CUSTOMER AND CREDIT LIMIT
        # ====================================================

        customer_id = form.customer_id.data

        if customer_id == 0:

            customer_id = None
            customer = None

        else:

            customer = (
                Customer.query
                .filter_by(
                    id=customer_id,
                    company_id=company_id,
                    is_active=True,
                )
                .first()
            )

            if not customer:

                flash("Invalid customer selected.", "danger")

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

            existing_balance = decimal_value(
                customer.opening_balance
            )

            existing_balance += sum(
                (
                    decimal_value(record.balance)
                    for record in customer.sales
                ),
                Decimal("0.00"),
            )

            credit_limit = decimal_value(customer.credit_limit)

            projected_balance = existing_balance + balance

            if balance > 0 and projected_balance > credit_limit:

                available_credit = max(
                    credit_limit - existing_balance,
                    Decimal("0.00"),
                )

                flash(
                    f"Credit limit exceeded for {customer.name}. "
                    f"Current outstanding balance: "
                    f"{format_currency(existing_balance)}. "
                    f"Available credit: "
                    f"{format_currency(available_credit)}.",
                    "danger",
                )

                return render_sale_form(
                    form, None, products, services, customers, settings
                )

        # ====================================================
        # CREATE SALE
        # ====================================================

        sale = Sale(
            company_id=company_id,
            branch_id=branch.id,
            customer_id=customer_id,
            invoice_number=generate_invoice_number(),
            sale_date=form.sale_date.data,
            subtotal=subtotal,
            discount=discount,

            # Existing charges field is preserved.
            tax=tax,

            # Separate VAT amount.
            vat_amount=vat_amount,

            total=total,
            paid_amount=total_paid,
            balance=balance,
            status="Completed",
            payment_status=payment_status,
            notes=form.notes.data.strip() if form.notes.data else None,
            created_by=current_user.id,
        )

        db.session.add(sale)
        db.session.flush()

        # ====================================================
        # SALE ITEMS AND BRANCH INVENTORY
        # ====================================================

        for line in sale_lines:

            quantity = line["quantity"]

            if line["item_type"] == "product":

                product = line["product"]
                stock = line["stock"]

                sale_item = SaleItem(
                    sale_id=sale.id,
                    item_type="product",
                    product_id=product.id,
                    service_id=None,
                    item_name=product.name,
                    item_code=line["sku"],
                    quantity=quantity,
                    unit_price=line["unit_price"],
                    unit_cost=(
                        line["stock"].branch_purchase_price
                        if line["stock"].branch_purchase_price is not None
                        else None
                    ),
                    discount=Decimal("0.00"),
                    tax=Decimal("0.00"),
                    total=line["total"],
                )

                db.session.add(sale_item)

                if decimal_value(stock.quantity) < quantity:
                    raise ValueError(
                        f"Insufficient physical stock for {product.name}."
                    )

                stock.quantity = (
                    decimal_value(stock.quantity) - quantity
                )

                record_inventory_transaction(
                    company_id=company_id,
                    branch_id=branch.id,
                    product_id=product.id,
                    transaction_type="Sale",
                    quantity=-quantity,
                    reference_type="Sale",
                    reference_id=sale.id,
                    notes=f"Sale {sale.invoice_number}",
                    user_id=current_user.id,
                )

            else:

                service = line["service"]

                sale_item = SaleItem(
                    sale_id=sale.id,
                    item_type="service",
                    product_id=None,
                    service_id=service.id,
                    item_name=service.name,
                    item_code=service.service_code,
                    quantity=quantity,
                    unit_price=line["unit_price"],
                    discount=Decimal("0.00"),
                    tax=Decimal("0.00"),
                    total=line["total"],
                )

                db.session.add(sale_item)

        # ====================================================
        # PAYMENTS
        # ====================================================

        for payment_data in payments:

            payment = Payment(
                company_id=company_id,
                branch_id=branch.id,
                sale_id=sale.id,
                amount=payment_data["amount"],
                method=payment_data["method"],
                bank_name=payment_data["bank_name"],
                account_name=payment_data["account_name"],
                account_number=payment_data["account_number"],
                reference=payment_data["reference"],
                payment_date=datetime.now(timezone.utc),
                notes=None,
                created_by=current_user.id,
            )

            db.session.add(payment)

        # ====================================================
        # COMMIT
        # ====================================================

        try:

            db.session.commit()

        except Exception as error:

            db.session.rollback()

            current_app.logger.exception(
                "Unable to complete sale."
            )

            flash(
                f"Unable to complete sale: {error}",
                "danger",
            )

            return render_sale_form(
                form, None, products, services, customers, settings
            )

        # ====================================================
        # NOTIFICATIONS
        # ====================================================

        process_sale_notifications(
            sale=sale,
            sale_lines=sale_lines,
            user_id=current_user.id,
        )

        flash(
            f"Sale {sale.invoice_number} completed successfully.",
            "success",
        )

        return redirect(
            url_for(
                "sales.view_sale",
                sale_id=sale.id,
            )
        )

    return render_sale_form(
        form,
        None,
        products,
        services,
        customers,
        settings,
    )

# ============================================================
# PUBLIC COMPANY PAGE
# ============================================================

@sales_bp.route("/company/<string:qr_code>")
def public_company(qr_code):

    company = (
        Company.query
        .filter_by(qr_code=qr_code)
        .first_or_404()
    )

    return render_template(
        "sales/public_company.html",
        company=company,
    )


# ============================================================
# VIEW SALE
# ============================================================

@sales_bp.route("/<int:sale_id>")
@login_required
@company_permission_required("view_sales")
def view_sale(sale_id):

    company = get_sales_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("sales.sales"))

    sale = (
        Sale.query
        .filter_by(
            id=sale_id,
            company_id=company.id,
        )
        .first_or_404()
    )

    if not sale_is_accessible(sale):

        flash(
            "This sale does not belong to the selected branch.",
            "danger",
        )

        return redirect(url_for("sales.sales"))

    company_record = Company.query.get_or_404(
        sale.company_id
    )

    company_url = url_for(
        "sales.public_company",
        qr_code=company_record.qr_code,
        _external=True,
    )

    qr_image_url = (
        "https://api.qrserver.com/v1/create-qr-code/"
        f"?size=100x100&data="
        f"{quote(company_url, safe='')}"
    )

    settings = get_sales_company_settings()

    return render_template(
        "sales/view_sale.html",
        sale=sale,
        company=company_record,
        company_url=company_url,
        company_settings=get_current_company_settings(),
        qr_image_url=qr_image_url,
        settings=settings,
    )


# ============================================================
# EDIT SALE
# ============================================================

@sales_bp.route(
    "/<int:sale_id>/edit",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_sales")
def edit_sale(sale_id):

    company = get_sales_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("sales.sales"))

    company_id = company.id

    sale = (
        Sale.query
        .filter_by(
            id=sale_id,
            company_id=company_id,
        )
        .first_or_404()
    )

    if not sale_is_manageable(sale):

        flash(
            "You can only edit a sale while viewing its own branch.",
            "warning",
        )

        return redirect(url_for("sales.sales"))

    branch = get_sales_branch()

    form = SaleForm()

    customers = (
        Customer.query
        .filter_by(
            company_id=company_id,
            is_active=True,
        )
        .order_by(Customer.name.asc())
        .all()
    )

    products = get_branch_sale_products(
        branch_id=branch.id,
        company_id=company_id,
    )

    services = (
        Service.query
        .filter_by(
            company_id=company_id,
            is_active=True,
        )
        .order_by(Service.name.asc())
        .all()
    )

    # Include previously sold products if their assignment
    # still exists, even if the product was subsequently made inactive.
    # This helps the user edit historical sales safely.
    existing_product_ids = {
        item.product_id
        for item in sale.items
        if item.item_type == "product" and item.product_id
    }

    loaded_product_ids = {
        product.id for product in products
    }

    missing_existing_ids = (
        existing_product_ids - loaded_product_ids
    )

    for product_id in missing_existing_ids:

        product = (
            Product.query
            .filter_by(
                id=product_id,
                company_id=company_id,
            )
            .first()
        )

        stock = get_branch_stock(
            branch.id,
            product_id,
        )

        if product and stock:

            product.display_sku = get_branch_product_sku(stock)
            product.display_barcode = get_branch_product_barcode(stock)
            product.display_selling_price = get_branch_product_price(stock)
            product.available_quantity = get_branch_available_quantity(stock)
            product.display_quantity = decimal_value(stock.quantity)
            product.display_minimum_stock = decimal_value(stock.minimum_stock)
            product.branch_stock = stock

            products.append(product)

    form.customer_id.choices = [
        (0, "Walk-in Customer")
    ] + [
        (customer.id, customer.name)
        for customer in customers
    ]

    settings = get_sales_company_settings()

    if request.method == "GET":

        form.customer_id.data = (
            sale.customer_id if sale.customer_id else 0
        )

        form.sale_date.data = (
            sale.sale_date.date()
            if hasattr(sale.sale_date, "date")
            else sale.sale_date
        )

        form.discount.data = sale.discount
        form.tax.data = sale.tax
        form.notes.data = sale.notes

    if form.validate_on_submit():

        item_types = request.form.getlist("item_type")
        item_ids = request.form.getlist("item_id")
        quantities = request.form.getlist("quantity")

        if not item_types:

            flash(
                "Please add at least one product or service.",
                "warning",
            )

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        if not (
            len(item_types) == len(item_ids) == len(quantities)
        ):

            flash(
                "Invalid item information submitted.",
                "danger",
            )

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        original_items = list(sale.items)

        original_quantities = defaultdict(
            lambda: Decimal("0")
        )

        for item in original_items:

            if item.item_type != "product" or not item.product_id:
                continue

            original_quantities[item.product_id] += decimal_value(
                item.quantity
            )

        # ----------------------------------------------------
        # VALIDATE NEW ITEMS
        # ----------------------------------------------------

        sale_lines = []
        subtotal = Decimal("0.00")

        requested_quantities = defaultdict(
            lambda: Decimal("0")
        )

        for item_type, item_id_value, quantity_value in zip(
            item_types,
            item_ids,
            quantities,
        ):

            item_type = item_type.strip().lower()

            if item_type not in {"product", "service"}:

                flash("Invalid sale item type.", "danger")

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

            try:

                item_id = int(item_id_value)
                quantity = Decimal(str(quantity_value))

            except (
                ValueError,
                TypeError,
                InvalidOperation,
            ):

                flash("Invalid item or quantity.", "danger")

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

            if not quantity.is_finite() or quantity <= 0:

                flash(
                    "Item quantities must be greater than zero.",
                    "warning",
                )

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

            # ------------------------------------------------
            # PRODUCT
            # ------------------------------------------------

            if item_type == "product":

                product = (
                    Product.query
                    .filter_by(
                        id=item_id,
                        company_id=company_id,
                        is_active=True,
                    )
                    .first()
                )

                # Existing inactive products can remain in the
                # edited sale only if they belong to the same company.
                if not product and item_id in existing_product_ids:

                    product = (
                        Product.query
                        .filter_by(
                            id=item_id,
                            company_id=company_id,
                        )
                        .first()
                    )

                if not product:

                    flash(
                        "One of the selected products could not be found.",
                        "danger",
                    )

                    return render_sale_form(
                        form, sale, products, services, customers, settings
                    )

                stock = get_branch_stock(
                    branch.id,
                    product.id,
                )

                if not stock:

                    flash(
                        f"{product.name} is not assigned to this branch. "
                        "Assign it before editing this sale.",
                        "danger",
                    )

                    return render_sale_form(
                        form, sale, products, services, customers, settings
                    )

                physical_quantity = decimal_value(stock.quantity)

                reserved_quantity = decimal_value(
                    stock.reserved_quantity
                )

                original_quantity = original_quantities.get(
                    product.id,
                    Decimal("0"),
                )

                available_for_edit = max(
                    physical_quantity
                    + original_quantity
                    - reserved_quantity,
                    Decimal("0"),
                )

                requested_quantities[product.id] += quantity

                if (
                    requested_quantities[product.id]
                    > available_for_edit
                ):

                    flash(
                        f"Insufficient available stock for {product.name}. "
                        f"Available for this sale: "
                        f"{available_for_edit:,.3f} {product.unit}.",
                        "warning",
                    )

                    return render_sale_form(
                        form, sale, products, services, customers, settings
                    )

                unit_price = get_branch_product_price(stock)

                line_total = quantity * unit_price

                sale_lines.append({
                    "item_type": "product",
                    "product": product,
                    "stock": stock,
                    "sku": get_branch_product_sku(stock),
                    "barcode": get_branch_product_barcode(stock),
                    "service": None,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total": line_total,
                })

                subtotal += line_total

            # ------------------------------------------------
            # SERVICE
            # ------------------------------------------------

            else:

                service = (
                    Service.query
                    .filter_by(
                        id=item_id,
                        company_id=company_id,
                        is_active=True,
                    )
                    .first()
                )

                if not service:

                    flash(
                        "One of the selected services could not be found.",
                        "danger",
                    )

                    return render_sale_form(
                        form, sale, products, services, customers, settings
                    )

                unit_price = decimal_value(service.price)

                line_total = quantity * unit_price

                sale_lines.append({
                    "item_type": "service",
                    "product": None,
                    "stock": None,
                    "service": service,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total": line_total,
                })

                subtotal += line_total

        # ====================================================
        # FINANCIAL CALCULATIONS
        # ====================================================

        discount = decimal_value(form.discount.data)
        tax = decimal_value(form.tax.data)

        if discount < 0:
            flash("Discount cannot be negative.", "warning")

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        if tax < 0:
            flash("Charges cannot be negative.", "warning")

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        if discount > subtotal:
            flash(
                "Discount cannot be greater than the subtotal.",
                "warning",
            )

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        # ----------------------------------------------------
        # VAT
        # ----------------------------------------------------

        try:

            vat_amount = calculate_sale_vat(
                subtotal=subtotal,
                discount=discount,
                settings=settings,
            )

        except ValueError as error:

            flash(str(error), "danger")

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        # ----------------------------------------------------
        # TOTAL
        #
        # Subtotal - Discount + Charges + VAT
        # ----------------------------------------------------

        total = (
                subtotal
                - discount
                + tax
                + vat_amount
        )
        # ====================================================
        # PAYMENTS
        # ====================================================

        payments, payment_result = get_payment_data()

        if payments is None:

            flash(payment_result, "danger")

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        total_paid = payment_result

        # ====================================================
        # EXISTING PAYMENTS
        # ====================================================

        old_payments = list(sale.payments)

        old_payment_map = {
            payment.id: payment
            for payment in old_payments
        }

        submitted_payment_ids = set()

        for payment_data in payments:

            payment_id = payment_data.get("id")

            if payment_id:

                payment = old_payment_map.get(payment_id)

                if not payment:

                    flash(
                        "Invalid payment information submitted.",
                        "danger",
                    )

                    return render_sale_form(
                        form, sale, products, services, customers, settings
                    )

                submitted_payment_ids.add(payment.id)

        # ====================================================
        # DUPLICATE PAYMENT REFERENCES
        # ====================================================

        for payment_data in payments:

            reference = payment_data.get("reference")

            if not reference:
                continue

            query = Payment.query.filter(
                Payment.company_id == company_id,
                Payment.reference == reference,
            )

            payment_id = payment_data.get("id")

            if payment_id:

                query = query.filter(
                    Payment.id != payment_id
                )

            if query.first():

                flash(
                    f"Payment reference '{reference}' already exists.",
                    "danger",
                )

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

        if total_paid > total:

            flash(
                "Total payment cannot be greater than the sale total.",
                "warning",
            )

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        balance = total - total_paid

        if total_paid <= 0:
            payment_status = "Unpaid"

        elif total_paid < total:
            payment_status = "Partially Paid"

        else:
            payment_status = "Paid"

        # ====================================================
        # CUSTOMER AND CREDIT LIMIT
        # ====================================================

        customer_id = form.customer_id.data

        if customer_id == 0:

            customer_id = None
            customer = None

        else:

            customer = (
                Customer.query
                .filter_by(
                    id=customer_id,
                    company_id=company_id,
                    is_active=True,
                )
                .first()
            )

            if not customer:

                flash("Invalid customer selected.", "danger")

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

            existing_balance = decimal_value(
                customer.opening_balance
            )

            existing_balance += sum(
                (
                    decimal_value(record.balance)
                    for record in customer.sales
                    if record.id != sale.id
                ),
                Decimal("0.00"),
            )

            credit_limit = decimal_value(customer.credit_limit)

            projected_balance = existing_balance + balance

            if balance > 0 and projected_balance > credit_limit:

                available_credit = max(
                    credit_limit - existing_balance,
                    Decimal("0.00"),
                )

                flash(
                    f"Credit limit exceeded for {customer.name}. "
                    f"Current outstanding balance: "
                    f"{format_currency(existing_balance)}. "
                    f"Available credit: "
                    f"{format_currency(available_credit)}.",
                    "danger",
                )

                return render_sale_form(
                    form, sale, products, services, customers, settings
                )

        # ====================================================
        # UPDATE SALE HEADER
        # ====================================================

        sale.customer_id = customer_id
        sale.sale_date = form.sale_date.data

        sale.subtotal = subtotal
        sale.discount = discount

        # Preserve the existing charges field.
        sale.tax = tax

        # Save VAT separately.
        sale.vat_amount = vat_amount

        sale.total = total
        sale.paid_amount = total_paid
        sale.balance = balance
        sale.payment_status = payment_status

        sale.notes = (
            form.notes.data.strip()
            if form.notes.data
            else None
        )
        # ====================================================
        # RESTORE ORIGINAL BRANCH STOCK
        # ====================================================

        try:

            original_stocks = {}

            for item in original_items:

                if (
                    item.item_type != "product"
                    or not item.product_id
                ):
                    continue

                stock = get_branch_stock(
                    sale.branch_id,
                    item.product_id,
                )

                if not stock:

                    raise ValueError(
                        f"Branch assignment for product "
                        f"'{item.item_name}' is missing. "
                        "Restore the assignment before editing this sale."
                    )

                original_stocks[item.product_id] = stock

            for item in original_items:

                if (
                    item.item_type != "product"
                    or not item.product_id
                ):
                    continue

                product = item.product

                if not product:
                    continue

                original_quantity = decimal_value(item.quantity)

                stock = original_stocks[product.id]

                stock.quantity = (
                    decimal_value(stock.quantity)
                    + original_quantity
                )

                record_inventory_transaction(
                    company_id=company_id,
                    branch_id=sale.branch_id,
                    product_id=product.id,
                    transaction_type="Sale Edit Reversal",
                    quantity=original_quantity,
                    reference_type="Sale",
                    reference_id=sale.id,
                    notes=(
                        f"Reversed previous quantity from edited sale "
                        f"{sale.invoice_number}"
                    ),
                    user_id=current_user.id,
                )

            # ------------------------------------------------
            # DELETE OLD SALE ITEMS
            # ------------------------------------------------

            for item in original_items:
                db.session.delete(item)

            db.session.flush()

            # ------------------------------------------------
            # CREATE UPDATED SALE ITEMS
            # ------------------------------------------------

            for line in sale_lines:

                quantity = line["quantity"]

                if line["item_type"] == "product":

                    product = line["product"]

                    stock = get_branch_stock(
                        sale.branch_id,
                        product.id,
                    )

                    if not stock:

                        raise ValueError(
                            f"Branch stock record is missing for {product.name}."
                        )

                    # The original stock has already been restored.
                    # Recheck available stock before deducting.
                    if (
                        get_branch_available_quantity(stock)
                        < quantity
                    ):

                        raise ValueError(
                            f"Insufficient available stock for {product.name}."
                        )

                    sale_item = SaleItem(
                        sale_id=sale.id,
                        item_type="product",
                        product_id=product.id,
                        service_id=None,
                        item_name=product.name,
                        item_code=line["sku"],
                        quantity=quantity,
                        unit_price=line["unit_price"],

                        # Preserve branch-specific historical cost.
                        unit_cost=(
                            stock.branch_purchase_price
                            if stock.branch_purchase_price is not None
                            else None
                        ),

                        discount=Decimal("0.00"),
                        tax=Decimal("0.00"),
                        total=line["total"],
                    )
                    db.session.add(sale_item)

                    stock.quantity = (
                        decimal_value(stock.quantity) - quantity
                    )

                    record_inventory_transaction(
                        company_id=company_id,
                        branch_id=sale.branch_id,
                        product_id=product.id,
                        transaction_type="Sale Edit",
                        quantity=-quantity,
                        reference_type="Sale",
                        reference_id=sale.id,
                        notes=(
                            f"Applied updated quantity to sale "
                            f"{sale.invoice_number}"
                        ),
                        user_id=current_user.id,
                    )

                else:

                    service = line["service"]

                    sale_item = SaleItem(
                        sale_id=sale.id,
                        item_type="service",
                        product_id=None,
                        service_id=service.id,
                        item_name=service.name,
                        item_code=service.service_code,
                        quantity=quantity,
                        unit_price=line["unit_price"],
                        discount=Decimal("0.00"),
                        tax=Decimal("0.00"),
                        total=line["total"],
                    )

                    db.session.add(sale_item)

            # ====================================================
            # UPDATE AND CREATE PAYMENTS
            # ====================================================

            for payment_data in payments:

                payment_id = payment_data.get("id")

                if payment_id:

                    payment = old_payment_map[payment_id]

                    payment.branch_id = sale.branch_id
                    payment.amount = payment_data["amount"]
                    payment.method = payment_data["method"]
                    payment.bank_name = payment_data["bank_name"]
                    payment.account_name = payment_data["account_name"]
                    payment.account_number = payment_data["account_number"]
                    payment.reference = payment_data["reference"]

                else:

                    payment = Payment(
                        company_id=company_id,
                        branch_id=sale.branch_id,
                        sale_id=sale.id,
                        amount=payment_data["amount"],
                        method=payment_data["method"],
                        bank_name=payment_data["bank_name"],
                        account_name=payment_data["account_name"],
                        account_number=payment_data["account_number"],
                        reference=payment_data["reference"],
                        payment_date=datetime.now(timezone.utc),
                        notes=None,
                        created_by=current_user.id,
                    )

                    db.session.add(payment)

            # ====================================================
            # DELETE REMOVED PAYMENTS
            # ====================================================

            for payment in old_payments:

                if payment.id not in submitted_payment_ids:
                    db.session.delete(payment)

            # ====================================================
            # COMMIT
            # ====================================================

            db.session.commit()

        except Exception as error:

            db.session.rollback()

            current_app.logger.exception(
                "Unable to update sale."
            )

            flash(
                f"Unable to update sale: {error}",
                "danger",
            )

            return render_sale_form(
                form, sale, products, services, customers, settings
            )

        # ====================================================
        # NOTIFICATIONS
        # ====================================================

        process_sale_update_notifications(
            sale=sale,
            sale_lines=sale_lines,
            user_id=current_user.id,
        )

        flash(
            f"Sale {sale.invoice_number} updated successfully.",
            "success",
        )

        return redirect(
            url_for(
                "sales.view_sale",
                sale_id=sale.id,
            )
        )

    return render_sale_form(
        form,
        sale,
        products,
        services,
        customers,
        settings,
    )


# ============================================================
# DELETE SALE
# ============================================================

@sales_bp.route(
    "/<int:sale_id>/delete",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_sales")
def delete_sale(sale_id):

    company = get_sales_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("sales.sales"))

    company_id = company.id

    sale = (
        Sale.query
        .filter_by(
            id=sale_id,
            company_id=company_id,
        )
        .first_or_404()
    )

    if not sale_is_manageable(sale):

        flash(
            "You can only delete a sale while viewing its own branch.",
            "warning",
        )

        return redirect(url_for("sales.sales"))

    try:

        # ----------------------------------------------------
        # VERIFY ALL ORIGINAL ASSIGNMENTS BEFORE RESTORING
        # ----------------------------------------------------

        original_stocks = {}

        for item in sale.items:

            if (
                item.item_type != "product"
                or not item.product_id
            ):
                continue

            stock = get_branch_stock(
                sale.branch_id,
                item.product_id,
            )

            if not stock:

                raise ValueError(
                    f"Branch assignment for product "
                    f"'{item.item_name}' is missing. "
                    "Restore the assignment before deleting this sale."
                )

            original_stocks[item.product_id] = stock

        # ----------------------------------------------------
        # RESTORE PRODUCT STOCK TO THE ORIGINAL BRANCH
        # ----------------------------------------------------

        for item in sale.items:

            if (
                item.item_type != "product"
                or not item.product_id
            ):
                continue

            product = item.product

            if not product:
                continue

            quantity = decimal_value(item.quantity)

            stock = original_stocks[product.id]

            stock.quantity = (
                decimal_value(stock.quantity) + quantity
            )

            record_inventory_transaction(
                company_id=company_id,
                branch_id=sale.branch_id,
                product_id=product.id,
                transaction_type="Sale Reversal",
                quantity=quantity,
                reference_type="Sale Deletion",
                reference_id=sale.id,
                notes=(
                    f"Stock restored after deleting "
                    f"{sale.invoice_number}"
                ),
                user_id=current_user.id,
            )

        invoice_number = sale.invoice_number

        db.session.delete(sale)
        db.session.commit()

        flash(
            f"Sale {invoice_number} deleted successfully.",
            "success",
        )

    except Exception as error:

        db.session.rollback()

        current_app.logger.exception(
            "Unable to delete sale %s.",
            sale_id,
        )

        flash(
            f"Unable to delete sale: {error}",
            "danger",
        )

    return redirect(
        url_for("sales.sales")
    )
