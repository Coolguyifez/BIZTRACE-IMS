
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import (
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

from app.notifications.service import (
    notify_success,
    check_financial_alerts,
)

from app.company_admin.decorators import (
    company_permission_required,
)

from app.extensions import db

from app.models import (
    Purchase,
    PurchaseItem,
    Payment,
    Product,
    Supplier,
    Branch,
    BranchStock,
    InventoryTransaction,
)

from app.utils.document_numbers import (
    generate_purchase_number,
)

from app.utils.company_settings import (
    format_currency,
)

from . import purchases_bp
from .forms import PurchaseForm


# =========================================================
# DECIMAL HELPERS
# =========================================================

QUANTITY_PRECISION = Decimal("0.001")
MONEY_PRECISION = Decimal("0.01")


def to_decimal(value, default=Decimal("0")):
    if value is None:
        return default

    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def money(value):
    value = to_decimal(value)

    if value is None:
        raise ValueError("Invalid monetary value.")

    return value.quantize(
        MONEY_PRECISION,
        rounding=ROUND_HALF_UP,
    )


def quantity_decimal(value):
    value = to_decimal(value)

    if value is None:
        raise ValueError("Invalid quantity.")

    return value.quantize(
        QUANTITY_PRECISION,
        rounding=ROUND_HALF_UP,
    )


def parse_decimal(value, default=Decimal("0")):
    if value is None:
        return default

    try:
        value = str(value).strip()

        if not value:
            return default

        return Decimal(value)

    except (InvalidOperation, ValueError, TypeError):
        return None


# =========================================================
# COMPANY AND BRANCH CONTEXT
# =========================================================

def get_purchase_company():
    return getattr(g, "current_company", None)


def is_purchase_company_wide_view(company):
    """
    Company-wide purchase access requires:
    1. Company-wide view selected.
    2. Explicit view_company permission.
    """

    if not company:
        return False

    return (
        session.get("active_view") == "company"
        and current_user.has_permission(
            "view_company",
            company=company,
        )
    )


def get_purchase_branch():
    """
    Purchases must be recorded or stock-managed
    against a specific active branch.
    """

    company = get_purchase_company()

    if not company:
        flash("Please select a company.", "warning")
        return None

    if is_purchase_company_wide_view(company):
        flash(
            "Please switch to a specific branch before recording "
            "or managing purchase stock.",
            "warning",
        )
        return None

    branch = getattr(g, "current_branch", None)

    if not branch:
        flash(
            "Please select an active branch before continuing.",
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


def get_purchase_for_current_view(purchase_id, company):
    """
    Return a purchase only when it belongs to the selected
    company's permitted purchase view.

    Company-wide view:
        All company purchases.

    Branch view:
        Purchases from the selected branch only.
    """

    if not company:
        return None

    query = Purchase.query.filter(
        Purchase.id == purchase_id,
        Purchase.company_id == company.id,
    )

    if is_purchase_company_wide_view(company):
        return query.first_or_404()

    branch = getattr(g, "current_branch", None)

    if not branch:
        return None

    if (
        branch.company_id != company.id
        or not branch.is_active
    ):
        return None

    return (
        query
        .filter(Purchase.branch_id == branch.id)
        .first_or_404()
    )


# =========================================================
# PAYMENT HELPERS
# =========================================================

def get_purchase_payment_data():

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

    for index, raw_method in enumerate(methods):

        method = (raw_method or "").strip()

        if method not in valid_methods:
            return None, "Invalid payment method."

        amount = parse_decimal(amounts[index])

        if amount is None:
            return None, (
                f"Invalid payment amount for Payment {index + 1}."
            )

        if amount < 0:
            return None, (
                f"Payment amount cannot be negative "
                f"for Payment {index + 1}."
            )

        if amount == 0:
            continue

        raw_payment_id = (
            payment_ids[index] or ""
        ).strip()

        payment_id = None

        if raw_payment_id:
            try:
                payment_id = int(raw_payment_id)
            except (ValueError, TypeError):
                return None, (
                    f"Invalid payment record for Payment {index + 1}."
                )

            if payment_id <= 0:
                return None, (
                    f"Invalid payment record for Payment {index + 1}."
                )

        bank_name = None
        account_name = None
        account_number = None

        reference = (
            references[index] or ""
        ).strip() or None

        if method == "Bank Transfer":

            bank_name = (
                bank_names[index] or ""
            ).strip() or None

            account_name = (
                account_names[index] or ""
            ).strip() or None

            account_number = (
                account_numbers[index] or ""
            ).strip() or None

        elif method == "POS":

            bank_name = (
                bank_names[index] or ""
            ).strip() or None

        payments.append({
            "id": payment_id,
            "method": method,
            "amount": money(amount),
            "bank_name": bank_name,
            "account_name": account_name,
            "account_number": account_number,
            "reference": reference,
        })

        total_paid += amount

    return payments, money(total_paid)


def calculate_payment_status(total, amount_paid):

    total = to_decimal(total)
    amount_paid = to_decimal(amount_paid)

    if total is None or amount_paid is None:
        raise ValueError("Invalid payment calculation.")

    if total <= 0:
        return "Paid"

    if amount_paid <= 0:
        return "Unpaid"

    if amount_paid >= total:
        return "Paid"

    return "Partially Paid"


# =========================================================
# PRODUCT AND SUPPLIER HELPERS
# =========================================================

def get_purchase_products():

    company = get_purchase_company()

    if not company:
        return []

    return (
        Product.query
        .filter(
            Product.company_id == company.id,
            Product.is_active.is_(True),
            Product.classification.in_([
                "standard",
                "raw_material",
            ]),
        )
        .order_by(Product.name.asc())
        .all()
    )


def get_purchase_suppliers():

    company = get_purchase_company()

    if not company:
        return []

    return (
        Supplier.query
        .filter(
            Supplier.company_id == company.id,
            Supplier.is_active.is_(True),
        )
        .order_by(Supplier.name.asc())
        .all()
    )


# =========================================================
# PURCHASE ITEM VALIDATION
# =========================================================

def validate_purchase_items(
    product_ids,
    quantities,
    unit_costs,
    manufacturing_dates,
    expiry_dates,
):

    if not product_ids:
        return None, "Please add at least one product."

    if not (
        len(product_ids)
        == len(quantities)
        == len(unit_costs)
        == len(manufacturing_dates)
        == len(expiry_dates)
    ):
        return None, "Invalid purchase item data."

    company = get_purchase_company()

    if not company:
        return None, "No active company is selected."

    items = []

    for index, product_id_raw in enumerate(product_ids):

        try:
            product_id = int(product_id_raw)
        except (TypeError, ValueError):
            return None, "Invalid product selected."

        product = (
            Product.query
            .filter(
                Product.id == product_id,
                Product.company_id == company.id,
            )
            .first()
        )

        if not product:
            return None, (
                "One of the selected products is invalid."
            )

        if not product.is_active:
            return None, f"{product.name} is inactive."

        if product.classification == "finished_good":
            return None, (
                f"{product.name} is a finished good. "
                "Finished goods must enter inventory through Production."
            )

        if product.classification == "service":
            return None, (
                f"{product.name} is a service and cannot be purchased "
                "as physical inventory."
            )

        if product.classification not in (
            "standard",
            "raw_material",
        ):
            return None, (
                f"{product.name} has an unsupported product classification."
            )

        quantity = parse_decimal(quantities[index])

        if quantity is None or quantity <= 0:
            return None, (
                f"Quantity for {product.name} must be greater than zero."
            )

        unit_cost = parse_decimal(unit_costs[index])

        if unit_cost is None or unit_cost < 0:
            return None, (
                f"Invalid unit cost for {product.name}."
            )

        manufacturing_date = None
        expiry_date = None

        manufacturing_raw = manufacturing_dates[index]
        expiry_raw = expiry_dates[index]

        if manufacturing_raw:
            try:
                manufacturing_date = datetime.strptime(
                    manufacturing_raw,
                    "%Y-%m-%d",
                ).date()
            except ValueError:
                return None, (
                    f"Invalid manufacturing date for {product.name}."
                )

        if expiry_raw:
            try:
                expiry_date = datetime.strptime(
                    expiry_raw,
                    "%Y-%m-%d",
                ).date()
            except ValueError:
                return None, (
                    f"Invalid expiry date for {product.name}."
                )

        if (
            manufacturing_date
            and expiry_date
            and expiry_date < manufacturing_date
        ):
            return None, (
                f"Expiry date for {product.name} cannot be before "
                "the manufacturing date."
            )

        quantity = quantity_decimal(quantity)
        unit_cost = money(unit_cost)

        items.append({
            "product": product,
            "quantity": quantity,
            "unit_cost": unit_cost,
            "manufacturing_date": manufacturing_date,
            "expiry_date": expiry_date,
            "discount": Decimal("0.00"),
            "tax": Decimal("0.00"),
            "total": money(quantity * unit_cost),
        })

    return items, None


# =========================================================
# DATE AND TOTAL HELPERS
# =========================================================

def validate_purchase_dates(form):

    purchase_date = form.purchase_date.data
    expected_delivery_date = form.expected_delivery_date.data

    if (
        purchase_date
        and expected_delivery_date
        and expected_delivery_date < purchase_date
    ):
        return (
            "Expected delivery date cannot be before the purchase date."
        )

    return None


def calculate_purchase_totals(items, discount, tax):

    subtotal = sum(
        (item["total"] for item in items),
        Decimal("0.00"),
    )

    discount = money(discount)
    tax = money(tax)

    total = money(subtotal - discount + tax)

    return money(subtotal), total


def render_purchase_form(
    form,
    products,
    suppliers,
    purchase=None,
):

    return render_template(
        "purchases/purchase_form.html",
        form=form,
        products=products,
        suppliers=suppliers,
        purchase=purchase,
    )


# =========================================================
# BRANCH STOCK HELPERS
# =========================================================

def get_or_create_branch_stock(
    branch,
    product,
    create=True,
):
    """
    Retrieve the stock record for a product at a branch.

    The BranchStock unique constraint on
    (branch_id, product_id) prevents duplicate records.
    """

    stock_query = (
        BranchStock.query
        .filter_by(
            branch_id=branch.id,
            product_id=product.id,
        )
    )

    stock = stock_query.with_for_update().first()

    if stock:
        return stock

    if not create:
        return None

    stock = BranchStock(
        branch_id=branch.id,
        product_id=product.id,
        quantity=Decimal("0.000"),
        reserved_quantity=Decimal("0.000"),
        branch_purchase_price=Decimal("0.00"),
    )

    db.session.add(stock)
    db.session.flush()

    return stock


def add_branch_stock(stock, quantity, unit_cost):

    quantity = quantity_decimal(quantity)
    unit_cost = money(unit_cost)

    existing_quantity = quantity_decimal(
        stock.quantity or 0
    )

    existing_cost = money(
        stock.branch_purchase_price or 0
    )

    if quantity <= 0:
        raise ValueError(
            "Stock addition must be greater than zero."
        )

    new_quantity = quantity_decimal(
        existing_quantity + quantity
    )

    if existing_quantity <= 0:

        new_cost = unit_cost

    else:

        existing_value = existing_quantity * existing_cost
        incoming_value = quantity * unit_cost

        new_cost = money(
            (existing_value + incoming_value) / new_quantity
        )

    stock.quantity = new_quantity
    stock.branch_purchase_price = new_cost


def reduce_branch_stock(stock, quantity, product_name):

    quantity = quantity_decimal(quantity)

    current_quantity = quantity_decimal(
        stock.quantity or 0
    )

    reserved_quantity = quantity_decimal(
        stock.reserved_quantity or 0
    )

    available_quantity = (
        current_quantity - reserved_quantity
    )

    if quantity <= 0:
        raise ValueError(
            "Stock reduction must be greater than zero."
        )

    if quantity > available_quantity:
        raise ValueError(
            f"Cannot reduce {product_name} by {quantity} units. "
            f"{current_quantity} units are physically in stock, "
            f"{reserved_quantity} units are reserved, and only "
            f"{available_quantity} units are available."
        )

    new_quantity = quantity_decimal(
        current_quantity - quantity
    )

    stock.quantity = new_quantity

    if new_quantity <= 0:
        stock.quantity = Decimal("0.000")
        stock.branch_purchase_price = Decimal("0.00")


def create_purchase_inventory_transaction(
    company_id,
    branch_id,
    product_id,
    transaction_type,
    quantity,
    purchase,
    notes,
    user_id,
):

    transaction = InventoryTransaction(
        company_id=company_id,
        branch_id=branch_id,
        product_id=product_id,
        transaction_type=transaction_type,
        quantity=quantity_decimal(quantity),
        reference_type="Purchase",
        reference_id=purchase.id,
        notes=notes,
        created_by=user_id,
    )

    db.session.add(transaction)

    return transaction


def aggregate_purchase_quantities(items):

    result = {}

    for item in items:

        product_id = item["product"].id

        result[product_id] = (
            result.get(
                product_id,
                Decimal("0.000"),
            )
            + quantity_decimal(item["quantity"])
        )

    return result


def aggregate_purchase_costs(items):

    totals = {}

    for item in items:

        product_id = item["product"].id
        quantity = quantity_decimal(item["quantity"])
        unit_cost = money(item["unit_cost"])

        if product_id not in totals:
            totals[product_id] = {
                "quantity": Decimal("0.000"),
                "value": Decimal("0.00"),
            }

        totals[product_id]["quantity"] += quantity
        totals[product_id]["value"] += (
            quantity * unit_cost
        )

    result = {}

    for product_id, data in totals.items():

        if data["quantity"] > 0:
            result[product_id] = money(
                data["value"] / data["quantity"]
            )

    return result


def apply_purchase_stock_changes(
    purchase,
    branch,
    old_items,
    new_items,
    company_id,
    user_id,
):

    old_quantities = {}

    for old_item in old_items:

        product_id = old_item.product_id

        old_quantities[product_id] = (
            old_quantities.get(
                product_id,
                Decimal("0.000"),
            )
            + quantity_decimal(old_item.quantity)
        )

    new_quantities = aggregate_purchase_quantities(
        new_items
    )

    new_costs = aggregate_purchase_costs(
        new_items
    )

    all_product_ids = (
        set(old_quantities.keys())
        | set(new_quantities.keys())
    )

    for product_id in sorted(all_product_ids):

        product = db.session.get(
            Product,
            product_id,
        )

        if (
            not product
            or product.company_id != company_id
            or not product.is_active
        ):
            raise ValueError(
                "A product affected by this purchase "
                "could not be verified."
            )

        if product.classification not in (
            "standard",
            "raw_material",
        ):
            raise ValueError(
                f"{product.name} is not eligible for purchase stock."
            )

        old_quantity = old_quantities.get(
            product_id,
            Decimal("0.000"),
        )

        new_quantity = new_quantities.get(
            product_id,
            Decimal("0.000"),
        )

        delta = quantity_decimal(
            new_quantity - old_quantity
        )

        if delta == 0:
            continue

        stock = get_or_create_branch_stock(
            branch=branch,
            product=product,
            create=(
                new_quantities.get(
                    product_id,
                    Decimal("0.000"),
                ) > 0
            ),
        )

        if stock is None:
            raise ValueError(
                f"No branch stock record exists for {product.name}."
            )

        if delta > 0:

            add_branch_stock(
                stock=stock,
                quantity=delta,
                unit_cost=new_costs[product_id],
            )

            create_purchase_inventory_transaction(
                company_id=company_id,
                branch_id=branch.id,
                product_id=product.id,
                transaction_type="Purchase Edit Addition",
                quantity=delta,
                purchase=purchase,
                notes=(
                    f"Additional stock of {delta} units added "
                    f"while editing purchase {purchase.purchase_number}."
                ),
                user_id=user_id,
            )

        else:

            reduction = abs(delta)

            reduce_branch_stock(
                stock=stock,
                quantity=reduction,
                product_name=product.name,
            )

            create_purchase_inventory_transaction(
                company_id=company_id,
                branch_id=branch.id,
                product_id=product.id,
                transaction_type="Purchase Edit Reduction",
                quantity=-reduction,
                purchase=purchase,
                notes=(
                    f"Stock reduced by {reduction} units "
                    f"while editing purchase {purchase.purchase_number}."
                ),
                user_id=user_id,
            )


# =========================================================
# FINANCIAL ALERT HELPER
# =========================================================

def run_purchase_financial_alerts(purchase, user_id):

    purchase_date = purchase.purchase_date

    if hasattr(purchase_date, "date"):
        financial_date = purchase_date.date()
    else:
        financial_date = purchase_date

    if not financial_date:
        return

    start_datetime = datetime.combine(
        financial_date,
        datetime.min.time(),
        tzinfo=timezone.utc,
    )

    end_datetime = (
        start_datetime
        + timedelta(days=1)
        - timedelta(microseconds=1)
    )

    check_financial_alerts(
        company_id=purchase.company_id,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        user_id=user_id,
    )


# =========================================================
# PURCHASE LIST
# =========================================================

@purchases_bp.route("/")
@login_required
@company_permission_required("view_purchases")
def purchases():

    company = get_purchase_company()

    if not company:
        flash(
            "Please select a company.",
            "warning",
        )
        return redirect(
            url_for("dashboard.dashboard")
        )

    company_wide_view = is_purchase_company_wide_view(
        company
    )

    search = request.args.get(
        "search",
        "",
        type=str,
    ).strip()

    query = Purchase.query.filter(
        Purchase.company_id == company.id
    )

    if not company_wide_view:

        branch = getattr(g, "current_branch", None)

        if (
            not branch
            or branch.company_id != company.id
            or not branch.is_active
        ):
            flash(
                "Please select a valid active branch.",
                "warning",
            )
            return redirect(
                url_for("dashboard.dashboard")
            )

        query = query.filter(
            Purchase.branch_id == branch.id
        )

    if search:
        query = query.filter(
            Purchase.purchase_number.ilike(
                f"%{search}%"
            )
        )

    purchases_list = (
        query
        .order_by(
            Purchase.purchase_date.desc(),
            Purchase.id.desc(),
        )
        .all()
    )

    return render_template(
        "purchases/purchases.html",
        purchases=purchases_list,
        search=search,
        company_wide_view=company_wide_view,
    )


# =========================================================
# NEW PURCHASE
# =========================================================

@purchases_bp.route(
    "/new",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_purchases")
def new_purchase():

    company = get_purchase_company()

    if not company:
        flash(
            "Please select a company.",
            "warning",
        )
        return redirect(
            url_for("dashboard.dashboard")
        )

    branch = get_purchase_branch()

    if not branch:
        return redirect(
            url_for("purchases.purchases")
        )

    form = PurchaseForm()

    suppliers = get_purchase_suppliers()
    products = get_purchase_products()

    form.supplier_id.choices = [
        (0, "No Supplier / Cash Purchase")
    ] + [
        (supplier.id, supplier.name)
        for supplier in suppliers
    ]

    if form.validate_on_submit():

        date_error = validate_purchase_dates(form)

        if date_error:
            flash(date_error, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        product_ids = request.form.getlist("product_id")
        quantities = request.form.getlist("quantity")
        unit_costs = request.form.getlist("unit_cost")

        manufacturing_dates = request.form.getlist(
            "manufacturing_date"
        )

        expiry_dates = request.form.getlist(
            "expiry_date"
        )

        items, error = validate_purchase_items(
            product_ids,
            quantities,
            unit_costs,
            manufacturing_dates,
            expiry_dates,
        )

        if error:
            flash(error, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        discount = money(form.discount.data or 0)
        tax = money(form.tax.data or 0)

        subtotal, total = calculate_purchase_totals(
            items,
            discount,
            tax,
        )

        if discount > subtotal:
            flash(
                "Discount cannot be greater than the purchase subtotal.",
                "danger",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        if total < 0:
            flash(
                "Purchase total cannot be negative.",
                "danger",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        payments, payment_result = get_purchase_payment_data()

        if payments is None:
            flash(payment_result, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        amount_paid = money(payment_result)

        if amount_paid > total:
            flash(
                "Total payment cannot be greater than the purchase total.",
                "warning",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
            )

        balance = money(total - amount_paid)

        supplier_id = (
            form.supplier_id.data
            if form.supplier_id.data != 0
            else None
        )

        if supplier_id is not None:

            supplier = (
                Supplier.query
                .filter_by(
                    id=supplier_id,
                    company_id=company.id,
                    is_active=True,
                )
                .first()
            )

            if not supplier:
                flash(
                    "The selected supplier is invalid.",
                    "danger",
                )
                return render_purchase_form(
                    form,
                    products,
                    suppliers,
                )

        try:

            purchase = Purchase(
                company_id=company.id,
                branch_id=branch.id,
                supplier_id=supplier_id,
                purchase_number=generate_purchase_number(),
                purchase_date=form.purchase_date.data,
                expected_delivery_date=form.expected_delivery_date.data,
                supplier_invoice_number=form.supplier_invoice_number.data,
                subtotal=subtotal,
                discount=discount,
                tax=tax,
                total=total,
                paid_amount=amount_paid,
                balance=balance,
                status="Completed",
                payment_status=calculate_payment_status(
                    total,
                    amount_paid,
                ),
                notes=form.notes.data,
                created_by=current_user.id,
            )

            db.session.add(purchase)
            db.session.flush()

            for item_data in items:

                product = item_data["product"]
                quantity = item_data["quantity"]

                purchase_item = PurchaseItem(
                    purchase_id=purchase.id,
                    product_id=product.id,
                    quantity=quantity,
                    unit_cost=item_data["unit_cost"],
                    manufacturing_date=item_data["manufacturing_date"],
                    expiry_date=item_data["expiry_date"],
                    discount=Decimal("0.00"),
                    tax=Decimal("0.00"),
                    total=item_data["total"],
                )

                db.session.add(purchase_item)

                stock = get_or_create_branch_stock(
                    branch=branch,
                    product=product,
                    create=True,
                )

                add_branch_stock(
                    stock=stock,
                    quantity=quantity,
                    unit_cost=item_data["unit_cost"],
                )

                create_purchase_inventory_transaction(
                    company_id=company.id,
                    branch_id=branch.id,
                    product_id=product.id,
                    transaction_type="Purchase",
                    quantity=quantity,
                    purchase=purchase,
                    notes=f"Purchase {purchase.purchase_number}",
                    user_id=current_user.id,
                )

            for payment_data in payments:

                payment = Payment(
                    company_id=company.id,
                    purchase_id=purchase.id,
                    amount=payment_data["amount"],
                    method=payment_data["method"],
                    bank_name=payment_data["bank_name"],
                    account_name=payment_data["account_name"],
                    account_number=payment_data["account_number"],
                    reference=payment_data["reference"],
                    notes=None,
                    created_by=current_user.id,
                )

                db.session.add(payment)

            db.session.commit()

            try:

                notify_success(
                    company_id=company.id,
                    branch_id=purchase.branch_id,
                    title="Purchase Completed",
                    message=(
                        f"Purchase {purchase.purchase_number} "
                        f"was completed successfully for "
                        f"{format_currency(total)}."
                    ),
                    notification_category="purchase",
                    user_id=current_user.id,
                    link=url_for(
                        "purchases.view_purchase",
                        purchase_id=purchase.id,
                    ),
                    reference_type="Purchase",
                    reference_id=purchase.id,
                )

                run_purchase_financial_alerts(
                    purchase=purchase,
                    user_id=current_user.id,
                )
                run_purchase_financial_alerts(
                    purchase=purchase,
                    user_id=current_user.id,
                )

            except Exception:

                current_app.logger.exception(
                    "Purchase notification processing failed."
                )

            flash(
                f"Purchase {purchase.purchase_number} "
                "completed successfully.",
                "success",
            )

            return redirect(
                url_for(
                    "purchases.view_purchase",
                    purchase_id=purchase.id,
                )
            )

        except Exception as exc:

            db.session.rollback()

            current_app.logger.exception(
                "PURCHASE SAVE ERROR"
            )

            flash(
                f"Unable to save purchase: {exc}",
                "danger",
            )

            return render_purchase_form(
                form,
                products,
                suppliers,
            )

    return render_purchase_form(
        form,
        products,
        suppliers,
    )


# =========================================================
# VIEW PURCHASE
# =========================================================

@purchases_bp.route(
    "/<int:purchase_id>"
)
@login_required
@company_permission_required("view_purchases")
def view_purchase(purchase_id):

    company = get_purchase_company()

    if not company:
        flash(
            "Please select a company.",
            "warning",
        )
        return redirect(
            url_for("dashboard.dashboard")
        )

    purchase = get_purchase_for_current_view(
        purchase_id,
        company,
    )

    if not purchase:
        flash(
            "Please select a valid branch to view this purchase.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    company_wide_view = is_purchase_company_wide_view(
        company
    )

    return render_template(
        "purchases/view_purchase.html",
        purchase=purchase,
        company_wide_view=company_wide_view,
    )


# =========================================================
# EDIT PURCHASE
# =========================================================

@purchases_bp.route(
    "/<int:purchase_id>/edit",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_purchases")
def edit_purchase(purchase_id):

    company = get_purchase_company()

    if not company:
        flash(
            "Please select a company.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    if is_purchase_company_wide_view(company):
        flash(
            "Switch to the original purchase branch before editing.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    purchase = get_purchase_for_current_view(
        purchase_id,
        company,
    )

    if not purchase:
        flash(
            "This purchase does not belong to the selected branch.",
            "danger",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    if purchase.branch_id is None:
        flash(
            "This historical purchase has no branch assignment. "
            "Its stock cannot safely be edited.",
            "warning",
        )
        return redirect(
            url_for(
                "purchases.view_purchase",
                purchase_id=purchase.id,
            )
        )

    branch = get_purchase_branch()

    if not branch:
        return redirect(
            url_for("purchases.purchases")
        )

    if branch.id != purchase.branch_id:
        flash(
            "Switch to the branch where this purchase was originally "
            "recorded before editing it.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    form = PurchaseForm(obj=purchase)

    suppliers = get_purchase_suppliers()
    products = get_purchase_products()

    form.supplier_id.choices = [
        (0, "No Supplier / Cash Purchase")
    ] + [
        (supplier.id, supplier.name)
        for supplier in suppliers
    ]

    if request.method == "GET":
        form.supplier_id.data = purchase.supplier_id or 0
        form.amount_paid.data = purchase.paid_amount or 0

    if form.validate_on_submit():

        date_error = validate_purchase_dates(form)

        if date_error:
            flash(date_error, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        product_ids = request.form.getlist("product_id")
        quantities = request.form.getlist("quantity")
        unit_costs = request.form.getlist("unit_cost")

        manufacturing_dates = request.form.getlist(
            "manufacturing_date"
        )

        expiry_dates = request.form.getlist(
            "expiry_date"
        )

        items, error = validate_purchase_items(
            product_ids,
            quantities,
            unit_costs,
            manufacturing_dates,
            expiry_dates,
        )

        if error:
            flash(error, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        discount = money(form.discount.data or 0)
        tax = money(form.tax.data or 0)

        subtotal, total = calculate_purchase_totals(
            items,
            discount,
            tax,
        )

        if discount > subtotal:
            flash(
                "Discount cannot be greater than the purchase subtotal.",
                "danger",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        if total < 0:
            flash(
                "Purchase total cannot be negative.",
                "danger",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        payments, payment_result = get_purchase_payment_data()

        if payments is None:
            flash(payment_result, "danger")
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        amount_paid = money(payment_result)

        if amount_paid > total:
            flash(
                "Total payment cannot be greater than the purchase total.",
                "warning",
            )
            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

        balance = money(total - amount_paid)

        supplier_id = (
            form.supplier_id.data
            if form.supplier_id.data != 0
            else None
        )

        if supplier_id is not None:

            supplier = (
                Supplier.query
                .filter_by(
                    id=supplier_id,
                    company_id=company.id,
                    is_active=True,
                )
                .first()
            )

            if not supplier:
                flash(
                    "The selected supplier is invalid.",
                    "danger",
                )
                return render_purchase_form(
                    form,
                    products,
                    suppliers,
                    purchase,
                )

        old_items = list(purchase.items)

        try:

            apply_purchase_stock_changes(
                purchase=purchase,
                branch=branch,
                old_items=old_items,
                new_items=items,
                company_id=company.id,
                user_id=current_user.id,
            )

            purchase.supplier_id = supplier_id
            purchase.purchase_date = form.purchase_date.data
            purchase.expected_delivery_date = form.expected_delivery_date.data
            purchase.supplier_invoice_number = form.supplier_invoice_number.data
            purchase.subtotal = subtotal
            purchase.discount = discount
            purchase.tax = tax
            purchase.total = total
            purchase.paid_amount = amount_paid
            purchase.balance = balance

            purchase.payment_status = calculate_payment_status(
                total,
                amount_paid,
            )

            purchase.notes = form.notes.data

            for old_item in old_items:
                db.session.delete(old_item)

            db.session.flush()

            for item_data in items:

                purchase_item = PurchaseItem(
                    purchase_id=purchase.id,
                    product_id=item_data["product"].id,
                    quantity=item_data["quantity"],
                    unit_cost=item_data["unit_cost"],
                    manufacturing_date=item_data["manufacturing_date"],
                    expiry_date=item_data["expiry_date"],
                    discount=Decimal("0.00"),
                    tax=Decimal("0.00"),
                    total=item_data["total"],
                )

                db.session.add(purchase_item)

            # =============================================
            # UPDATE PAYMENT RECORDS
            # =============================================

            old_payments = list(purchase.payments)

            old_payment_map = {
                payment.id: payment
                for payment in old_payments
            }

            submitted_payment_ids = set()

            for payment_data in payments:

                payment_id = payment_data["id"]

                if payment_id:

                    payment = old_payment_map.get(
                        payment_id
                    )

                    if not payment:
                        raise ValueError(
                            "Invalid payment record submitted."
                        )

                    submitted_payment_ids.add(
                        payment.id
                    )

                    payment.amount = payment_data["amount"]
                    payment.method = payment_data["method"]
                    payment.bank_name = payment_data["bank_name"]
                    payment.account_name = payment_data["account_name"]
                    payment.account_number = payment_data["account_number"]
                    payment.reference = payment_data["reference"]
                    payment.notes = None

                else:

                    payment = Payment(
                        company_id=company.id,
                        purchase_id=purchase.id,
                        amount=payment_data["amount"],
                        method=payment_data["method"],
                        bank_name=payment_data["bank_name"],
                        account_name=payment_data["account_name"],
                        account_number=payment_data["account_number"],
                        reference=payment_data["reference"],
                        notes=None,
                        created_by=current_user.id,
                    )

                    db.session.add(payment)

            for payment in old_payments:

                if payment.id not in submitted_payment_ids:
                    db.session.delete(payment)

            db.session.commit()

            try:

                notify_success(
                    company_id=company.id,
                    branch_id=purchase.branch_id,
                    title="Purchase Updated",
                    message=(
                        f"Purchase {purchase.purchase_number} "
                        "was updated successfully."
                    ),
                    notification_category="purchase",
                    user_id=current_user.id,
                    link=url_for(
                        "purchases.view_purchase",
                        purchase_id=purchase.id,
                    ),
                    reference_type="Purchase",
                    reference_id=purchase.id,
                )

                run_purchase_financial_alerts(
                    purchase=purchase,
                    user_id=current_user.id,
                )
            except Exception:

                current_app.logger.exception(
                    "Purchase update notification processing failed."
                )

            flash(
                f"Purchase {purchase.purchase_number} "
                "updated successfully.",
                "success",
            )

            return redirect(
                url_for(
                    "purchases.view_purchase",
                    purchase_id=purchase.id,
                )
            )

        except Exception as exc:

            db.session.rollback()

            current_app.logger.exception(
                "PURCHASE EDIT ERROR"
            )

            flash(
                f"Unable to update purchase: {exc}",
                "danger",
            )

            return render_purchase_form(
                form,
                products,
                suppliers,
                purchase,
            )

    return render_purchase_form(
        form,
        products,
        suppliers,
        purchase,
    )


# =========================================================
# DELETE PURCHASE
# =========================================================


@purchases_bp.route(
    "/<int:purchase_id>/delete",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_purchases")
def delete_purchase(purchase_id):

    company = get_purchase_company()

    if not company:
        flash(
            "Please select a company.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    if is_purchase_company_wide_view(company):
        flash(
            "Switch to the original purchase branch before deleting.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    purchase = get_purchase_for_current_view(
        purchase_id,
        company,
    )

    if not purchase:
        flash(
            "This purchase does not belong to the selected branch.",
            "danger",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    if purchase.branch_id is None:
        flash(
            "This historical purchase has no branch assignment. "
            "Its stock cannot safely be reversed or deleted.",
            "warning",
        )
        return redirect(
            url_for(
                "purchases.view_purchase",
                purchase_id=purchase.id,
            )
        )

    branch = get_purchase_branch()

    if not branch:
        return redirect(
            url_for("purchases.purchases")
        )

    if branch.id != purchase.branch_id:
        flash(
            "Switch to the branch where this purchase was recorded "
            "before deleting it.",
            "warning",
        )
        return redirect(
            url_for("purchases.purchases")
        )

    # Capture purchase details before deletion.
    purchase_number = purchase.purchase_number
    purchase_id = purchase.id
    purchase_branch_id = purchase.branch_id

    purchase_items = list(purchase.items)
    purchase_date = purchase.purchase_date

    try:

        quantities = {}

        for item in purchase_items:

            quantities[item.product_id] = (
                quantities.get(
                    item.product_id,
                    Decimal("0.000"),
                )
                + quantity_decimal(item.quantity)
            )

        for product_id in sorted(quantities):

            product = db.session.get(
                Product,
                product_id,
            )

            if (
                not product
                or product.company_id != company.id
            ):
                raise ValueError(
                    "A product belonging to this purchase "
                    "could not be verified."
                )

            if product.classification not in (
                "standard",
                "raw_material",
            ):
                raise ValueError(
                    f"{product.name} is no longer eligible "
                    "for purchase stock."
                )

            stock = get_or_create_branch_stock(
                branch=branch,
                product=product,
                create=False,
            )

            if not stock:
                raise ValueError(
                    f"No branch stock record exists for {product.name}. "
                    "The purchase cannot safely be reversed."
                )

            quantity = quantities[product_id]

            reduce_branch_stock(
                stock=stock,
                quantity=quantity,
                product_name=product.name,
            )

            create_purchase_inventory_transaction(
                company_id=company.id,
                branch_id=branch.id,
                product_id=product.id,
                transaction_type="Purchase Reversal",
                quantity=-quantity,
                purchase=purchase,
                notes=(
                    f"Purchase {purchase_number} deleted."
                ),
                user_id=current_user.id,
            )

        financial_date = (
            purchase_date.date()
            if hasattr(purchase_date, "date")
            else purchase_date
        )

        db.session.delete(purchase)
        db.session.commit()

        # -------------------------------------------------
        # NOTIFICATIONS AND FINANCIAL ALERTS
        # -------------------------------------------------

        try:

            notify_success(
                company_id=company.id,
                branch_id=purchase_branch_id,
                title="Purchase Deleted",
                message=(
                    f"Purchase {purchase_number} was deleted successfully "
                    "and inventory was reversed."
                ),
                notification_category="purchase",
                user_id=current_user.id,
                link=url_for("purchases.purchases"),
                reference_type="Purchase",
                reference_id=purchase_id,
            )

            # Keep financial alerts company-wide.
            if financial_date:

                start_datetime = datetime.combine(
                    financial_date,
                    datetime.min.time(),
                    tzinfo=timezone.utc,
                )

                end_datetime = (
                    start_datetime
                    + timedelta(days=1)
                    - timedelta(microseconds=1)
                )

                check_financial_alerts(
                    company_id=company.id,
                    start_datetime=start_datetime,
                    end_datetime=end_datetime,
                    user_id=current_user.id,
                )

        except Exception:

            current_app.logger.exception(
                "Purchase deletion notification processing failed."
            )

        flash(
            f"Purchase {purchase_number} deleted successfully "
            "and branch inventory was reversed.",
            "success",
        )

    except Exception as exc:

        db.session.rollback()

        current_app.logger.exception(
            "PURCHASE DELETE ERROR"
        )

        flash(
            f"Unable to delete purchase: {exc}",
            "danger",
        )

    return redirect(
        url_for("purchases.purchases")
    )
