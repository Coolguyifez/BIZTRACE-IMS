import hashlib
import secrets

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from flask import (
    current_app,
    render_template,
    redirect,
    url_for,
    request,
    session,
    flash,
    abort,
    jsonify,
)
from app.notifications.service import notify_success

from . import storefront_bp
from .cart import get_cart, get_cart_key

from .helpers import (
    get_storefront_by_slug,
    get_storefront_branch,
    get_storefront_product,
    get_storefront_service,
    get_product_branch_price,
    get_product_available_quantity,
    get_or_create_storefront_customer,
    generate_online_order_number,
    money,
    quantity_value,
    generate_storefront_order_code,
    hash_storefront_order_code,
    send_storefront_order_verification_email,
    verify_storefront_order_code,
    STOREFRONT_OTP_EXPIRY_MINUTES,
    STOREFRONT_OTP_MAX_ATTEMPTS,
    STOREFRONT_OTP_RESEND_COOLDOWN_SECONDS,

)

from app.extensions import db

from app.models import (
    BranchStock,
    CompanySetting,
    OnlineOrder,
    OnlineOrderItem,
    OnlineOrderStatusHistory,
    StorefrontPaymentConfig,
    StorefrontStockReservation,
    StorefrontOrderVerification,
    CustomerPushSubscriptionOrder,
    CustomerPushSubscription,
)

from app.storage.storage import get_storefront_image_url


# ============================================================
# STOREFRONT BRANDING HELPER
# ============================================================

def get_storefront_logo_url(storefront):
    """
    Generate the public URL for the storefront logo.

    Returns None when no logo has been configured.
    """

    if not storefront or not storefront.logo_path:
        return None

    return get_storefront_image_url(
        storefront.logo_path
    )


# ============================================================
# RESERVATION SETTINGS
# ============================================================

RESERVATION_DAYS = 30


# ============================================================
# PAYPAL API CURRENCY SETTINGS
# ============================================================

PAYPAL_API_SUPPORTED_CURRENCIES = {
    "AUD",
    "CAD",
    "CHF",
    "CZK",
    "DKK",
    "EUR",
    "GBP",
    "HKD",
    "ILS",
    "MXN",
    "NOK",
    "NZD",
    "PHP",
    "PLN",
    "SEK",
    "SGD",
    "THB",
    "USD",
}


def is_paypal_api_currency_supported(currency):
    """
    Check whether the configured storefront currency is
    supported by this application's PayPal API integration.
    """

    currency = (currency or "").strip().upper()

    return currency in PAYPAL_API_SUPPORTED_CURRENCIES


# ============================================================
# PAYMENT METHOD HELPERS
# ============================================================

def get_storefront_payment_options(company_id):
    """
    Return payment methods that are configured and enabled
    by the company.

    Credentials are checked for presence only.
    Encrypted secrets are never exposed to the template.

    PayPal API is only offered when the configured currency
    is supported by this integration.
    """

    config = StorefrontPaymentConfig.query.filter_by(
        company_id=company_id
    ).first()

    options = {
        "paystack": False,
        "bank_transfer": False,
        "paypal_manual": False,
        "paypal_api": False,
    }

    if not config:
        return config, options

    currency = (
        (config.currency or "NGN")
        .strip()
        .upper()
    )

    # --------------------------------------------------------
    # PAYSTACK
    # --------------------------------------------------------

    options["paystack"] = bool(
        config.is_enabled
        and config.public_key
        and config.secret_key_encrypted
    )

    # --------------------------------------------------------
    # BANK TRANSFER
    # --------------------------------------------------------

    options["bank_transfer"] = bool(
        config.bank_transfer_enabled
        and config.bank_name
        and config.bank_account_name
        and config.bank_account_number
    )

    # --------------------------------------------------------
    # MANUAL PAYPAL
    # --------------------------------------------------------

    options["paypal_manual"] = bool(
        config.paypal_manual_enabled
        and config.paypal_email
    )

    # --------------------------------------------------------
    # PAYPAL API
    # --------------------------------------------------------

    options["paypal_api"] = bool(
        config.paypal_api_enabled
        and config.paypal_client_id
        and config.paypal_client_secret_encrypted
        and is_paypal_api_currency_supported(currency)
    )

    return config, options


def get_selected_payment_method(method):
    """
    Normalize customer payment method values.
    """

    allowed_methods = {
        "paystack": "Paystack",
        "bank_transfer": "Bank Transfer",
        "paypal_manual": "PayPal Manual",
        "paypal_api": "PayPal API",
    }

    return allowed_methods.get(
        (method or "").strip().lower()
    )


def get_customer_push_session_token(storefront):
    """
    Return a stable, random browser token for this storefront session.
    The raw token stays in the signed Flask session cookie.
    """

    session_key = (
        f"storefront_customer_push_{storefront.id}"
    )

    token = session.get(session_key)

    if not token:
        token = secrets.token_urlsafe(48)
        session[session_key] = token
        session.modified = True

    return token


def hash_customer_push_token(token):
    return hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()


# ============================================================
# STOREFRONT PRODUCT DISCOUNT AND VAT HELPERS
# ============================================================

