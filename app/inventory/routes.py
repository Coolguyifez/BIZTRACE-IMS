
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    request,
    g,
    session,
    current_app,
)

from flask_login import (
    login_required,
    current_user,
)

from sqlalchemy import or_

from app.company_admin.decorators import (
    company_permission_required,
)

from app.extensions import db

from app.models import (
    Product,
    Category,
    InventoryTransaction,
    Branch,
    BranchStock,
    StockTransfer,
    StockTransferItem,
    User,
)

from app.inventory.forms import (
    InventoryAdjustmentForm,
    InventoryReservationForm,
    StockTransferForm,
    StockTransferReceiveForm,
)

from app.utils.company_settings import (
    format_currency,
)

from app.notifications.service import (
    notify_success,
    notify_low_stock,
)


inventory_bp = Blueprint(
    "inventory",
    __name__,
    url_prefix="/inventory",
)


# =========================================================
# HELPER FUNCTIONS
# =========================================================

def decimal_value(value):
    """Safely convert a value to Decimal."""

    try:
        return Decimal(str(value or "0"))

    except (
        InvalidOperation,
        TypeError,
        ValueError,
    ):
        return Decimal("0")


def clean_notes(value):
    """Clean optional notes."""

    if value:
        value = value.strip()
        return value or None

    return None


def product_choices(products):
    """Build product choices for select fields."""

    return [
        (
            product.id,
            (
                f"{product.name} — {product.sku} "
                f"(Stock: {decimal_value(product.quantity):g}, "
                f"Available: "
                f"{decimal_value(product.available_quantity):g})"
            ),
        )
        for product in products
    ]


# =========================================================
# INVENTORY CONTEXT HELPERS
# =========================================================

def get_inventory_company():
    """Return the currently selected company."""

    return getattr(g, "current_company", None)


def get_inventory_branch():
    """Return the currently selected branch."""

    return getattr(g, "current_branch", None)


def is_company_wide_view():
    """Check whether the user is in Company-Wide View."""

    return session.get("active_view", "branch") == "company"


# =========================================================
# NOTIFICATION HELPER
# =========================================================

def send_inventory_notification(
    company_id,
    branch_id,
    title,
    message,
    user_id=None,
    link=None,
    reference_type=None,
    reference_id=None,
):
    """
    Send a branch-specific inventory notification.

    Notification failures must not undo an already committed
    inventory or transfer operation.
    """

    try:

        return notify_success(
            company_id=company_id,
            branch_id=branch_id,
            user_id=user_id,
            title=title,
            message=message,
            notification_category="inventory",
            link=link,
            reference_type=reference_type,
            reference_id=reference_id,
        )

    except Exception:

        current_app.logger.exception(
            "Inventory notification failed. "
            "Company=%s Branch=%s Title=%s",
            company_id,
            branch_id,
            title,
        )

        return None


# =========================================================
# STOCK TRANSFER HELPERS
# =========================================================

def get_transfer_or_404(transfer_id, company_id):
    """Retrieve a transfer belonging to the active company."""

    return (
        StockTransfer.query
        .filter_by(
            id=transfer_id,
            company_id=company_id,
        )
        .first_or_404()
    )


def get_branch_stock_or_none(branch_id, product_id):
    """Find a product assignment in a particular branch."""

    return (
        BranchStock.query
        .filter_by(
            branch_id=branch_id,
            product_id=product_id,
        )
        .first()
    )


def generate_transfer_number(transfer_id):
    """Generate a readable transfer number."""

    return f"TRF-{transfer_id:06d}"


def transfer_all_items_received(transfer):
    """Check whether all transfer items have been received."""

    return all(
        decimal_value(item.received_quantity)
        >= decimal_value(item.quantity)
        for item in transfer.items
    )


# =========================================================
# INVENTORY OVERVIEW
# =========================================================

