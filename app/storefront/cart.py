
from decimal import Decimal, InvalidOperation

from flask import (
    render_template,
    redirect,
    url_for,
    request,
    session,
    flash,
    abort,
)

from . import storefront_bp

from .helpers import (
    get_storefront_by_slug,
    get_storefront_branch,
    get_storefront_product,
    get_storefront_service,
    get_product_available_quantity,
    get_product_branch_price,
    money,
    quantity_value,
)
from app.storage.storage import get_storefront_image_url

def get_cart_key(storefront):
    return f"storefront_cart_{storefront.id}"


def get_cart(storefront):
    cart = session.get(get_cart_key(storefront), {})

    if not isinstance(cart, dict):
        cart = {}

    return cart


def save_cart(storefront, cart):
    session[get_cart_key(storefront)] = cart
    session.modified = True


def get_selected_branch(storefront):
    branch_id = session.get(
        f"storefront_branch_{storefront.id}"
    )

    if not branch_id:
        return None

    return get_storefront_branch(storefront, branch_id)


def parse_quantity(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a valid quantity.")

    if not quantity.is_finite() or quantity <= 0:
        raise ValueError("Quantity must be greater than zero.")

    if quantity > Decimal("999999"):
        raise ValueError("The requested quantity is too large.")

    return quantity


def cart_item_key(item_type, item_id):
    return f"{item_type}:{item_id}"


# ============================================================
# VIEW CART
# ============================================================

@storefront_bp.route("/store/<slug>/cart")
def view_cart(slug):
    storefront = get_storefront_by_slug(slug)
    branch = get_selected_branch(storefront)

    if not branch:
        flash("Please select a branch first.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    cart = get_cart(storefront)

    if cart.get("branch_id") != branch.id:
        cart = {
            "branch_id": branch.id,
            "items": {}
        }
        save_cart(storefront, cart)

    items = []
    subtotal = Decimal("0.00")

    for key, item in cart.get("items", {}).items():
        item_type = item.get("item_type")
        item_id = item.get("item_id")

        try:
            quantity = parse_quantity(item.get("quantity"))
        except ValueError:
            continue

        image_url = None

        if item_type == "product":
            product, stock = get_storefront_product(
                storefront,
                branch,
                int(item_id)
            )

            price = get_product_branch_price(stock, product)
            available = get_product_available_quantity(stock)

            if quantity > available:
                quantity = available

            if quantity <= 0:
                continue

            item_name = product.name
            item_code = (
                stock.branch_sku
                or product.sku
                or ""
            )

            # Get the company's product images.
            product_images = list(
                getattr(product, "storefront_images", []) or []
            )

            product_images.sort(
                key=lambda image: (
                    not image.is_primary,
                    image.display_order,
                    image.id,
                )
            )

            # Use the primary image, falling back to the next
            # available image if its URL cannot be generated.
            for product_image in product_images:
                image_url = get_storefront_image_url(
                    product_image.image_path
                )

                if image_url:
                    break

        elif item_type == "service":
            service = get_storefront_service(
                storefront,
                int(item_id)
            )

            price = money(service.price)
            item_name = service.name
            item_code = service.service_code or ""

        else:
            continue

        line_total = money(price * quantity)
        subtotal += line_total

        items.append({
            "key": key,
            "item_type": item_type,
            "item_id": item_id,
            "name": item_name,
            "code": item_code,
            "quantity": quantity,
            "unit_price": price,
            "total": line_total,
            "image_url": image_url,
        })

    subtotal = money(subtotal)

    # --------------------------------------------------------
    # STOREFRONT BRANDING
    # --------------------------------------------------------

    logo_url = None

    if storefront.logo_path:
        logo_url = get_storefront_image_url(
            storefront.logo_path
        )

    return render_template(
        "storefront/cart.html",
        storefront=storefront,
        logo_url=logo_url,
        branch=branch,
        items=items,
        subtotal=subtotal,
    )

# ============================================================
# ADD PRODUCT TO CART
# ============================================================

@storefront_bp.route(
    "/store/<slug>/cart/add-product/<int:product_id>",
    methods=["POST"]
)
def add_product(slug, product_id):
    storefront = get_storefront_by_slug(slug)
    branch = get_selected_branch(storefront)

    if not branch:
        flash("Please select a branch first.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    try:
        quantity = parse_quantity(
            request.form.get("quantity", "1")
        )

        product, stock = get_storefront_product(
            storefront,
            branch,
            product_id
        )

        available = get_product_available_quantity(stock)

        cart = get_cart(storefront)

        if cart.get("branch_id") not in (None, branch.id):
            cart = {
                "branch_id": branch.id,
                "items": {}
            }

        items = cart.setdefault("items", {})

        key = cart_item_key("product", product_id)

        existing_quantity = Decimal("0")

        if key in items:
            existing_quantity = parse_quantity(
                items[key].get("quantity")
            )

        requested_total = existing_quantity + quantity

        if requested_total > available:
            flash(
                f"Only {available} units of {product.name} "
                "are currently available at this branch.",
                "warning"
            )
            return redirect(
                url_for(
                    "storefront.product_detail",
                    slug=slug,
                    product_id=product_id
                )
            )

        items[key] = {
            "item_type": "product",
            "item_id": product_id,
            "quantity": str(requested_total),
        }

        cart["branch_id"] = branch.id

        save_cart(storefront, cart)

        flash(
            f"{product.name} added to your cart.",
            "success"
        )

    except ValueError as exc:
        flash(str(exc), "warning")

    return redirect(
        url_for("storefront.view_cart", slug=slug)
    )


# ============================================================
# ADD SERVICE TO CART
# ============================================================

@storefront_bp.route(
    "/store/<slug>/cart/add-service/<int:service_id>",
    methods=["POST"]
)
def add_service(slug, service_id):
    storefront = get_storefront_by_slug(slug)
    branch = get_selected_branch(storefront)

    if not branch:
        flash("Please select a branch first.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    try:
        quantity = parse_quantity(
            request.form.get("quantity", "1")
        )

        service = get_storefront_service(
            storefront,
            service_id
        )

        cart = get_cart(storefront)

        if cart.get("branch_id") not in (None, branch.id):
            cart = {
                "branch_id": branch.id,
                "items": {}
            }

        items = cart.setdefault("items", {})

        key = cart_item_key("service", service_id)

        existing_quantity = Decimal("0")

        if key in items:
            existing_quantity = parse_quantity(
                items[key].get("quantity")
            )

        items[key] = {
            "item_type": "service",
            "item_id": service_id,
            "quantity": str(existing_quantity + quantity),
        }

        cart["branch_id"] = branch.id

        save_cart(storefront, cart)

        flash(
            f"{service.name} added to your cart.",
            "success"
        )

    except ValueError as exc:
        flash(str(exc), "warning")

    return redirect(
        url_for("storefront.view_cart", slug=slug)
    )


# ============================================================
# UPDATE CART ITEM
# ============================================================

@storefront_bp.route(
    "/store/<slug>/cart/update",
    methods=["POST"]
)
def update_cart(slug):
    storefront = get_storefront_by_slug(slug)
    branch = get_selected_branch(storefront)

    if not branch:
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    cart = get_cart(storefront)

    if cart.get("branch_id") != branch.id:
        session.pop(get_cart_key(storefront), None)
        flash("Your cart is no longer valid.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    key = request.form.get("item_key", "").strip()

    if key not in cart.get("items", {}):
        abort(404)

    item = cart["items"][key]

    try:
        quantity = parse_quantity(
            request.form.get("quantity")
        )

        if item["item_type"] == "product":
            product, stock = get_storefront_product(
                storefront,
                branch,
                int(item["item_id"])
            )

            available = get_product_available_quantity(stock)

            if quantity > available:
                flash(
                    f"Only {available} units are available.",
                    "warning"
                )
                return redirect(
                    url_for("storefront.view_cart", slug=slug)
                )

        elif item["item_type"] == "service":
            get_storefront_service(
                storefront,
                int(item["item_id"])
            )

        else:
            abort(400)

        item["quantity"] = str(quantity)

        save_cart(storefront, cart)

        flash("Cart updated.", "success")

    except ValueError as exc:
        flash(str(exc), "warning")

    return redirect(
        url_for("storefront.view_cart", slug=slug)
    )


# ============================================================
# REMOVE CART ITEM
# ============================================================

@storefront_bp.route(
    "/store/<slug>/cart/remove",
    methods=["POST"]
)
def remove_cart_item(slug):
    storefront = get_storefront_by_slug(slug)

    cart = get_cart(storefront)

    key = request.form.get("item_key", "").strip()

    if key in cart.get("items", {}):
        cart["items"].pop(key)

        if not cart["items"]:
            session.pop(get_cart_key(storefront), None)
        else:
            save_cart(storefront, cart)

        flash("Item removed from your cart.", "success")

    return redirect(
        url_for("storefront.view_cart", slug=slug)
    )


# ============================================================
# CLEAR CART
# ============================================================

@storefront_bp.route(
    "/store/<slug>/cart/clear",
    methods=["POST"]
)
def clear_cart(slug):
    storefront = get_storefront_by_slug(slug)

    session.pop(get_cart_key(storefront), None)

    flash("Your cart has been cleared.", "success")

    return redirect(
        url_for("storefront.home", slug=slug)
    )