def get_storefront_product_pricing(product, original_price, quantity):
    """
    Calculate product discount using the original branch selling price.

    The original product/branch selling price is never modified.
    Discount is recalculated from the database.
    """

    original_price = money(original_price)
    quantity = quantity_value(quantity)

    try:
        percentage = Decimal(
            str(
                getattr(
                    product,
                    "storefront_discount_percentage",
                    0
                ) or 0
            )
        )
    except (TypeError, ValueError, ArithmeticError):
        percentage = Decimal("0")

    if (
        not percentage.is_finite()
        or percentage < 0
        or percentage > 100
    ):
        percentage = Decimal("0")

    discount_per_unit = money(
        original_price
        * percentage
        / Decimal("100")
    )

    discounted_unit_price = money(
        original_price - discount_per_unit
    )

    original_total = money(
        original_price * quantity
    )

    discounted_total = money(
        discounted_unit_price * quantity
    )

    # Calculate the actual line discount from the final
    # rounded totals to keep the figures consistent.
    line_discount = money(
        original_total - discounted_total
    )

    return {
        "discount_percentage": percentage,
        "original_unit_price": original_price,
        "discount_per_unit": discount_per_unit,
        "unit_price": discounted_unit_price,
        "original_total": original_total,
        "discount": line_discount,
        "total": discounted_total,
    }


def get_storefront_vat_details(company_settings, taxable_amount):
    """
    Calculate VAT from the discounted goods subtotal.

    VAT is stored separately from the existing tax/charges field.
    """

    taxable_amount = money(taxable_amount)

    vat_enabled = bool(
        company_settings
        and company_settings.vat_enabled
    )

    try:
        vat_percentage = Decimal(
            str(
                company_settings.vat_percentage
                if company_settings
                and company_settings.vat_percentage is not None
                else "0"
            )
        )
    except (TypeError, ValueError, ArithmeticError):
        vat_percentage = Decimal("0")

    if (
        not vat_percentage.is_finite()
        or vat_percentage < 0
    ):
        vat_percentage = Decimal("0")

    if not vat_enabled:
        vat_percentage = Decimal("0")

    vat_amount = money(
        taxable_amount
        * vat_percentage
        / Decimal("100")
    )

    return {
        "vat_enabled": vat_enabled,
        "vat_percentage": vat_percentage,
        "vat_amount": vat_amount,
    }





# ============================================================
# CHECKOUT PAGE
# ============================================================

@storefront_bp.route(
    "/store/<slug>/checkout",
    methods=["GET"],
)
def checkout(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        return "Storefront not found.", 404

    # ========================================================
    # REQUIRE CUSTOMER PUSH NOTIFICATION SUBSCRIPTION
    # ========================================================

    customer_push_session_key = (
        f"storefront_customer_push_{storefront.id}"
    )

    customer_push_token = session.get(
        customer_push_session_key
    )

    if not customer_push_token:

        flash(
            "Please enable browser notifications before proceeding to checkout.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.view_cart",
                slug=slug,
            )
        )

    customer_push_token_hash = hash_customer_push_token(
        customer_push_token
    )

    customer_push_subscription = (
        CustomerPushSubscription.query
        .filter_by(
            company_id=storefront.company_id,
            storefront_id=storefront.id,
            browser_token_hash=customer_push_token_hash,
            is_active=True,
        )
        .first()
    )

    if not customer_push_subscription:

        flash(
            "Your browser notification subscription could not be verified. Please enable notifications again.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.view_cart",
                slug=slug,
            )
        )

    # ========================================================
    # VALIDATE SELECTED BRANCH
    # ========================================================

    branch_id = session.get(
        f"storefront_branch_{storefront.id}"
    )

    if not branch_id:
        flash(
            "Please select a branch first.",
            "warning",
        )

        return redirect(
            url_for("storefront.home", slug=slug)
        )

    branch = get_storefront_branch(
        storefront,
        branch_id,
    )

    if not branch:
        flash(
            "The selected branch is unavailable.",
            "warning",
        )

        return redirect(
            url_for("storefront.home", slug=slug)
        )

    cart = get_cart(storefront)

    if (
        cart.get("branch_id") != branch.id
        or not cart.get("items")
    ):
        flash(
            "Your shopping cart is empty.",
            "warning",
        )

        return redirect(
            url_for("storefront.view_cart", slug=slug)
        )


    # ========================================================
    # BUILD CHECKOUT ORDER SUMMARY
    # ========================================================

    checkout_items = []

    original_subtotal = Decimal("0.00")
    discount_total = Decimal("0.00")

    for key, item in cart.get("items", {}).items():

        item_type = item.get("item_type")

        try:
            item_id = int(item.get("item_id"))

            quantity = quantity_value(
                item.get("quantity")
            )

        except (TypeError, ValueError):
            flash(
                "An invalid item was found in your cart.",
                "warning",
            )

            return redirect(
                url_for("storefront.view_cart", slug=slug)
            )

        if quantity <= 0:
            flash(
                "Your cart contains an invalid quantity.",
                "warning",
            )

            return redirect(
                url_for("storefront.view_cart", slug=slug)
            )

        # ----------------------------------------------------
        # PRODUCT
        # ----------------------------------------------------

        if item_type == "product":

            product, stock = get_storefront_product(
                storefront,
                branch,
                item_id,
            )

            original_price = money(
                get_product_branch_price(
                    stock,
                    product,
                )
            )

            pricing = get_storefront_product_pricing(
                product,
                original_price,
                quantity,
            )

            available = get_product_available_quantity(
                stock
            )

            if quantity > available:
                flash(
                    f"Only {available} units of "
                    f"{product.name} are currently available.",
                    "warning",
                )

                return redirect(
                    url_for(
                        "storefront.view_cart",
                        slug=slug,
                    )
                )

            item_name = product.name

            item_code = (
                stock.branch_sku
                or product.sku
                or ""
            )

            line_discount = pricing["discount"]

            line_total = pricing["total"]

        # ----------------------------------------------------
        # SERVICE
        # ----------------------------------------------------

        elif item_type == "service":

            service = get_storefront_service(
                storefront,
                item_id,
            )

            original_price = money(service.price)

            original_total = money(
                original_price * quantity
            )

            pricing = {
                "discount_percentage": Decimal("0"),
                "original_unit_price": original_price,
                "discount_per_unit": Decimal("0.00"),
                "unit_price": original_price,
                "original_total": original_total,
                "discount": Decimal("0.00"),
                "total": original_total,
            }

            item_name = service.name

            item_code = service.service_code or ""

            line_discount = Decimal("0.00")

            line_total = original_total

        else:
            flash(
                "An invalid item was found in your cart.",
                "warning",
            )

            return redirect(
                url_for("storefront.view_cart", slug=slug)
            )

        original_subtotal += pricing["original_total"]
        discount_total += line_discount

        checkout_items.append({
            "key": key,
            "item_type": item_type,
            "item_id": item_id,
            "name": item_name,
            "code": item_code,
            "quantity": quantity,

            "original_unit_price": pricing["original_unit_price"],
            "discount_percentage": pricing["discount_percentage"],
            "discount_per_unit": pricing["discount_per_unit"],
            "discount": line_discount,

            "unit_price": pricing["unit_price"],
            "original_total": pricing["original_total"],
            "total": line_total,
        })

    original_subtotal = money(original_subtotal)
    discount_total = money(discount_total)

    discounted_subtotal = money(
        original_subtotal - discount_total
    )

    if not checkout_items or discounted_subtotal <= 0:
        flash(
            "Your cart does not contain valid items.",
            "warning",
        )

        return redirect(
            url_for("storefront.view_cart", slug=slug)
        )

    # ========================================================
    # COMPANY VAT SETTINGS
    # ========================================================

    company_settings = CompanySetting.query.filter_by(
        company_id=storefront.company_id
    ).first()

    vat_details = get_storefront_vat_details(
        company_settings,
        discounted_subtotal,
    )

    vat_amount = vat_details["vat_amount"]

    checkout_total = money(
        discounted_subtotal + vat_amount
    )


    # ========================================================
    # PAYMENT CONFIGURATION
    # ========================================================

    payment_config, payment_options = (
        get_storefront_payment_options(
            storefront.company_id
        )
    )

    # ========================================================
    # STOREFRONT BRANDING
    # ========================================================

    logo_url = get_storefront_logo_url(storefront)


    return render_template(
        "storefront/checkout.html",
        storefront=storefront,
        logo_url=logo_url,
        branch=branch,
        cart=cart,
        checkout_items=checkout_items,

        subtotal=original_subtotal,
        original_subtotal=original_subtotal,
        discount_total=discount_total,
        discounted_subtotal=discounted_subtotal,

        vat_enabled=vat_details["vat_enabled"],
        vat_percentage=vat_details["vat_percentage"],
        vat_amount=vat_amount,

        checkout_total=checkout_total,

        payment_config=payment_config,
        payment_options=payment_options,
    )