@inventory_bp.route("/")
@login_required
@company_permission_required("view_inventory")
def inventory():

    search = request.args.get(
        "search",
        "",
        type=str,
    ).strip()

    category_id = request.args.get(
        "category",
        type=int,
    )

    status = request.args.get(
        "status",
        "",
        type=str,
    ).strip()

    company = get_inventory_company()

    if not company:
        flash("Please select a company first.", "warning")
        return redirect(url_for("dashboard.index"))

    company_id = company.id

    company_wide = is_company_wide_view()
    branch = get_inventory_branch()

    stock_query = (
        db.session.query(
            BranchStock,
            Product,
            Branch,
        )
        .join(
            Product,
            Product.id == BranchStock.product_id,
        )
        .join(
            Branch,
            Branch.id == BranchStock.branch_id,
        )
        .filter(
            Branch.company_id == company_id,
            Product.company_id == company_id,
            Product.is_active.is_(True),
        )
    )

    if not company_wide:

        if not branch or branch.company_id != company_id:
            flash(
                "Please select a valid branch to view inventory.",
                "warning",
            )

            return redirect(
                url_for("inventory.inventory")
            )

        stock_query = stock_query.filter(
            BranchStock.branch_id == branch.id
        )

    if category_id:

        stock_query = stock_query.filter(
            Product.category_id == category_id
        )

    if search:

        stock_query = stock_query.filter(
            or_(
                Product.name.ilike(f"%{search}%"),
                BranchStock.branch_sku.ilike(f"%{search}%"),
                BranchStock.branch_barcode.ilike(f"%{search}%"),
            )
        )

    stock_records = (
        stock_query
        .order_by(
            Product.name.asc(),
            Branch.name.asc(),
        )
        .all()
    )

    # -----------------------------------------------------
    # BUILD PRODUCT INVENTORY ROWS
    # -----------------------------------------------------

    inventory_map = {}

    for stock, product, stock_branch in stock_records:

        quantity = decimal_value(stock.quantity)
        reserved = decimal_value(stock.reserved_quantity)
        minimum_stock = decimal_value(stock.minimum_stock)

        purchase_price = decimal_value(
            stock.branch_purchase_price
        )

        selling_price = decimal_value(
            stock.branch_selling_price
        )

        stock_value = quantity * purchase_price

        if product.id not in inventory_map:

            inventory_map[product.id] = {
                "product": product,
                "quantity": Decimal("0"),
                "reserved": Decimal("0"),
                "minimum_stock": Decimal("0"),
                "stock_value": Decimal("0"),
                "purchase_value": Decimal("0"),
                "selling_value": Decimal("0"),
                "selling_quantity": Decimal("0"),
                "skus": set(),
                "barcodes": set(),
                "branches": set(),
            }

        row = inventory_map[product.id]

        row["quantity"] += quantity
        row["reserved"] += reserved
        row["minimum_stock"] += minimum_stock
        row["stock_value"] += stock_value
        row["purchase_value"] += stock_value

        if selling_price > 0 and quantity > 0:

            row["selling_value"] += (
                selling_price * quantity
            )

            row["selling_quantity"] += quantity

        if stock.branch_sku:
            row["skus"].add(stock.branch_sku)

        if stock.branch_barcode:
            row["barcodes"].add(stock.branch_barcode)

        if stock_branch:
            row["branches"].add(stock_branch.name)

    # -----------------------------------------------------
    # PREPARE DISPLAY OBJECTS
    # -----------------------------------------------------

    all_products = []

    for row in inventory_map.values():

        product = row["product"]

        physical = row["quantity"]
        reserved = row["reserved"]

        available = max(
            physical - reserved,
            Decimal("0"),
        )

        minimum_stock = row["minimum_stock"]

        is_out_of_stock = physical <= 0

        is_low_stock = (
            physical > 0
            and physical <= minimum_stock
        )

        skus = row["skus"]
        barcodes = row["barcodes"]
        branches = row["branches"]

        display_sku = (
            next(iter(skus))
            if len(skus) == 1
            else "Multiple" if len(skus) > 1
            else "—"
        )

        display_barcode = (
            next(iter(barcodes))
            if len(barcodes) == 1
            else "Multiple" if len(barcodes) > 1
            else "—"
        )

        display_branch_name = (
            ", ".join(sorted(branches))
            if branches
            else None
        )

        display_purchase_price = (
            row["stock_value"] / physical
            if physical > 0
            else Decimal("0")
        )

        display_selling_price = (
            row["selling_value"] / row["selling_quantity"]
            if row["selling_quantity"] > 0
            else Decimal("0")
        )

        product.display_sku = display_sku
        product.display_barcode = display_barcode
        product.display_branch_name = display_branch_name

        product.display_purchase_price = (
            display_purchase_price
        )

        product.display_selling_price = (
            display_selling_price
        )

        product.display_quantity = physical
        product.display_reserved_quantity = reserved
        product.display_available_quantity = available
        product.display_minimum_stock = minimum_stock
        product.display_stock_value = row["stock_value"]
        product.display_is_low_stock = is_low_stock
        product.display_is_out_of_stock = is_out_of_stock

        all_products.append(product)

    # -----------------------------------------------------
    # INVENTORY STATISTICS
    # -----------------------------------------------------

    total_products = len(all_products)

    total_units = sum(
        (
            product.display_quantity
            for product in all_products
        ),
        Decimal("0"),
    )

    total_reserved = sum(
        (
            product.display_reserved_quantity
            for product in all_products
        ),
        Decimal("0"),
    )

    total_available = sum(
        (
            product.display_available_quantity
            for product in all_products
        ),
        Decimal("0"),
    )

    total_stock_value = sum(
        (
            product.display_stock_value
            for product in all_products
        ),
        Decimal("0"),
    )

    low_stock_count = sum(
        1
        for product in all_products
        if product.display_is_low_stock
    )

    out_of_stock_count = sum(
        1
        for product in all_products
        if product.display_is_out_of_stock
    )

    reserved_products_count = sum(
        1
        for product in all_products
        if product.display_reserved_quantity > 0
    )

    # -----------------------------------------------------
    # STATUS FILTER
    # -----------------------------------------------------

    products = all_products

    if status == "out":

        products = [
            product
            for product in products
            if product.display_is_out_of_stock
        ]

    elif status == "low":

        products = [
            product
            for product in products
            if product.display_is_low_stock
        ]

    elif status == "in":

        products = [
            product
            for product in products
            if (
                product.display_quantity > 0
                and not product.display_is_low_stock
            )
        ]

    elif status == "reserved":

        products = [
            product
            for product in products
            if product.display_reserved_quantity > 0
        ]

    elif status == "available":

        products = [
            product
            for product in products
            if product.display_available_quantity > 0
        ]

    # -----------------------------------------------------
    # CATEGORIES
    # -----------------------------------------------------

    categories = (
        Category.query
        .filter_by(company_id=company_id)
        .order_by(Category.name.asc())
        .all()
    )

    return render_template(
        "inventory/inventory.html",
        products=products,
        categories=categories,
        search=search,
        selected_category=category_id,
        selected_status=status,
        total_products=total_products,
        total_units=total_units,
        total_reserved=total_reserved,
        total_available=total_available,
        total_stock_value=total_stock_value,
        low_stock_count=low_stock_count,
        out_of_stock_count=out_of_stock_count,
        reserved_products_count=reserved_products_count,
        company_wide=company_wide,
        current_branch=branch,
        format_currency=format_currency,
    )


# =========================================================
# STOCK ADJUSTMENT
# =========================================================