# ============================================================
# CREATE ORDER AND RESERVE STOCK
# ============================================================

@storefront_bp.route(
    "/store/<slug>/checkout",
    methods=["POST"],
)
def create_checkout_order(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        return "Storefront not found.", 404

    # ========================================================
    # VERIFY CUSTOMER PUSH NOTIFICATION SUBSCRIPTION
    # ========================================================

    customer_push_token = session.get(
        f"storefront_customer_push_{storefront.id}"
    )

    if not customer_push_token:
        flash(
            "Please enable browser notifications before submitting your order.",
            "warning",
        )
        return redirect(
            url_for("storefront.view_cart", slug=slug)
        )

    customer_push_token_hash = hash_customer_push_token(
        customer_push_token
    )

    customer_push_subscription = (
        CustomerPushSubscription.query
        .filter_by(
            company_id=storefront.company_id,
            storefront_id=storefront.id,
            browser_token_hash=customer_push_token_hash,
            is_active=True,
        )
        .first()
    )

    if not customer_push_subscription:
        flash(
            "Your browser notification subscription could not be verified. Please enable notifications again.",
            "warning",
        )
        return redirect(
            url_for("storefront.view_cart", slug=slug)
        )

    # ========================================================
    # BRANCH
    # ========================================================

    branch_id = session.get(
        f"storefront_branch_{storefront.id}"
    )

    if not branch_id:
        flash("Please select a branch first.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    branch = get_storefront_branch(
        storefront,
        branch_id,
    )

    if not branch:
        flash(
            "The selected branch is unavailable.",
            "warning",
        )
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    # ========================================================
    # CART
    # ========================================================

    cart = get_cart(storefront)

    if (
        cart.get("branch_id") != branch.id
        or not cart.get("items")
    ):
        flash(
            "Your shopping cart is empty.",
            "warning",
        )
        return redirect(
            url_for("storefront.view_cart", slug=slug)
        )

    # ========================================================
    # CUSTOMER DETAILS
    # ========================================================

    name = request.form.get(
        "customer_name", ""
    ).strip()

    email = request.form.get(
        "customer_email", ""
    ).strip().lower()

    phone = request.form.get(
        "customer_phone", ""
    ).strip()

    address = request.form.get(
        "delivery_address", ""
    ).strip()

    city = request.form.get(
        "delivery_city", ""
    ).strip()

    state = request.form.get(
        "delivery_state", ""
    ).strip()

    country = request.form.get(
        "delivery_country", ""
    ).strip()

    delivery_notes = request.form.get(
        "delivery_notes", ""
    ).strip()

    if not name or not phone or not address:
        flash(
            "Name, phone number and delivery address are required.",
            "warning",
        )
        return redirect(
            url_for("storefront.checkout", slug=slug)
        )

    # ========================================================
    # CUSTOMER PAYMENT PREFERENCES
    # ========================================================

    payment_option = request.form.get(
        "payment_option",
        "",
    ).strip().lower()

    payment_method_input = request.form.get(
        "payment_method",
        "",
    ).strip()

    allowed_payment_options = {
        "pay_now",
        "pay_on_delivery",
        "delivery_fee_now",
    }

    if payment_option not in allowed_payment_options:
        flash(
            "Please select a valid payment preference.",
            "warning",
        )
        return redirect(
            url_for("storefront.checkout", slug=slug)
        )

    payment_config, payment_options = (
        get_storefront_payment_options(
            storefront.company_id
        )
    )

    selected_payment_method = None

    if payment_option == "pay_on_delivery":

        selected_payment_method = "Pay on Delivery"

    else:

        selected_payment_method = get_selected_payment_method(
            payment_method_input
        )

        if not selected_payment_method:
            flash(
                "Please select a valid payment method.",
                "warning",
            )
            return redirect(
                url_for("storefront.checkout", slug=slug)
            )

        method_keys = {
            "Paystack": "paystack",
            "Bank Transfer": "bank_transfer",
            "PayPal Manual": "paypal_manual",
            "PayPal API": "paypal_api",
        }

        method_key = method_keys.get(
            selected_payment_method
        )

        if (
            not method_key
            or not payment_options.get(method_key)
        ):
            flash(
                "The selected payment method is not currently available. "
                "Please select another method.",
                "warning",
            )
            return redirect(
                url_for("storefront.checkout", slug=slug)
            )

    # ========================================================
    # CREATE ORDER
    # ========================================================

    try:

        # IMPORTANT:
        # Do not use begin_nested() here.
        # SQLite was failing while releasing the savepoint.
        #
        # no_autoflush prevents unnecessary automatic flushes.
        # Explicit flushes below are still allowed.

        with db.session.no_autoflush:

            # ------------------------------------------------
            # COMPANY CURRENCY
            # ------------------------------------------------

            company_settings = CompanySetting.query.filter_by(
                company_id=storefront.company_id
            ).first()

            currency = (
                company_settings.currency_code
                if company_settings
                and company_settings.currency_code
                else "NGN"
            )

            currency = currency.strip().upper()

            # ------------------------------------------------
            # FINAL PAYPAL API VALIDATION
            # ------------------------------------------------

            if (
                selected_payment_method == "PayPal API"
                and not is_paypal_api_currency_supported(currency)
            ):
                raise ValueError(
                    f"PayPal API is not available for {currency}. "
                    "Please choose another payment method."
                )

            # ------------------------------------------------
            # CUSTOMER
            # ------------------------------------------------

            customer = get_or_create_storefront_customer(
                company_id=storefront.company_id,
                name=name,
                email=email,
                phone=phone,
                address=address,
            )

            # ------------------------------------------------
            # VALIDATE CART ITEMS AND CALCULATE FINANCIALS
            # ------------------------------------------------

            original_subtotal = Decimal("0.00")
            discount_total = Decimal("0.00")

            order_lines = []

            reservation_totals = {}
            reservation_stocks = {}

            for key, item in cart.get("items", {}).items():

                item_type = item.get("item_type")

                try:
                    item_id = int(item.get("item_id"))

                except (TypeError, ValueError):
                    raise ValueError(
                        "An invalid item was found in your cart."
                    )

                quantity = quantity_value(
                    item.get("quantity")
                )

                if quantity <= 0:
                    raise ValueError(
                        "Invalid item quantity."
                    )

                # ============================================
                # PRODUCT
                # ============================================

                if item_type == "product":

                    product, _ = get_storefront_product(
                        storefront,
                        branch,
                        item_id,
                    )

                    stock = (
                        BranchStock.query
                        .filter_by(
                            branch_id=branch.id,
                            product_id=product.id,
                        )
                        .with_for_update()
                        .first()
                    )

                    if not stock:
                        raise ValueError(
                            f"{product.name} is unavailable at this branch."
                        )

                    original_price = money(
                        get_product_branch_price(
                            stock,
                            product,
                        )
                    )

                    pricing = get_storefront_product_pricing(
                        product,
                        original_price,
                        quantity,
                    )

                    original_subtotal += pricing["original_total"]
                    discount_total += pricing["discount"]

                    order_lines.append({
                        "item_type": "product",
                        "product_id": product.id,
                        "service_id": None,
                        "item_name": product.name,
                        "item_code": (
                            stock.branch_sku
                            or product.sku
                            or ""
                        ),
                        "quantity": quantity,
                        "unit_price": pricing["original_unit_price"],
                        "discount": pricing["discount"],
                        "total": pricing["total"],
                    })

                    reservation_totals[product.id] = (
                        reservation_totals.get(
                            product.id,
                            Decimal("0"),
                        )
                        + quantity
                    )

                    reservation_stocks[product.id] = stock

                # ============================================
                # SERVICE
                # ============================================

                elif item_type == "service":

                    service = get_storefront_service(
                        storefront,
                        item_id,
                    )

                    price = money(service.price)

                    line_total = money(
                        price * quantity
                    )

                    original_subtotal += line_total

                    order_lines.append({
                        "item_type": "service",
                        "product_id": None,
                        "service_id": service.id,
                        "item_name": service.name,
                        "item_code": service.service_code or "",
                        "quantity": quantity,
                        "unit_price": price,
                        "discount": Decimal("0.00"),
                        "total": line_total,
                    })

                else:
                    raise ValueError(
                        "An invalid item type was found in your cart."
                    )

            if not order_lines:
                raise ValueError(
                    "Your cart contains no valid items."
                )

            original_subtotal = money(original_subtotal)
            discount_total = money(discount_total)

            discounted_subtotal = money(
                original_subtotal - discount_total
            )

            # ------------------------------------------------
            # CHECK AGGREGATED PRODUCT AVAILABILITY
            # ------------------------------------------------

            for product_id, required_quantity in (
                reservation_totals.items()
            ):

                stock = reservation_stocks[product_id]

                available = get_product_available_quantity(
                    stock
                )

                if required_quantity > available:

                    product_name = (
                        stock.product.name
                        if stock.product
                        else "A product"
                    )

                    raise ValueError(
                        f"Only {available} units of "
                        f"{product_name} are currently available."
                    )

            # ------------------------------------------------
            # VAT CALCULATION
            # ------------------------------------------------

            vat_details = get_storefront_vat_details(
                company_settings,
                discounted_subtotal,
            )

            vat_amount = vat_details["vat_amount"]

            # Keep legacy tax field for compatibility.
            tax = Decimal("0.00")

            # Delivery fee will be quoted later.
            delivery_fee = Decimal("0.00")

            total = money(
                discounted_subtotal
                + vat_amount
                + delivery_fee
            )

            if total <= 0:
                raise ValueError(
                    "Invalid order total."
                )

            # ------------------------------------------------
            # CREATE ONLINE ORDER
            # ------------------------------------------------

            order = OnlineOrder(
                company_id=storefront.company_id,
                branch_id=branch.id,
                customer_id=customer.id,

                customer_access_token=secrets.token_urlsafe(48),

                order_number=generate_online_order_number(
                    storefront.company_id
                ),

                customer_name=name,
                customer_email=email,
                customer_phone=phone,

                delivery_address=address,
                delivery_city=city or None,
                delivery_state=state or None,
                delivery_country=country or None,
                delivery_instructions=delivery_notes or None,

                subtotal=original_subtotal,
                discount=discount_total,
                tax=tax,
                vat_amount=vat_amount,
                delivery_fee=delivery_fee,
                total=total,
                currency=currency,

                payment_option=payment_option,
                payment_method=selected_payment_method,

                payment_status="Pending",
                amount_paid=Decimal("0.00"),
                paid_at=None,

                order_status="Awaiting Confirmation",

                delivery_fee_status="Pending Quote",
                delivery_fee_quoted_at=None,
                delivery_fee_accepted_at=None,

                delivery_status="Pending",

                dispatched_at=None,
                delivered_at=None,
            )

            db.session.add(order)

            # Flush the order to obtain its database ID.
            db.session.flush()

            # ------------------------------------------------
            # LINK CUSTOMER PUSH SUBSCRIPTION TO ORDER
            # ------------------------------------------------

            customer_order_subscription = (
                CustomerPushSubscriptionOrder(
                    subscription_id=customer_push_subscription.id,
                    order_id=order.id,
                )
            )

            db.session.add(
                customer_order_subscription
            )

            # ------------------------------------------------
            # CREATE ORDER ITEM SNAPSHOTS
            # ------------------------------------------------

            for line in order_lines:

                order_item = OnlineOrderItem(
                    order_id=order.id,
                    item_type=line["item_type"],
                    product_id=line["product_id"],
                    service_id=line["service_id"],
                    item_name=line["item_name"],
                    item_code=line["item_code"],
                    quantity=line["quantity"],
                    unit_price=line["unit_price"],
                    discount=line["discount"],
                    total=line["total"],
                )

                db.session.add(order_item)

            # ------------------------------------------------
            # RESERVE BRANCH STOCK
            # ------------------------------------------------

            expires_at = (
                datetime.now(timezone.utc)
                + timedelta(days=RESERVATION_DAYS)
            )

            for product_id, quantity in (
                reservation_totals.items()
            ):

                stock = reservation_stocks[product_id]

                stock.reserved_quantity = (
                    quantity_value(
                        stock.reserved_quantity
                    )
                    + quantity
                )

                reservation = StorefrontStockReservation(
                    company_id=storefront.company_id,
                    branch_id=branch.id,
                    product_id=product_id,
                    order_id=order.id,
                    quantity=quantity,
                    status="Active",
                    expires_at=expires_at,
                )

                db.session.add(reservation)

            # ------------------------------------------------
            # ORDER STATUS HISTORY
            # ------------------------------------------------

            payment_description = {
                "pay_now": (
                    "Customer selected Pay Now."
                ),

                "pay_on_delivery": (
                    "Customer selected Pay on Delivery."
                ),

                "delivery_fee_now": (
                    "Customer selected to pay the delivery fee "
                    "and settle the remaining balance on delivery."
                ),
            }

            db.session.add(
                OnlineOrderStatusHistory(
                    order_id=order.id,
                    status_type="order",
                    old_status=None,
                    new_status="Awaiting Confirmation",
                    notes=(
                        "Customer submitted an online storefront order. "
                        "Awaiting company confirmation and delivery quotation. "
                        + payment_description[payment_option]
                        + (
                            f" Selected payment method: "
                            f"{selected_payment_method}."
                        )
                    ),
                    updated_by=None,
                )
            )

            # Explicitly flush all pending order records.
            db.session.flush()

        # ====================================================
        # COMMIT ORDER ONCE
        # ====================================================

        db.session.commit()

        # ====================================================
        # NEW STOREFRONT ORDER NOTIFICATION
        # ====================================================

        try:

            notify_success(
                company_id=storefront.company_id,
                branch_id=branch.id,
                title="New Storefront Order",
                message=(
                    f"New online order {order.order_number} "
                    f"has been submitted by {order.customer_name}. "
                    "Awaiting confirmation."
                ),
                notification_category="storefront_order",
                reference_type="online_order",
                reference_id=order.id,
                link=url_for(
                    "storefront_admin.order_detail",
                    order_id=order.id,
                ),
            )

        except Exception:

            current_app.logger.exception(
                "Failed to create storefront new order notification "
                "for order %s.",
                order.id,
            )

        # ====================================================
        # REMEMBER ORDER IN CUSTOMER SESSION
        # ====================================================

        orders_session_key = (
            f"storefront_customer_orders_{storefront.id}"
        )

        customer_order_ids = session.get(
            orders_session_key,
            [],
        )

        if not isinstance(customer_order_ids, list):
            customer_order_ids = []

        if order.id not in customer_order_ids:
            customer_order_ids.append(order.id)

        session[orders_session_key] = customer_order_ids

        # ====================================================
        # CLEAR SUBMITTED CART
        # ====================================================

        session.pop(
            get_cart_key(storefront),
            None,
        )

        flash(
            (
                f"Your order {order.order_number} has been submitted. "
                "The company will review your order and confirm "
                "the delivery charge and payment arrangements."
            ),
            "success",
        )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=order.customer_access_token,
            )
        )

    except ValueError as exc:

        db.session.rollback()

        flash(
            str(exc),
            "warning",
        )

        return redirect(
            url_for("storefront.checkout", slug=slug)
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Storefront checkout failed."
        )

        flash(
            "We could not submit your order. Please try again.",
            "danger",
        )

        return redirect(
            url_for("storefront.checkout", slug=slug)
        )