@inventory_bp.route(
    "/adjust",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_inventory")
def adjust_stock():

    form = InventoryAdjustmentForm()

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:

        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    if is_company_wide_view():

        flash(
            "Select a specific branch before adjusting stock.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    if not branch or branch.company_id != company.id:

        flash(
            "Please select a valid branch before adjusting stock.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    branch_stocks = (
        BranchStock.query
        .join(
            Product,
            Product.id == BranchStock.product_id,
        )
        .filter(
            BranchStock.branch_id == branch.id,
            Product.company_id == company.id,
            Product.is_active.is_(True),
        )
        .join(
            Branch,
            Branch.id == BranchStock.branch_id,
        )
        .order_by(Product.name.asc())
        .all()
    )

    form.product_id.choices = [
        (
            stock.product_id,
            (
                f"{stock.product.name} "
                f"({stock.branch_sku or 'No branch SKU'})"
            ),
        )
        for stock in branch_stocks
    ]

    preselected_product = request.args.get(
        "product",
        type=int,
    )

    available_product_ids = {
        stock.product_id
        for stock in branch_stocks
    }

    if (
        request.method == "GET"
        and preselected_product
        and preselected_product in available_product_ids
    ):
        form.product_id.data = preselected_product

    if form.validate_on_submit():

        stock = (
            db.session.query(BranchStock)
            .join(
                Product,
                Product.id == BranchStock.product_id,
            )
            .filter(
                BranchStock.product_id == form.product_id.data,
                BranchStock.branch_id == branch.id,
                Product.company_id == company.id,
                Product.is_active.is_(True),
            )
            .with_for_update()
            .first()
        )

        if not stock:

            flash(
                "This product is not assigned to the selected branch.",
                "danger",
            )

            return render_template(
                "inventory/adjust_form.html",
                form=form,
                title="Adjust Stock",
                current_branch=branch,
            )

        product = stock.product

        quantity = decimal_value(form.quantity.data)

        if quantity <= 0:

            flash(
                "Adjustment quantity must be greater than zero.",
                "danger",
            )

            return render_template(
                "inventory/adjust_form.html",
                form=form,
                title="Adjust Stock",
                current_branch=branch,
            )

        old_quantity = decimal_value(stock.quantity)

        reserved_quantity = decimal_value(
            stock.reserved_quantity
        )

        available_quantity = max(
            old_quantity - reserved_quantity,
            Decimal("0"),
        )

        adjustment_type = form.adjustment_type.data

        if adjustment_type == "increase":

            new_quantity = old_quantity + quantity
            movement_quantity = quantity

        elif adjustment_type == "decrease":

            if quantity > available_quantity:

                flash(
                    (
                        f"Cannot decrease {product.name} by "
                        f"{quantity:g}. Only "
                        f"{available_quantity:g} units are "
                        f"available in {branch.name}."
                    ),
                    "danger",
                )

                return render_template(
                    "inventory/adjust_form.html",
                    form=form,
                    title="Adjust Stock",
                    current_branch=branch,
                )

            new_quantity = old_quantity - quantity
            movement_quantity = -quantity

        elif adjustment_type == "set":

            new_quantity = quantity

            if new_quantity < reserved_quantity:

                flash(
                    (
                        f"Cannot set stock to {new_quantity:g}. "
                        f"{reserved_quantity:g} units are "
                        f"already reserved in {branch.name}."
                    ),
                    "danger",
                )

                return render_template(
                    "inventory/adjust_form.html",
                    form=form,
                    title="Adjust Stock",
                    current_branch=branch,
                )

            movement_quantity = new_quantity - old_quantity

        else:

            flash(
                "Invalid stock adjustment type.",
                "danger",
            )

            return render_template(
                "inventory/adjust_form.html",
                form=form,
                title="Adjust Stock",
                current_branch=branch,
            )

        if new_quantity == old_quantity:

            flash(
                "No stock change was made.",
                "warning",
            )

            return render_template(
                "inventory/adjust_form.html",
                form=form,
                title="Adjust Stock",
                current_branch=branch,
            )

        stock.quantity = new_quantity

        transaction = InventoryTransaction(
            company_id=company.id,
            branch_id=branch.id,
            product_id=product.id,
            transaction_type="Adjustment",
            quantity=movement_quantity,
            reference_type="Adjustment",
            reference_id=None,
            notes=clean_notes(form.notes.data),
            created_by=current_user.id,
        )

        db.session.add(transaction)

        try:

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "An error occurred while updating branch stock.",
                "danger",
            )

            return render_template(
                "inventory/adjust_form.html",
                form=form,
                title="Adjust Stock",
                current_branch=branch,
            )

        # -------------------------------------------------
        # SUCCESS NOTIFICATION
        # -------------------------------------------------

        direction = (
            "increased"
            if movement_quantity > 0
            else "decreased"
        )

        if adjustment_type == "set":

            notification_message = (
                f"Stock for {product.name} in {branch.name} "
                f"was set to {new_quantity:g} units."
            )

        else:

            notification_message = (
                f"Stock for {product.name} in {branch.name} "
                f"was {direction} by "
                f"{abs(movement_quantity):g} units. "
                f"Current branch stock: {new_quantity:g}."
            )

        send_inventory_notification(
            company_id=company.id,
            branch_id=branch.id,
            title="Inventory Updated",
            message=notification_message,
            user_id=current_user.id,
            link=url_for(
                "inventory.product_inventory",
                product_id=product.id,
            ),
            reference_type="Inventory",
            reference_id=product.id,
        )

        # -------------------------------------------------
        # BRANCH LOW-STOCK NOTIFICATION
        # -------------------------------------------------

        try:

            notify_low_stock(
                product,
                user_id=current_user.id,
                branch_id=branch.id,
            )

        except Exception:

            current_app.logger.exception(
                "Unable to process low-stock notification "
                "after inventory adjustment."
            )

        flash(
            (
                f"Stock for {product.name} in {branch.name} "
                "was updated successfully."
            ),
            "success",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    return render_template(
        "inventory/adjust_form.html",
        form=form,
        title="Adjust Stock",
        current_branch=branch,
    )


# =========================================================
# RESERVE / RELEASE STOCK
# =========================================================

@inventory_bp.route(
    "/reserve",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_inventory")
def reserve_stock():

    form = InventoryReservationForm()

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:

        flash(
            "Please select a company before managing reservations.",
            "warning",
        )

        return redirect(
            url_for("dashboard.index")
        )

    if is_company_wide_view() or not branch:

        flash(
            "Select a specific branch before reserving or releasing stock.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    if branch.company_id != company.id:

        flash(
            "The selected branch does not belong to this company.",
            "danger",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    branch_stocks = (
        BranchStock.query
        .join(Product)
        .filter(
            BranchStock.branch_id == branch.id,
            Product.company_id == company.id,
            Product.is_active.is_(True),
        )
        .order_by(Product.name.asc())
        .all()
    )

    form.product_id.choices = [
        (
            stock.product_id,
            (
                f"{stock.product.name} "
                f"({stock.branch_sku or stock.product.sku or 'No SKU'})"
            ),
        )
        for stock in branch_stocks
    ]

    preselected_product = request.args.get(
        "product",
        type=int,
    )

    if (
        request.method == "GET"
        and preselected_product
        and any(
            stock.product_id == preselected_product
            for stock in branch_stocks
        )
    ):
        form.product_id.data = preselected_product

    if form.validate_on_submit():

        stock = (
            BranchStock.query
            .join(Product)
            .filter(
                BranchStock.product_id == form.product_id.data,
                BranchStock.branch_id == branch.id,
                Product.company_id == company.id,
                Product.is_active.is_(True),
            )
            .with_for_update()
            .first()
        )

        if not stock:

            flash(
                "This product is not assigned to the selected branch.",
                "danger",
            )

            return render_template(
                "inventory/reservation_form.html",
                form=form,
                title="Reserve / Release Stock",
                current_branch=branch,
            )

        product = stock.product

        quantity = decimal_value(form.quantity.data)

        physical_quantity = decimal_value(stock.quantity)

        reserved_quantity = decimal_value(
            stock.reserved_quantity
        )

        available_quantity = (
            physical_quantity - reserved_quantity
        )

        action = form.action.data

        if quantity <= 0:

            flash(
                "Reservation quantity must be greater than zero.",
                "danger",
            )

            return render_template(
                "inventory/reservation_form.html",
                form=form,
                title="Reserve / Release Stock",
                current_branch=branch,
            )

        if action == "reserve":

            if quantity > available_quantity:

                flash(
                    (
                        f"Cannot reserve {quantity:g} units. "
                        f"Only {available_quantity:g} units "
                        f"are available in {branch.name}."
                    ),
                    "danger",
                )

                return render_template(
                    "inventory/reservation_form.html",
                    form=form,
                    title="Reserve / Release Stock",
                    current_branch=branch,
                )

            stock.reserved_quantity = (
                reserved_quantity + quantity
            )

            transaction_quantity = quantity
            transaction_type = "Reservation"

        elif action == "release":

            if quantity > reserved_quantity:

                flash(
                    (
                        f"Cannot release {quantity:g} units. "
                        f"Only {reserved_quantity:g} units "
                        f"are currently reserved in {branch.name}."
                    ),
                    "danger",
                )

                return render_template(
                    "inventory/reservation_form.html",
                    form=form,
                    title="Reserve / Release Stock",
                    current_branch=branch,
                )

            stock.reserved_quantity = (
                reserved_quantity - quantity
            )

            transaction_quantity = -quantity
            transaction_type = "Reservation Release"

        else:

            flash(
                "Invalid reservation action.",
                "danger",
            )

            return render_template(
                "inventory/reservation_form.html",
                form=form,
                title="Reserve / Release Stock",
                current_branch=branch,
            )

        transaction = InventoryTransaction(
            company_id=company.id,
            branch_id=branch.id,
            product_id=product.id,
            transaction_type=transaction_type,
            quantity=transaction_quantity,
            reference_type="Reservation",
            reference_id=None,
            notes=clean_notes(form.notes.data),
            created_by=current_user.id,
        )

        db.session.add(transaction)

        try:

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "An error occurred while updating the stock reservation.",
                "danger",
            )

            return render_template(
                "inventory/reservation_form.html",
                form=form,
                title="Reserve / Release Stock",
                current_branch=branch,
            )

        remaining_available = decimal_value(
            stock.available_quantity
        )

        if action == "reserve":

            send_inventory_notification(
                company_id=company.id,
                branch_id=branch.id,
                title="Stock Reserved",
                message=(
                    f"{quantity:g} units of {product.name} "
                    f"were reserved in {branch.name}. "
                    f"Available stock: {remaining_available:g}."
                ),
                user_id=current_user.id,
                link=url_for(
                    "inventory.product_inventory",
                    product_id=product.id,
                ),
                reference_type="Reservation",
                reference_id=product.id,
            )

            flash(
                (
                    f"{quantity:g} units of {product.name} "
                    f"reserved successfully in {branch.name}."
                ),
                "success",
            )

        else:

            send_inventory_notification(
                company_id=company.id,
                branch_id=branch.id,
                title="Stock Reservation Released",
                message=(
                    f"{quantity:g} units of {product.name} "
                    f"were released in {branch.name}. "
                    f"Available stock: {remaining_available:g}."
                ),
                user_id=current_user.id,
                link=url_for(
                    "inventory.product_inventory",
                    product_id=product.id,
                ),
                reference_type="Reservation",
                reference_id=product.id,
            )

            flash(
                (
                    f"{quantity:g} units of {product.name} "
                    f"released successfully in {branch.name}."
                ),
                "success",
            )

        return redirect(
            url_for("inventory.inventory")
        )

    return render_template(
        "inventory/reservation_form.html",
        form=form,
        title="Reserve / Release Stock",
        current_branch=branch,
    )


# =========================================================
# PRODUCT INVENTORY DETAILS
# =========================================================

@inventory_bp.route(
    "/product/<int:product_id>"
)
@login_required
@company_permission_required("view_inventory")
def product_inventory(product_id):

    company = get_inventory_company()
    branch = get_inventory_branch()
    company_wide = is_company_wide_view()

    if not company:

        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    if not company_wide:

        if not branch or branch.company_id != company.id:

            flash(
                "Please select a valid branch.",
                "warning",
            )

            return redirect(
                url_for("inventory.inventory")
            )

    product = (
        Product.query
        .filter_by(
            id=product_id,
            company_id=company.id,
            is_active=True,
        )
        .first_or_404()
    )

    stock_query = (
        BranchStock.query
        .join(Product)
        .join(Branch)
        .filter(
            BranchStock.product_id == product.id,
            Branch.company_id == company.id,
            Product.company_id == company.id,
        )
    )

    if not company_wide:

        stock_query = stock_query.filter(
            BranchStock.branch_id == branch.id
        )

    branch_stocks = (
        stock_query
        .order_by(Branch.name.asc())
        .all()
    )

    if not branch_stocks and not company_wide:

        flash(
            "This product is not assigned to the selected branch.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    quantity = sum(
        (
            decimal_value(stock.quantity)
            for stock in branch_stocks
        ),
        Decimal("0"),
    )

    reserved_quantity = sum(
        (
            decimal_value(stock.reserved_quantity)
            for stock in branch_stocks
        ),
        Decimal("0"),
    )

    available_quantity = quantity - reserved_quantity

    stock_value = sum(
        (
            decimal_value(stock.quantity)
            * decimal_value(stock.branch_purchase_price)
            for stock in branch_stocks
        ),
        Decimal("0"),
    )

    product.display_quantity = quantity

    product.display_reserved_quantity = reserved_quantity

    product.display_available_quantity = available_quantity

    product.display_stock_value = stock_value

    product.display_sku = (
        branch_stocks[0].branch_sku
        if len(branch_stocks) == 1
        else "Multiple"
        if branch_stocks
        else product.sku
    )

    product.display_barcode = (
        branch_stocks[0].branch_barcode
        if len(branch_stocks) == 1
        else "Multiple"
        if branch_stocks
        else product.barcode
    )

    transaction_query = (
        InventoryTransaction.query
        .filter_by(
            company_id=company.id,
            product_id=product.id,
        )
    )

    if not company_wide:

        transaction_query = transaction_query.filter(
            InventoryTransaction.branch_id == branch.id
        )

    transactions = (
        transaction_query
        .order_by(
            InventoryTransaction.created_at.desc()
        )
        .all()
    )

    return render_template(
        "inventory/product_inventory.html",
        product=product,
        transactions=transactions,
        branch_stocks=branch_stocks,
        current_branch=branch,
        company_wide=company_wide,
        quantity=quantity,
        reserved_quantity=reserved_quantity,
        available_quantity=available_quantity,
        stock_value=stock_value,
        format_currency=format_currency,
    )


# =========================================================
# INVENTORY HISTORY
# =========================================================

@inventory_bp.route("/history")
@login_required
@company_permission_required("view_inventory")
def history():

    company = get_inventory_company()
    branch = get_inventory_branch()
    company_wide = is_company_wide_view()

    search = request.args.get(
        "search",
        "",
        type=str,
    ).strip()

    if not company:

        flash(
            "Please select a company first.",
            "warning",
        )

        return redirect(
            url_for("inventory.inventory")
        )

    if not company_wide:

        if not branch or branch.company_id != company.id:

            flash(
                "Please select a valid branch.",
                "warning",
            )

            return redirect(
                url_for("inventory.inventory")
            )

    query = (
        InventoryTransaction.query
        .join(
            Product,
            InventoryTransaction.product_id == Product.id,
        )
        .filter(
            InventoryTransaction.company_id == company.id,
            Product.company_id == company.id,
        )
    )

    if not company_wide:

        query = query.filter(
            InventoryTransaction.branch_id == branch.id
        )

    if search:

        query = query.filter(
            or_(
                Product.name.ilike(f"%{search}%"),
                Product.sku.ilike(f"%{search}%"),
                InventoryTransaction.transaction_type.ilike(
                    f"%{search}%"
                ),
                InventoryTransaction.notes.ilike(f"%{search}%"),
            )
        )

    transactions = (
        query
        .order_by(
            InventoryTransaction.created_at.desc()
        )
        .all()
    )

    return render_template(
        "inventory/history.html",
        transactions=transactions,
        search=search,
        company_wide=company_wide,
        current_branch=branch,
        format_currency=format_currency,
    )


# =========================================================
# STOCK TRANSFERS
# =========================================================

@inventory_bp.route("/transfers")
@login_required
@company_permission_required("view_inventory")
def transfers():

    company = get_inventory_company()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("dashboard.dashboard"))

    query = StockTransfer.query.filter_by(
        company_id=company.id
    )

    if not is_company_wide_view():

        branch = get_inventory_branch()

        if not branch:
            flash("Please select a branch.", "warning")
            return redirect(url_for("dashboard.dashboard"))

        if branch.company_id != company.id:
            flash("Invalid selected branch.", "danger")
            return redirect(url_for("dashboard.dashboard"))

        query = query.filter(
            or_(
                StockTransfer.source_branch_id == branch.id,
                StockTransfer.destination_branch_id == branch.id,
            )
        )

    status = request.args.get(
        "status",
        "",
        type=str,
    ).strip()

    if status:
        query = query.filter_by(status=status)

    transfer_list = (
        query
        .order_by(StockTransfer.created_at.desc())
        .all()
    )

    return render_template(
        "inventory/transfers.html",
        transfers=transfer_list,
        selected_status=status,
    )


# =========================================================
# CREATE STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/create",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_inventory")
def create_transfer():

    company = get_inventory_company()
    source_branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("dashboard.dashboard"))

    if is_company_wide_view() or not source_branch:
        flash(
            "Select a branch before creating a stock transfer.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    if source_branch.company_id != company.id:
        flash("Invalid source branch.", "danger")
        return redirect(url_for("inventory.transfers"))

    form = StockTransferForm()

    destinations = (
        Branch.query
        .filter(
            Branch.company_id == company.id,
            Branch.is_active.is_(True),
            Branch.id != source_branch.id,
        )
        .order_by(Branch.name.asc())
        .all()
    )

    form.destination_branch_id.choices = [
        (branch.id, branch.name)
        for branch in destinations
    ]

    source_stocks = (
        BranchStock.query
        .join(
            Product,
            Product.id == BranchStock.product_id,
        )
        .filter(
            BranchStock.branch_id == source_branch.id,
            Product.company_id == company.id,
            Product.is_active.is_(True),
        )
        .order_by(Product.name.asc())
        .all()
    )

    product_options = [
        (
            stock.product_id,
            (
                f"{stock.product.name} — "
                f"{stock.branch_sku or stock.product.sku} "
                f"(Available: {stock.available_quantity:g})"
            ),
        )
        for stock in source_stocks
        if stock.product
    ]

    for entry in form.items:
        entry.form.product_id.choices = product_options

    if form.validate_on_submit():

        destination = (
            Branch.query
            .filter_by(
                id=form.destination_branch_id.data,
                company_id=company.id,
                is_active=True,
            )
            .first()
        )

        if not destination:
            flash("Invalid destination branch.", "danger")
            return redirect(url_for("inventory.create_transfer"))

        if destination.id == source_branch.id:
            flash(
                "Source and destination branches must be different.",
                "danger",
            )
            return redirect(url_for("inventory.create_transfer"))

        selected_items = {}
        validation_error = None

        for entry in form.items:

            product_id = entry.form.product_id.data
            quantity = decimal_value(entry.form.quantity.data)

            if quantity <= 0:
                validation_error = (
                    "Transfer quantities must be greater than zero."
                )
                break

            if product_id in selected_items:
                validation_error = (
                    "A product cannot appear twice in the same transfer."
                )
                break

            stock = get_branch_stock_or_none(
                source_branch.id,
                product_id,
            )

            if not stock or not stock.product:
                validation_error = (
                    "One of the selected products is not assigned "
                    "to the source branch."
                )
                break

            if stock.product.company_id != company.id:
                validation_error = "Invalid product selected."
                break

            if not stock.product.is_active:
                validation_error = (
                    f"{stock.product.name} is inactive."
                )
                break

            if quantity > decimal_value(stock.available_quantity):
                validation_error = (
                    f"Insufficient available stock for "
                    f"{stock.product.name}. "
                    f"Available: {stock.available_quantity:g}."
                )
                break

            selected_items[product_id] = quantity

        if validation_error:

            flash(validation_error, "danger")

        elif not selected_items:

            flash(
                "Add at least one product to the transfer.",
                "warning",
            )

        else:

            try:

                transfer = StockTransfer(
                    company_id=company.id,
                    transfer_number="PENDING",
                    source_branch_id=source_branch.id,
                    destination_branch_id=destination.id,
                    status="requested",
                    notes=clean_notes(form.notes.data),
                    created_by=current_user.id,
                )

                db.session.add(transfer)
                db.session.flush()

                transfer.transfer_number = generate_transfer_number(
                    transfer.id
                )

                for product_id, quantity in selected_items.items():

                    item = StockTransferItem(
                        transfer_id=transfer.id,
                        product_id=product_id,
                        quantity=quantity,
                        received_quantity=Decimal("0"),
                    )

                    db.session.add(item)

                db.session.commit()

                # -----------------------------------------
                # NOTIFY DESTINATION BRANCH
                # -----------------------------------------

                send_inventory_notification(
                    company_id=company.id,
                    branch_id=destination.id,
                    title="Stock Transfer Requested",
                    message=(
                        f"Transfer {transfer.transfer_number} "
                        f"has been requested from "
                        f"{source_branch.name} to {destination.name}. "
                        f"It contains {len(selected_items)} product "
                        f"item(s) and is awaiting approval."
                    ),
                    user_id=current_user.id,
                    link=url_for(
                        "inventory.transfer_detail",
                        transfer_id=transfer.id,
                    ),
                    reference_type="StockTransfer",
                    reference_id=transfer.id,
                )

                flash(
                    f"Transfer {transfer.transfer_number} submitted successfully.",
                    "success",
                )

                return redirect(
                    url_for(
                        "inventory.transfer_detail",
                        transfer_id=transfer.id,
                    )
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "STOCK TRANSFER CREATION ERROR"
                )

                flash(
                    "An error occurred while creating the stock transfer.",
                    "danger",
                )

    return render_template(
        "inventory/transfer_form.html",
        form=form,
        source_branch=source_branch,
    )


# =========================================================
# STOCK TRANSFER DETAILS
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>"
)
@login_required
@company_permission_required("view_inventory")
def transfer_detail(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()
    company_wide = is_company_wide_view()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("dashboard.dashboard"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if not company_wide:

        if not branch:
            flash("Please select a branch.", "warning")
            return redirect(url_for("inventory.transfers"))

        if branch.company_id != company.id:
            flash("Invalid selected branch.", "danger")
            return redirect(url_for("inventory.transfers"))

        if branch.id not in (
            transfer.source_branch_id,
            transfer.destination_branch_id,
        ):
            flash(
                "You cannot view this transfer.",
                "danger",
            )
            return redirect(url_for("inventory.transfers"))

    transfer_creator = (
        db.session.get(User, transfer.created_by)
        if transfer.created_by
        else None
    )

    return render_template(
        "inventory/transfer_detail.html",
        transfer=transfer,
        transfer_creator=transfer_creator,
        current_branch=branch,
        company_wide=company_wide,
    )


# =========================================================
# APPROVE STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>/approve",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_inventory")
def approve_transfer(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("inventory.transfers"))

    if is_company_wide_view() or not branch:
        flash(
            "Select a branch before approving transfers.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if transfer.source_branch_id != branch.id:
        flash(
            "Only the source branch can approve this transfer.",
            "danger",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    if transfer.status != "requested":
        flash(
            "This transfer cannot be approved.",
            "warning",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    transfer.status = "approved"
    transfer.approved_by = current_user.id
    transfer.approved_at = datetime.now(timezone.utc)

    try:

        db.session.commit()

        # ---------------------------------------------
        # NOTIFY DESTINATION BRANCH
        # ---------------------------------------------

        send_inventory_notification(
            company_id=company.id,
            branch_id=transfer.destination_branch_id,
            title="Stock Transfer Approved",
            message=(
                f"Transfer {transfer.transfer_number} "
                f"from {transfer.source_branch.name} "
                "has been approved and is awaiting dispatch."
            ),
            user_id=current_user.id,
            link=url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            ),
            reference_type="StockTransfer",
            reference_id=transfer.id,
        )

        flash(
            "Stock transfer approved successfully.",
            "success",
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "STOCK TRANSFER APPROVAL ERROR"
        )

        flash(
            "Unable to approve this transfer.",
            "danger",
        )

    return redirect(
        url_for(
            "inventory.transfer_detail",
            transfer_id=transfer.id,
        )
    )


# =========================================================
# DISPATCH STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>/dispatch",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_inventory")
def dispatch_transfer(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("inventory.transfers"))

    if is_company_wide_view() or not branch:
        flash(
            "Select a branch before dispatching stock.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if transfer.source_branch_id != branch.id:
        flash(
            "Only the source branch can dispatch this transfer.",
            "danger",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    if transfer.status != "approved":
        flash(
            "Only approved transfers can be dispatched.",
            "warning",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    try:

        stock_records = []

        # ---------------------------------------------
        # VALIDATE EVERY ITEM BEFORE CHANGING STOCK
        # ---------------------------------------------

        for item in transfer.items:

            stock = get_branch_stock_or_none(
                transfer.source_branch_id,
                item.product_id,
            )

            if not stock:
                raise ValueError(
                    f"Source stock assignment missing for "
                    f"product {item.product_id}."
                )

            quantity = decimal_value(item.quantity)

            if quantity <= 0:
                raise ValueError(
                    "Invalid transfer quantity."
                )

            if quantity > decimal_value(stock.available_quantity):
                raise ValueError(
                    f"Insufficient available stock for "
                    f"{item.product.name}."
                )

            stock_records.append(
                (item, stock, quantity)
            )

        # ---------------------------------------------
        # DEDUCT SOURCE STOCK AND RECORD TRANSACTIONS
        # ---------------------------------------------

        for item, stock, quantity in stock_records:

            stock.quantity = (
                decimal_value(stock.quantity) - quantity
            )

            transaction = InventoryTransaction(
                company_id=company.id,
                branch_id=transfer.source_branch_id,
                product_id=item.product_id,
                transaction_type="Transfer Out",
                quantity=-quantity,
                reference_type="Stock Transfer",
                reference_id=transfer.id,
                notes=(
                    f"Transfer {transfer.transfer_number} "
                    f"to {transfer.destination_branch.name}."
                ),
                created_by=current_user.id,
            )

            db.session.add(transaction)

        transfer.status = "in_transit"

        db.session.commit()

        # ---------------------------------------------
        # NOTIFY DESTINATION BRANCH
        # ---------------------------------------------

        send_inventory_notification(
            company_id=company.id,
            branch_id=transfer.destination_branch_id,
            title="Stock Transfer Dispatched",
            message=(
                f"Transfer {transfer.transfer_number} "
                f"from {transfer.source_branch.name} "
                "has been dispatched and is now in transit."
            ),
            user_id=current_user.id,
            link=url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            ),
            reference_type="StockTransfer",
            reference_id=transfer.id,
        )

        flash(
            f"Transfer {transfer.transfer_number} dispatched successfully.",
            "success",
        )

    except Exception as error:

        db.session.rollback()

        current_app.logger.exception(
            "STOCK TRANSFER DISPATCH ERROR"
        )

        flash(
            f"Unable to dispatch transfer: {error}",
            "danger",
        )

    return redirect(
        url_for(
            "inventory.transfer_detail",
            transfer_id=transfer.id,
        )
    )


# =========================================================
# RECEIVE STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>/receive",
    methods=["GET", "POST"],
)
@login_required
@company_permission_required("manage_inventory")
def receive_transfer(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("inventory.transfers"))

    if is_company_wide_view() or not branch:
        flash(
            "Select a branch before receiving stock.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if transfer.destination_branch_id != branch.id:
        flash(
            "Only the destination branch can receive this transfer.",
            "danger",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    if transfer.status != "in_transit":
        flash(
            "This transfer is not awaiting receipt.",
            "warning",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    form = StockTransferReceiveForm()

    if request.method == "GET":

        while len(form.items):
            form.items.pop_entry()

        for item in transfer.items:

            remaining = (
                decimal_value(item.quantity)
                - decimal_value(item.received_quantity)
            )

            form.items.append_entry({
                "item_id": item.id,
                "quantity": remaining,
            })

    if form.validate_on_submit():

        submitted_items = {}
        validation_error = None

        for entry in form.items:

            item_id = entry.form.item_id.data
            quantity = decimal_value(entry.form.quantity.data)

            if item_id in submitted_items:
                validation_error = (
                    "Duplicate transfer item submitted."
                )
                break

            transfer_item = next(
                (
                    item
                    for item in transfer.items
                    if item.id == item_id
                ),
                None,
            )

            if not transfer_item:
                validation_error = "Invalid transfer item."
                break

            remaining = (
                decimal_value(transfer_item.quantity)
                - decimal_value(transfer_item.received_quantity)
            )

            if quantity <= 0:
                validation_error = (
                    "Received quantities must be greater than zero."
                )
                break

            if quantity > remaining:
                validation_error = (
                    f"Cannot receive {quantity:g} units of "
                    f"{transfer_item.product.name}. "
                    f"Remaining quantity: {remaining:g}."
                )
                break

            submitted_items[item_id] = (
                transfer_item,
                quantity,
            )

        if validation_error:

            flash(validation_error, "danger")

        elif not submitted_items:

            flash(
                "Enter at least one received quantity.",
                "warning",
            )

        else:

            try:

                for item, quantity in submitted_items.values():

                    destination_stock = get_branch_stock_or_none(
                        transfer.destination_branch_id,
                        item.product_id,
                    )

                    if destination_stock is None:

                        product = item.product

                        destination_stock = BranchStock(
                            branch_id=transfer.destination_branch_id,
                            product_id=product.id,
                            branch_sku=product.sku,
                            branch_barcode=product.barcode,
                            branch_purchase_price=product.purchase_price,
                            branch_selling_price=product.selling_price,
                            quantity=Decimal("0"),
                            reserved_quantity=Decimal("0"),
                            minimum_stock=Decimal("0"),
                        )

                        db.session.add(destination_stock)
                        db.session.flush()

                    item.received_quantity = (
                        decimal_value(item.received_quantity)
                        + quantity
                    )

                    destination_stock.quantity = (
                        decimal_value(destination_stock.quantity)
                        + quantity
                    )

                    transaction = InventoryTransaction(
                        company_id=company.id,
                        branch_id=transfer.destination_branch_id,
                        product_id=item.product_id,
                        transaction_type="Transfer In",
                        quantity=quantity,
                        reference_type="Stock Transfer",
                        reference_id=transfer.id,
                        notes=(
                            f"Received from "
                            f"{transfer.source_branch.name}. "
                            f"Transfer {transfer.transfer_number}."
                        ),
                        created_by=current_user.id,
                    )

                    db.session.add(transaction)

                all_received = transfer_all_items_received(
                    transfer
                )

                if all_received:

                    transfer.status = "received"
                    transfer.received_by = current_user.id
                    transfer.received_at = datetime.now(timezone.utc)

                receiving_note = (
                    form.notes.data.strip()
                    if form.notes.data
                    else ""
                )

                if receiving_note:

                    existing_notes = (
                        (transfer.notes or "").strip()
                    )

                    transfer.notes = (
                        existing_notes
                        + ("\n" if existing_notes else "")
                        + "Receiving notes: "
                        + receiving_note
                    )

                db.session.commit()

                # -------------------------------------
                # NOTIFY SOURCE BRANCH
                # -------------------------------------

                if all_received:

                    notification_title = (
                        "Stock Transfer Fully Received"
                    )

                    notification_message = (
                        f"Transfer {transfer.transfer_number} "
                        f"from {transfer.source_branch.name} "
                        f"has been fully received by "
                        f"{transfer.destination_branch.name}."
                    )

                    flash(
                        f"Transfer {transfer.transfer_number} fully received.",
                        "success",
                    )

                else:

                    notification_title = (
                        "Stock Transfer Partially Received"
                    )

                    notification_message = (
                        f"Transfer {transfer.transfer_number} "
                        f"has been partially received by "
                        f"{transfer.destination_branch.name}. "
                        "Some quantities are still outstanding."
                    )

                    flash(
                        "Partial receipt recorded successfully. "
                        "The remaining quantity is still in transit.",
                        "success",
                    )

                send_inventory_notification(
                    company_id=company.id,
                    branch_id=transfer.source_branch_id,
                    title=notification_title,
                    message=notification_message,
                    user_id=current_user.id,
                    link=url_for(
                        "inventory.transfer_detail",
                        transfer_id=transfer.id,
                    ),
                    reference_type="StockTransfer",
                    reference_id=transfer.id,
                )

                # -------------------------------------
                # CHECK RECEIVED PRODUCTS FOR LOW STOCK
                # -------------------------------------

                for item, quantity in submitted_items.values():

                    try:

                        notify_low_stock(
                            item.product,
                            user_id=current_user.id,
                            branch_id=transfer.destination_branch_id,
                        )

                    except Exception:

                        current_app.logger.exception(
                            "Unable to check low stock after "
                            "receiving transfer %s for product %s.",
                            transfer.id,
                            item.product_id,
                        )

                return redirect(
                    url_for(
                        "inventory.transfer_detail",
                        transfer_id=transfer.id,
                    )
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "STOCK TRANSFER RECEIVING ERROR"
                )

                flash(
                    "An error occurred while receiving the transfer.",
                    "danger",
                )

    return render_template(
        "inventory/transfer_receive.html",
        form=form,
        transfer=transfer,
    )


# =========================================================
# REJECT STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>/reject",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_inventory")
def reject_transfer(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("inventory.transfers"))

    if is_company_wide_view() or not branch:
        flash(
            "Select a branch before rejecting a transfer.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if branch.id != transfer.destination_branch_id:
        flash(
            "Only the destination branch can reject this transfer.",
            "danger",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    if transfer.status != "requested":
        flash(
            "This transfer cannot be rejected.",
            "warning",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    transfer.status = "rejected"

    try:

        db.session.commit()

        # ---------------------------------------------
        # NOTIFY SOURCE BRANCH
        # ---------------------------------------------

        send_inventory_notification(
            company_id=company.id,
            branch_id=transfer.source_branch_id,
            title="Stock Transfer Rejected",
            message=(
                f"Transfer {transfer.transfer_number} "
                f"to {transfer.destination_branch.name} "
                "has been rejected by the destination branch."
            ),
            user_id=current_user.id,
            link=url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            ),
            reference_type="StockTransfer",
            reference_id=transfer.id,
        )

        flash(
            "Stock transfer rejected.",
            "success",
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "STOCK TRANSFER REJECTION ERROR"
        )

        flash(
            "Unable to reject this transfer.",
            "danger",
        )

    return redirect(
        url_for(
            "inventory.transfer_detail",
            transfer_id=transfer.id,
        )
    )


# =========================================================
# CANCEL STOCK TRANSFER
# =========================================================

@inventory_bp.route(
    "/transfers/<int:transfer_id>/cancel",
    methods=["POST"],
)
@login_required
@company_permission_required("manage_inventory")
def cancel_transfer(transfer_id):

    company = get_inventory_company()
    branch = get_inventory_branch()

    if not company:
        flash("Please select a company.", "warning")
        return redirect(url_for("inventory.transfers"))

    if is_company_wide_view() or not branch:
        flash(
            "Select a branch before cancelling a transfer.",
            "warning",
        )
        return redirect(url_for("inventory.transfers"))

    transfer = get_transfer_or_404(
        transfer_id,
        company.id,
    )

    if branch.id != transfer.source_branch_id:
        flash(
            "Only the source branch can cancel this transfer.",
            "danger",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    if transfer.status not in ("requested", "approved"):
        flash(
            "Only requested or approved transfers can be cancelled.",
            "warning",
        )
        return redirect(
            url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            )
        )

    transfer.status = "cancelled"

    try:

        db.session.commit()

        # ---------------------------------------------
        # NOTIFY DESTINATION BRANCH
        # ---------------------------------------------

        send_inventory_notification(
            company_id=company.id,
            branch_id=transfer.destination_branch_id,
            title="Stock Transfer Cancelled",
            message=(
                f"Transfer {transfer.transfer_number} "
                f"from {transfer.source_branch.name} "
                "has been cancelled by the source branch."
            ),
            user_id=current_user.id,
            link=url_for(
                "inventory.transfer_detail",
                transfer_id=transfer.id,
            ),
            reference_type="StockTransfer",
            reference_id=transfer.id,
        )

        flash(
            "Stock transfer cancelled.",
            "success",
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "STOCK TRANSFER CANCELLATION ERROR"
        )

        flash(
            "Unable to cancel this transfer.",
            "danger",
        )

    return redirect(
        url_for(
            "inventory.transfer_detail",
            transfer_id=transfer.id,
        )
    )