# ============================================================
# REQUEST CUSTOMER ORDER HISTORY VERIFICATION CODE
# ============================================================

@storefront_bp.route(
    "/store/<slug>/my-order/request-code",
    methods=["POST"],
)
def request_customer_order_history_code(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    email = (
        request.form.get("email") or ""
    ).strip().lower()

    if not email or len(email) > 150:
        flash(
            "Please enter a valid email address.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.my_recent_order",
                slug=slug,
            )
        )

    # ========================================================
    # SESSION KEYS
    # ========================================================

    pending_key = (
        f"storefront_order_history_pending_{storefront.id}"
    )

    auth_key = (
        f"storefront_order_history_auth_{storefront.id}"
    )

    # Prevent previously verified email access from carrying
    # over when another email is submitted.
    session.pop(auth_key, None)

    session[pending_key] = email

    now = datetime.now(timezone.utc)

    generic_message = (
        "If matching orders exist for this email address, "
        "a verification code will be sent shortly."
    )

    try:

        # ----------------------------------------------------
        # CHECK WHETHER THIS EMAIL HAS ORDERS
        # ----------------------------------------------------

        has_orders = (
            db.session.query(OnlineOrder.id)
            .filter(
                OnlineOrder.company_id == storefront.company_id,
                db.func.lower(
                    OnlineOrder.customer_email
                ) == email,
            )
            .first()
            is not None
        )

        if not has_orders:

            flash(
                generic_message,
                "info",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # CHECK LATEST VERIFICATION RECORD
        # ----------------------------------------------------

        latest_verification = (
            StorefrontOrderVerification.query
            .filter_by(
                company_id=storefront.company_id,
                email=email,
            )
            .order_by(
                StorefrontOrderVerification.created_at.desc(),
                StorefrontOrderVerification.id.desc(),
            )
            .first()
        )

        # ----------------------------------------------------
        # ENFORCE RESEND COOLDOWN
        # ----------------------------------------------------

        if latest_verification:

            last_sent_at = latest_verification.last_sent_at

            if last_sent_at.tzinfo is None:
                last_sent_at = last_sent_at.replace(
                    tzinfo=timezone.utc
                )

            elapsed_seconds = (
                now - last_sent_at
            ).total_seconds()

            if elapsed_seconds < 60:

                flash(
                    generic_message,
                    "info",
                )

                return redirect(
                    url_for(
                        "storefront.my_recent_order",
                        slug=slug,
                    )
                )

        # ----------------------------------------------------
        # GENERATE AND HASH OTP
        # ----------------------------------------------------

        code = generate_storefront_order_code()

        code_hash = hash_storefront_order_code(
            storefront.company_id,
            email,
            code,
        )

        # ----------------------------------------------------
        # SAVE VERIFICATION RECORD FIRST
        # ----------------------------------------------------

        verification = StorefrontOrderVerification(
            company_id=storefront.company_id,
            email=email,
            code_hash=code_hash,
            expires_at=(
                now + timedelta(minutes=10)
            ),
            attempts=0,
            last_sent_at=now,
            is_used=False,
            verified_at=None,
        )

        db.session.add(verification)
        db.session.commit()

        # ----------------------------------------------------
        # SEND VERIFICATION EMAIL
        # ----------------------------------------------------

        email_sent = send_storefront_order_verification_email(
            email,
            code,
        )

        if not email_sent:

            # Invalidate the code if email delivery fails.
            verification.is_used = True
            db.session.commit()

            current_app.logger.error(
                "Could not send storefront order "
                "verification email for company %s.",
                storefront.company_id,
            )

            flash(
                "We could not send your verification code. "
                "Please try again later.",
                "danger",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        flash(
            generic_message,
            "success",
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Storefront order verification request failed."
        )

        flash(
            "We could not process your request. Please try again.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront.my_recent_order",
            slug=slug,
        )
    )


# ============================================================
# VERIFY CUSTOMER ORDER HISTORY EMAIL
# ============================================================

@storefront_bp.route(
    "/store/<slug>/my-order/verify-code",
    methods=["POST"],
)
def verify_customer_order_history_code(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    pending_key = (
        f"storefront_order_history_pending_{storefront.id}"
    )

    auth_key = (
        f"storefront_order_history_auth_{storefront.id}"
    )

    email = (
        session.get(pending_key) or ""
    ).strip().lower()

    code = (
        request.form.get("code") or ""
    ).strip()

    # --------------------------------------------------------
    # REQUIRE A PENDING EMAIL
    # --------------------------------------------------------

    if not email:

        flash(
            "Please request a new verification code.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.my_recent_order",
                slug=slug,
            )
        )

    # --------------------------------------------------------
    # VALIDATE OTP FORMAT
    # --------------------------------------------------------

    if (
        len(code) != 6
        or not code.isdigit()
    ):

        flash(
            "Enter a valid six-digit verification code.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.my_recent_order",
                slug=slug,
            )
        )

    now = datetime.now(timezone.utc)

    try:

        # ----------------------------------------------------
        # GET THE MOST RECENT VERIFICATION RECORD
        # ----------------------------------------------------

        verification = (
            StorefrontOrderVerification.query
            .filter_by(
                company_id=storefront.company_id,
                email=email,
            )
            .order_by(
                StorefrontOrderVerification.created_at.desc(),
                StorefrontOrderVerification.id.desc(),
            )
            .with_for_update()
            .first()
        )

        if not verification:

            session.pop(auth_key, None)

            flash(
                "The verification code is invalid or has expired. "
                "Please request another code.",
                "warning",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # CHECK WHETHER CODE HAS ALREADY BEEN USED
        # ----------------------------------------------------

        if verification.is_used:

            session.pop(auth_key, None)

            flash(
                "This verification code is no longer valid. "
                "Please request another code.",
                "warning",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # CHECK ATTEMPT LIMIT
        # ----------------------------------------------------

        if (
            verification.attempts
            >= STOREFRONT_OTP_MAX_ATTEMPTS
        ):

            verification.is_used = True

            db.session.commit()

            session.pop(auth_key, None)

            flash(
                "Too many incorrect attempts. "
                "Please request a new verification code.",
                "danger",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # CHECK EXPIRATION
        # ----------------------------------------------------

        expires_at = verification.expires_at

        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(
                tzinfo=timezone.utc
            )

        if expires_at <= now:

            verification.is_used = True

            db.session.commit()

            session.pop(auth_key, None)

            flash(
                "Your verification code has expired. "
                "Please request another code.",
                "warning",
            )

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # VERIFY THE OTP
        # ----------------------------------------------------

        is_valid = verify_storefront_order_code(
            storefront.company_id,
            email,
            code,
            verification.code_hash,
        )

        if not is_valid:

            verification.attempts += 1

            if (
                verification.attempts
                >= STOREFRONT_OTP_MAX_ATTEMPTS
            ):

                verification.is_used = True

                flash(
                    "Too many incorrect attempts. "
                    "Please request a new verification code.",
                    "danger",
                )

            else:

                remaining_attempts = (
                    STOREFRONT_OTP_MAX_ATTEMPTS
                    - verification.attempts
                )

                flash(
                    "Incorrect verification code. "
                    f"{remaining_attempts} attempt(s) remaining.",
                    "warning",
                )

            db.session.commit()

            session.pop(auth_key, None)

            return redirect(
                url_for(
                    "storefront.my_recent_order",
                    slug=slug,
                )
            )

        # ----------------------------------------------------
        # SUCCESSFUL VERIFICATION
        # ----------------------------------------------------

        verification.is_used = True
        verification.verified_at = now

        db.session.commit()

        # ----------------------------------------------------
        # GRANT TEMPORARY ORDER HISTORY ACCESS
        # ----------------------------------------------------

        access_expires_at = (
            now + timedelta(minutes=30)
        )

        session[auth_key] = {
            "company_id": storefront.company_id,
            "email": email,
            "expires_at": access_expires_at.isoformat(),
        }

        session.pop(pending_key, None)

        flash(
            "Your email has been verified. "
            "Your order history is now available.",
            "success",
        )

        return redirect(
            url_for(
                "storefront.my_recent_order",
                slug=slug,
            )
        )

    except Exception:

        db.session.rollback()

        session.pop(auth_key, None)

        current_app.logger.exception(
            "Storefront customer order history verification failed."
        )

        flash(
            "We could not verify your code. Please try again.",
            "danger",
        )

        return redirect(
            url_for(
                "storefront.my_recent_order",
                slug=slug,
            )
        )


# ============================================================
# CUSTOMER ORDER HISTORY
# ============================================================

@storefront_bp.route("/store/<slug>/my-order")
def my_recent_order(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    # ========================================================
    # SESSION KEYS
    # ========================================================

    pending_key = (
        f"storefront_order_history_pending_{storefront.id}"
    )

    auth_key = (
        f"storefront_order_history_auth_{storefront.id}"
    )

    # ========================================================
    # DEFAULT TEMPLATE VALUES
    # ========================================================

    history_verified = False
    history_email = None

    pending_email = (
        session.get(pending_key) or ""
    ).strip().lower() or None

    orders = []

    # ========================================================
    # CHECK VERIFIED EMAIL ACCESS
    # ========================================================

    history_auth = session.get(auth_key)

    if isinstance(history_auth, dict):

        auth_company_id = history_auth.get("company_id")

        auth_email = (
            history_auth.get("email") or ""
        ).strip().lower()

        expires_at = history_auth.get("expires_at")

        try:
            expires_at = datetime.fromisoformat(expires_at)

            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(
                    tzinfo=timezone.utc
                )

        except (TypeError, ValueError):
            expires_at = None

        now = datetime.now(timezone.utc)

        # ----------------------------------------------------
        # VERIFY SESSION COMPANY AND EXPIRATION
        # ----------------------------------------------------

        if (
            auth_company_id == storefront.company_id
            and auth_email
            and expires_at
            and expires_at > now
        ):

            history_verified = True
            history_email = auth_email

            # ------------------------------------------------
            # FETCH ALL ORDERS FOR VERIFIED EMAIL
            # ------------------------------------------------

            orders = (
                OnlineOrder.query
                .filter(
                    OnlineOrder.company_id
                    == storefront.company_id,

                    db.func.lower(
                        OnlineOrder.customer_email
                    ) == auth_email,
                )
                .order_by(
                    OnlineOrder.created_at.desc(),
                    OnlineOrder.id.desc(),
                )
                .all()
            )

        else:

            # Expired or invalid authorization.
            session.pop(auth_key, None)

    # ========================================================
    # STOREFRONT BRANDING
    # ========================================================

    logo_url = get_storefront_logo_url(storefront)

    # ========================================================
    # RENDER ORDER HISTORY
    # ========================================================

    return render_template(
        "storefront/my_orders.html",
        storefront=storefront,
        logo_url=logo_url,
        orders=orders,
        history_verified=history_verified,
        history_email=history_email,
        pending_email=pending_email,
    )


# ============================================================
# RESET CUSTOMER ORDER HISTORY EMAIL
# ============================================================

@storefront_bp.route(
    "/store/<slug>/my-order/change-email",
    methods=["POST"],
)
def change_customer_order_history_email(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    pending_key = (
        f"storefront_order_history_pending_{storefront.id}"
    )

    auth_key = (
        f"storefront_order_history_auth_{storefront.id}"
    )

    # Clear the pending email and verified access.
    session.pop(pending_key, None)
    session.pop(auth_key, None)

    flash(
        "You can now enter a different email address.",
        "info",
    )

    return redirect(
        url_for(
            "storefront.my_recent_order",
            slug=slug,
        )
    )


# ============================================================
# CUSTOMER BROWSER PUSH SUBSCRIPTION
# ============================================================

@storefront_bp.route(
    "/store/<slug>/customer-push/subscribe",
    methods=["POST"],
)
def subscribe_customer_push(slug):

    storefront = get_storefront_by_slug(slug)

    if not storefront:
        return jsonify({
            "success": False,
            "message": "Storefront not found.",
        }), 404

    data = request.get_json(silent=True) or {}

    endpoint = (data.get("endpoint") or "").strip()

    keys = data.get("keys") or {}

    p256dh = (keys.get("p256dh") or "").strip()

    auth = (keys.get("auth") or "").strip()

    if (
        not endpoint.startswith("https://")
        or not p256dh
        or not auth
    ):
        return jsonify({
            "success": False,
            "message": "Invalid push subscription data.",
        }), 400

    token = get_customer_push_session_token(storefront)

    token_hash = hash_customer_push_token(token)

    try:

        subscription = (
            CustomerPushSubscription.query
            .filter_by(
                storefront_id=storefront.id,
                endpoint=endpoint,
            )
            .first()
        )

        if subscription:

            subscription.company_id = storefront.company_id
            subscription.browser_token_hash = token_hash
            subscription.p256dh = p256dh
            subscription.auth = auth
            subscription.user_agent = request.headers.get(
                "User-Agent"
            )
            subscription.is_active = True

        else:

            subscription = CustomerPushSubscription(
                company_id=storefront.company_id,
                storefront_id=storefront.id,
                browser_token_hash=token_hash,
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                user_agent=request.headers.get("User-Agent"),
                is_active=True,
            )

            db.session.add(subscription)

        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Browser notifications enabled successfully.",
        }), 200

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Failed to save customer push subscription "
            "for storefront %s.",
            storefront.id,
        )

        return jsonify({
            "success": False,
            "message": "Could not enable notifications. Please try again.",
        }), 500
