
import hashlib
import hmac
import json
import logging
import secrets
from app.storefront.admin import send_customer_order_push
from app.utils.company_settings import format_currency
from app.notifications.service import notify_success
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests

from werkzeug.exceptions import HTTPException

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    request,
    url_for,
)

from sqlalchemy import func

from .helpers import get_storefront_by_slug

from app.extensions import db

from app.models import (
    BranchStock,
    Sale,
    SaleItem,
    Payment,
    StorefrontPayment,
    StorefrontPaymentConfig,
    StorefrontStockReservation,
    OnlineOrder,
    OnlineOrderStatusHistory,
)

from app.storage.storage import (
    upload_payment_evidence,
    delete_payment_evidence,
)

from app.storefront.admin import (
    create_normal_payment_record,
)

from .helpers import money, to_decimal

from app.utils.document_numbers import generate_company_invoice_number


logger = logging.getLogger(__name__)

storefront_payment_bp = Blueprint(
    "storefront_payment",
    __name__,
    url_prefix="/storefront/payment",
)

PAYSTACK_BASE_URL = "https://api.paystack.co"
PAYSTACK_TIMEOUT = 30

PAYPAL_SANDBOX_BASE_URL = "https://api-m.sandbox.paypal.com"
PAYPAL_LIVE_BASE_URL = "https://api-m.paypal.com"
PAYPAL_TIMEOUT = 30

# PayPal API currency eligibility.
# NGN is deliberately excluded.
PAYPAL_SUPPORTED_CURRENCIES = {
    "AUD",
    "BRL",
    "CAD",
    "CNY",
    "CZK",
    "DKK",
    "EUR",
    "HKD",
    "HUF",
    "ILS",
    "JPY",
    "MYR",
    "MXN",
    "TWD",
    "NZD",
    "NOK",
    "PHP",
    "PLN",
    "GBP",
    "RUB",
    "SGD",
    "SEK",
    "CHF",
    "THB",
    "USD",
}

RESERVATION_STATUS_ACTIVE = "Active"
RESERVATION_STATUS_CONSUMED = "Consumed"
RESERVATION_STATUS_RELEASED = "Released"

PAYMENT_PURPOSE_ORDER_BALANCE = "order_balance"
PAYMENT_PURPOSE_DELIVERY_FEE = "delivery_fee"


# ============================================================
# GENERAL HELPERS
# ============================================================

def decimal_value(value):
    try:
        return Decimal(str(value or "0"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def money_value(value):
    return decimal_value(value).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def utc_now():
    return datetime.now(timezone.utc)


def normalize_datetime(value):
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value


def get_company_payment_config(company_id):
    return StorefrontPaymentConfig.query.filter_by(
        company_id=company_id
    ).first()


def parse_gateway_response(value):
    if isinstance(value, dict):
        return value

    if not value:
        return {}

    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


# ============================================================
# PAYSTACK HELPERS
# ============================================================

def get_company_paystack_secret(config):
    if not config or not config.secret_key_encrypted:
        raise ValueError(
            "The company's Paystack secret key is not configured."
        )

    from .security import decrypt_storefront_secret

    secret = decrypt_storefront_secret(
        config.secret_key_encrypted
    )

    if not secret:
        raise ValueError(
            "The company's Paystack secret key could not be decrypted."
        )

    return secret


def paystack_headers(secret_key):
    return {
        "Authorization": f"Bearer {secret_key}",
        "Content-Type": "application/json",
    }


class PaystackRequestUncertainError(Exception):
    """Paystack may have processed a request, but its response is uncertain."""


def paystack_request(method, endpoint, secret_key, **kwargs):
    try:
        response = requests.request(
            method=method,
            url=f"{PAYSTACK_BASE_URL}{endpoint}",
            headers=paystack_headers(secret_key),
            timeout=PAYSTACK_TIMEOUT,
            **kwargs,
        )

    except requests.exceptions.RequestException as exc:
        raise PaystackRequestUncertainError(
            "The connection to Paystack failed or timed out. "
            "The transaction outcome could not be confirmed."
        ) from exc

    try:
        result = response.json()
    except ValueError as exc:
        if response.status_code >= 500 or response.ok:
            raise PaystackRequestUncertainError(
                "Paystack returned an unreadable response."
            ) from exc

        result = {}

    if response.status_code >= 500 or response.status_code == 408:
        raise PaystackRequestUncertainError(
            f"Paystack returned HTTP {response.status_code}. "
            "The transaction outcome could not be confirmed."
        )

    if not response.ok or not result.get("status"):
        raise ValueError(
            result.get("message")
            or f"Paystack request failed with HTTP {response.status_code}."
        )

    return result


# ============================================================
# PAYPAL API HELPERS
# ============================================================

class PayPalRequestUncertainError(Exception):
    """PayPal may have processed a request, but its response is uncertain."""


def get_paypal_base_url(config):
    if config.paypal_is_test_mode:
        return PAYPAL_SANDBOX_BASE_URL

    return PAYPAL_LIVE_BASE_URL


def get_company_paypal_credentials(config):
    if not config:
        raise ValueError("PayPal configuration was not found.")

    if not config.paypal_api_enabled:
        raise ValueError("PayPal API is not enabled.")

    client_id = (
        getattr(config, "paypal_client_id", None) or ""
    ).strip()

    encrypted_secret = getattr(
        config,
        "paypal_client_secret_encrypted",
        None,
    )

    if not client_id or not encrypted_secret:
        raise ValueError(
            "PayPal API credentials have not been configured."
        )

    from .security import decrypt_storefront_secret

    client_secret = decrypt_storefront_secret(
        encrypted_secret
    )

    if not client_secret:
        raise ValueError(
            "The PayPal API secret could not be decrypted."
        )

    return client_id, client_secret


def validate_paypal_currency(currency):
    currency = str(currency or "").strip().upper()

    if currency not in PAYPAL_SUPPORTED_CURRENCIES:
        raise ValueError(
            f"PayPal API does not support the order currency "
            f"{currency or 'specified currency'}. "
            "Please use another payment method."
        )

    return currency


def paypal_request(
    method,
    endpoint,
    config,
    **kwargs,
):
    client_id, client_secret = get_company_paypal_credentials(
        config
    )

    base_url = get_paypal_base_url(config)

    try:
        response = requests.request(
            method=method,
            url=f"{base_url}{endpoint}",
            auth=(client_id, client_secret),
            timeout=PAYPAL_TIMEOUT,
            **kwargs,
        )

    except requests.exceptions.RequestException as exc:
        raise PayPalRequestUncertainError(
            "The connection to PayPal failed or timed out. "
            "The transaction outcome could not be confirmed."
        ) from exc

    try:
        result = response.json()
    except ValueError as exc:
        if response.status_code >= 500 or response.ok:
            raise PayPalRequestUncertainError(
                "PayPal returned an unreadable response."
            ) from exc

        result = {}

    if response.status_code >= 500 or response.status_code == 408:
        raise PayPalRequestUncertainError(
            f"PayPal returned HTTP {response.status_code}. "
            "The transaction outcome could not be confirmed."
        )

    if not response.ok:
        message = (
            result.get("message")
            or result.get("error_description")
            or result.get("name")
            or f"PayPal request failed with HTTP {response.status_code}."
        )

        raise ValueError(message)

    return result


def get_paypal_access_token(config):
    client_id, client_secret = get_company_paypal_credentials(
        config
    )

    base_url = get_paypal_base_url(config)

    try:
        response = requests.post(
            f"{base_url}/v1/oauth2/token",
            auth=(client_id, client_secret),
            headers={
                "Accept": "application/json",
                "Accept-Language": "en_US",
            },
            data={
                "grant_type": "client_credentials",
            },
            timeout=PAYPAL_TIMEOUT,
        )

    except requests.exceptions.RequestException as exc:
        raise PayPalRequestUncertainError(
            "Could not connect to PayPal to obtain an access token."
        ) from exc

    try:
        result = response.json()
    except ValueError as exc:
        if response.status_code >= 500 or response.ok:
            raise PayPalRequestUncertainError(
                "PayPal returned an unreadable authentication response."
            ) from exc

        result = {}

    if response.status_code >= 500 or response.status_code == 408:
        raise PayPalRequestUncertainError(
            "PayPal authentication is temporarily unavailable."
        )

    if not response.ok:
        raise ValueError(
            result.get("error_description")
            or result.get("message")
            or "PayPal authentication failed."
        )

    access_token = result.get("access_token")

    if not access_token:
        raise ValueError(
            "PayPal did not return an access token."
        )

    return access_token


def paypal_api_request(
    method,
    endpoint,
    access_token,
    request_id=None,
    **kwargs,
):
    base_url = (
        PAYPAL_SANDBOX_BASE_URL
        if kwargs.pop("_sandbox", False)
        else PAYPAL_LIVE_BASE_URL
    )

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    if request_id:
        headers["PayPal-Request-Id"] = str(request_id)

    supplied_headers = kwargs.pop("headers", None) or {}
    headers.update(supplied_headers)

    try:
        response = requests.request(
            method=method,
            url=f"{base_url}{endpoint}",
            headers=headers,
            timeout=PAYPAL_TIMEOUT,
            **kwargs,
        )

    except requests.exceptions.RequestException as exc:
        raise PayPalRequestUncertainError(
            "The connection to PayPal failed or timed out."
        ) from exc

    try:
        result = response.json()
    except ValueError as exc:
        if response.status_code >= 500 or response.ok:
            raise PayPalRequestUncertainError(
                "PayPal returned an unreadable response."
            ) from exc

        result = {}

    if response.status_code >= 500 or response.status_code == 408:
        raise PayPalRequestUncertainError(
            f"PayPal returned HTTP {response.status_code}."
        )

    if not response.ok:
        details = result.get("details") or []
        detail_message = (
            details[0].get("description")
            if details and isinstance(details[0], dict)
            else None
        )

        raise ValueError(
            detail_message
            or result.get("message")
            or result.get("name")
            or f"PayPal request failed with HTTP {response.status_code}."
        )

    return result


def paypal_api_request_with_config(
    method,
    endpoint,
    access_token,
    config,
    request_id=None,
    **kwargs,
):
    base_url = get_paypal_base_url(config)

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    if request_id:
        headers["PayPal-Request-Id"] = str(request_id)

    supplied_headers = kwargs.pop("headers", None) or {}
    headers.update(supplied_headers)

    try:
        response = requests.request(
            method=method,
            url=f"{base_url}{endpoint}",
            headers=headers,
            timeout=PAYPAL_TIMEOUT,
            **kwargs,
        )

    except requests.exceptions.RequestException as exc:
        raise PayPalRequestUncertainError(
            "The connection to PayPal failed or timed out."
        ) from exc

    try:
        result = response.json()
    except ValueError as exc:
        if response.status_code >= 500 or response.ok:
            raise PayPalRequestUncertainError(
                "PayPal returned an unreadable response."
            ) from exc

        result = {}

    if response.status_code >= 500 or response.status_code == 408:
        raise PayPalRequestUncertainError(
            f"PayPal returned HTTP {response.status_code}."
        )

    if not response.ok:
        details = result.get("details") or []
        detail_message = (
            details[0].get("description")
            if details and isinstance(details[0], dict)
            else None
        )

        raise ValueError(
            detail_message
            or result.get("message")
            or result.get("name")
            or f"PayPal request failed with HTTP {response.status_code}."
        )

    return result


def get_paypal_approval_url(paypal_order):
    for link in paypal_order.get("links", []):
        if link.get("rel") in ("approve", "payer-action"):
            return link.get("href")

    return None


def get_paypal_capture_data(paypal_order):
    purchase_units = paypal_order.get("purchase_units") or []

    if not purchase_units:
        raise ValueError(
            "PayPal did not return a purchase unit."
        )

    purchase_unit = purchase_units[0]
    payments = purchase_unit.get("payments") or {}
    captures = payments.get("captures") or []

    if not captures:
        raise ValueError(
            "PayPal did not return a completed payment capture."
        )

    capture = captures[0]

    return purchase_unit, capture


# ============================================================
# ORDER HELPERS
# ============================================================

def get_storefront_order(slug, order_id):
    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    order = OnlineOrder.query.filter_by(
        id=order_id,
        company_id=storefront.company_id,
    ).first()

    if not order:
        abort(404)

    return storefront, order


def get_customer_order_by_token(token):
    order = OnlineOrder.query.filter_by(
        customer_access_token=token
    ).first()

    if not order or not order.company:
        abort(404)

    if not order.company.is_active:
        abort(404)

    return order


def add_order_history(
    order,
    status_type,
    old_status,
    new_status,
    notes=None,
):
    history = OnlineOrderStatusHistory(
        order_id=order.id,
        status_type=status_type,
        old_status=old_status,
        new_status=new_status,
        notes=notes,
        updated_by=None,
    )

    db.session.add(history)


def get_outstanding_balance(order):
    """Return the outstanding goods balance only."""

    order_total = money_value(order.total or 0)
    delivery_fee = money_value(order.delivery_fee or 0)
    goods_paid = money_value(order.amount_paid or 0)

    goods_total = max(
        order_total - delivery_fee,
        Decimal("0.00"),
    )

    return max(
        goods_total - goods_paid,
        Decimal("0.00"),
    )

def get_successful_payment_total(order, payment_purpose):
    total = (
        db.session.query(
            func.coalesce(
                func.sum(StorefrontPayment.amount),
                0,
            )
        )
        .filter(
            StorefrontPayment.order_id == order.id,
            StorefrontPayment.payment_purpose == payment_purpose,
            StorefrontPayment.status == "Success",
        )
        .scalar()
    )

    return money_value(total)



def get_outstanding_balance(order):
    """Return the outstanding goods balance only."""

    order_total = money_value(order.total or 0)
    delivery_fee = money_value(order.delivery_fee or 0)
    goods_paid = money_value(order.amount_paid or 0)

    goods_total = max(
        order_total - delivery_fee,
        Decimal("0.00"),
    )

    return max(
        goods_total - goods_paid,
        Decimal("0.00"),
    )


def get_order_outstanding_balance(order):
    """Compatibility wrapper for existing callers."""

    return get_outstanding_balance(order)


def get_order_outstanding_balance(order):
    """
    Return outstanding goods balance only.
    """

    total = money(order.total or 0)
    delivery_fee = money(order.delivery_fee or 0)
    paid = money(order.amount_paid or 0)

    goods_total = max(
        total - delivery_fee,
        Decimal("0.00"),
    )

    return max(
        goods_total - paid,
        Decimal("0.00"),
    )


def get_outstanding_delivery_fee(order):
    """
    Return outstanding delivery-fee balance.
    """

    delivery_fee = money(order.delivery_fee or 0)

    delivery_paid = money(
        get_successful_payment_total(
            order,
            PAYMENT_PURPOSE_DELIVERY_FEE,
        ) or 0
    )

    return max(
        delivery_fee - delivery_paid,
        Decimal("0.00"),
    )

def get_combined_pay_now_amount(order):
    return money_value(
        get_outstanding_balance(order)
        + get_outstanding_delivery_fee(order)
    )

def get_order_payment_purpose(order):
    option = (
        getattr(order, "payment_option", None) or ""
    ).strip().lower()

    if option == "pay_now":
        return PAYMENT_PURPOSE_ORDER_BALANCE

    if option == "delivery_fee_now":
        if order.dispatched_at is not None:
            return PAYMENT_PURPOSE_ORDER_BALANCE

        return PAYMENT_PURPOSE_DELIVERY_FEE

    if option == "pay_on_delivery":
        if order.dispatched_at is not None:
            return PAYMENT_PURPOSE_ORDER_BALANCE

        return None

    return None


def get_combined_pay_now_amount(order):
    return money_value(
        get_outstanding_balance(order)
        + get_outstanding_delivery_fee(order)
    )



def get_payment_amount_due(order, payment_purpose):
    option = (
        getattr(order, "payment_option", None) or ""
    ).strip().lower()

    if payment_purpose == PAYMENT_PURPOSE_DELIVERY_FEE:
        if option != "delivery_fee_now":
            return Decimal("0.00")

        if order.dispatched_at is not None:
            return Decimal("0.00")

        return get_outstanding_delivery_fee(order)

    if payment_purpose == PAYMENT_PURPOSE_ORDER_BALANCE:
        if option == "pay_now":
            return get_combined_pay_now_amount(order)

        if option in ("pay_on_delivery", "delivery_fee_now"):
            if order.dispatched_at is None:
                return Decimal("0.00")

            return get_outstanding_balance(order)

    return Decimal("0.00")


def get_expected_order_payment_method(order):
    method = (
        getattr(order, "payment_method", None) or ""
    ).strip()

    allowed_methods = {
        "Paystack",
        "Bank Transfer",
        "PayPal Manual",
        "PayPal API",
    }

    if method not in allowed_methods:
        return None

    return method


def has_pending_payment_for_purpose(order, payment_purpose):
    return (
        StorefrontPayment.query
        .filter_by(
            company_id=order.company_id,
            order_id=order.id,
            payment_purpose=payment_purpose,
            status="Pending",
        )
        .with_for_update()
        .first()
    )


def validate_payment_order(order):
    if order.order_status in (
        "Cancelled",
        "Payment Review",
        "Returned",
    ):
        return False, "This order cannot accept payment at this time."

    payment_purpose = get_order_payment_purpose(order)

    if payment_purpose is None:
        return False, "This order was not configured for online payment."

    amount_due = get_payment_amount_due(
        order,
        payment_purpose,
    )

    if amount_due <= Decimal("0.00"):
        return False, "There is no outstanding amount for this payment."

    if (
        money_value(order.delivery_fee) > Decimal("0.00")
        and order.delivery_fee_status != "Accepted"
    ):
        return (
            False,
            "Please accept the delivery fee before proceeding with payment.",
        )

    return True, None


def validate_reservations_if_not_dispatched(order):
    if order.order_status in (
        "Dispatched",
        "Delivered",
        "Completed",
    ):
        return True, None

    return validate_order_reservations(order)


# ============================================================
# STOCK RESERVATIONS
# ============================================================

def release_order_reservations(order):
    reservations = (
        StorefrontStockReservation.query
        .filter_by(
            order_id=order.id,
            status=RESERVATION_STATUS_ACTIVE,
        )
        .with_for_update()
        .all()
    )

    released_count = 0

    for reservation in reservations:
        stock = (
            BranchStock.query
            .filter_by(
                branch_id=reservation.branch_id,
                product_id=reservation.product_id,
            )
            .with_for_update()
            .first()
        )

        if stock:
            reserved = decimal_value(stock.reserved_quantity)
            quantity = decimal_value(reservation.quantity)

            stock.reserved_quantity = max(
                Decimal("0"),
                reserved - quantity,
            )

        reservation.status = RESERVATION_STATUS_RELEASED
        reservation.released_at = utc_now()

        released_count += 1

    return released_count


def validate_order_reservations(order):
    required_quantities = {}

    for item in order.items:
        if item.item_type != "product":
            continue

        if not item.product_id:
            return (
                False,
                "An order product is missing its product reference.",
            )

        required_quantities[item.product_id] = (
            required_quantities.get(
                item.product_id,
                Decimal("0"),
            )
            + decimal_value(item.quantity)
        )

    if not required_quantities:
        return True, None

    reservations = (
        StorefrontStockReservation.query
        .filter_by(
            order_id=order.id,
            status=RESERVATION_STATUS_ACTIVE,
        )
        .with_for_update()
        .all()
    )

    if not reservations:
        return False, "No active stock reservations were found."

    reserved_quantities = {}
    now = utc_now()

    for reservation in reservations:
        if reservation.branch_id != order.branch_id:
            return (
                False,
                "A stock reservation belongs to another branch.",
            )

        expires_at = normalize_datetime(reservation.expires_at)

        if not expires_at or expires_at <= now:
            return False, "One or more stock reservations have expired."

        reserved_quantities[reservation.product_id] = (
            reserved_quantities.get(
                reservation.product_id,
                Decimal("0"),
            )
            + decimal_value(reservation.quantity)
        )

    if set(required_quantities) != set(reserved_quantities):
        return False, "Stock reservations do not match the order items."

    for product_id, required_quantity in required_quantities.items():
        if reserved_quantities[product_id] != required_quantity:
            return False, "Reserved quantities do not match the order."

        stock = (
            BranchStock.query
            .filter_by(
                branch_id=order.branch_id,
                product_id=product_id,
            )
            .with_for_update()
            .first()
        )

        if not stock:
            return False, "A reserved product is no longer available."

        if decimal_value(stock.quantity) < required_quantity:
            return False, "There is insufficient physical stock."

        if decimal_value(stock.reserved_quantity) < required_quantity:
            return False, "The branch stock reservation is inconsistent."

    return True, None


def flag_order_for_payment_review(order, reason):
    if not order:
        raise ValueError("Order was not found.")

    if order.order_status == "Payment Review":
        return order

    old_status = order.order_status
    released_count = release_order_reservations(order)

    order.order_status = "Payment Review"

    add_order_history(
        order,
        "order",
        old_status,
        "Payment Review",
        (
            f"{reason} "
            f"Released stock reservations: {released_count}."
        ),
    )

    db.session.commit()

    return order


# ============================================================
# UPDATE ORDER PAYMENT TOTALS
# ============================================================

def update_order_payment_totals(
    order,
    notes,
    old_payment_status=None,
):
    """
    Update the order's goods-payment totals.

    Delivery-fee payments are deliberately excluded.
    """

    successful_payments = (
        db.session.query(
            func.coalesce(
                func.sum(StorefrontPayment.amount),
                0,
            )
        )
        .filter(
            StorefrontPayment.company_id == order.company_id,
            StorefrontPayment.order_id == order.id,
            StorefrontPayment.payment_purpose
            == PAYMENT_PURPOSE_ORDER_BALANCE,
            StorefrontPayment.status == "Success",
        )
        .scalar()
    )

    total_paid = money_value(successful_payments or 0)

    order_total = money_value(order.total or 0)
    delivery_fee = money_value(order.delivery_fee or 0)

    goods_total = max(
        order_total - delivery_fee,
        Decimal("0.00"),
    )

    order.amount_paid = total_paid

    if total_paid >= goods_total:
        order.payment_status = "Paid"
        order.paid_at = order.paid_at or utc_now()

    elif total_paid > Decimal("0.00"):
        order.payment_status = "Partially Paid"
        order.paid_at = None

    else:
        order.payment_status = "Pending"
        order.paid_at = None

    if old_payment_status is not None:
        add_order_history(
            order,
            "payment",
            old_payment_status,
            order.payment_status,
            notes,
        )

    if total_paid > goods_total:
        flag_order_for_payment_review(
            order,
            (
                "Overpayment detected. "
                f"Goods total: {goods_total}; "
                f"successful goods payments: {total_paid}. "
                "Manual review is required."
            ),
        )

# ============================================================
# ALLOCATE COMBINED PAY NOW PAYMENT
# ============================================================




def allocate_combined_pay_now_payment(
    payment,
    order,
    gateway_response,
):
    """
    Split a verified combined Pay Now payment into:

    - Goods payment
    - Delivery-fee payment

    The original gateway transaction ID remains on the
    original StorefrontPayment record.

    The delivery allocation receives its own internal reference
    and does not duplicate the gateway transaction ID.
    """

    if payment.payment_purpose != PAYMENT_PURPOSE_ORDER_BALANCE:
        return payment

    option = (
        getattr(order, "payment_option", None) or ""
    ).strip().lower()

    if option != "pay_now":
        return payment

    # --------------------------------------------------------
    # CHECK EXISTING ALLOCATION
    # --------------------------------------------------------

    response_data = parse_gateway_response(
        payment.gateway_response
    )

    if not isinstance(response_data, dict):
        response_data = {}

    allocation = response_data.get("allocation") or {}

    if allocation.get("processed"):
        return payment

    # --------------------------------------------------------
    # VALIDATE ORDER
    # --------------------------------------------------------

    if order.order_status in (
        "Cancelled",
        "Payment Review",
        "Returned",
    ):
        raise ValueError(
            "This order cannot accept a Pay Now payment."
        )

    if (
        money_value(order.delivery_fee or 0)
        > Decimal("0.00")
        and order.delivery_fee_status != "Accepted"
    ):
        raise ValueError(
            "The delivery fee must be accepted before "
            "the Pay Now payment can be allocated."
        )

    if not payment.gateway_transaction_id:
        raise ValueError(
            "The original gateway transaction ID is missing."
        )

    # --------------------------------------------------------
    # CALCULATE OUTSTANDING AMOUNTS
    # --------------------------------------------------------

    goods_due = money_value(
        get_outstanding_balance(order)
    )

    delivery_due = money_value(
        get_outstanding_delivery_fee(order)
    )

    original_amount = money_value(
        payment.amount
    )

    expected_combined_amount = money_value(
        goods_due + delivery_due
    )

    if original_amount <= Decimal("0.00"):
        raise ValueError(
            "The verified payment amount is invalid."
        )

    if expected_combined_amount <= Decimal("0.00"):
        raise ValueError(
            "There is no outstanding amount to allocate."
        )

    if original_amount != expected_combined_amount:
        raise ValueError(
            "The Pay Now payment amount no longer matches "
            "the outstanding goods balance and delivery fee. "
            "The payment requires manual review."
        )

    # --------------------------------------------------------
    # PREVENT DUPLICATE DELIVERY ALLOCATION
    # --------------------------------------------------------

    existing_allocation = (
        StorefrontPayment.query
        .filter_by(
            company_id=order.company_id,
            order_id=order.id,
            payment_purpose=PAYMENT_PURPOSE_DELIVERY_FEE,
            status="Success",
        )
        .filter(
            StorefrontPayment.gateway_transaction_id.is_(None)
        )
        .all()
    )

    for existing in existing_allocation:

        existing_response = parse_gateway_response(
            existing.gateway_response
        )

        if (
            isinstance(existing_response, dict)
            and existing_response.get("original_reference")
            == payment.reference
        ):
            raise ValueError(
                "A delivery-fee allocation already exists "
                "for this Pay Now transaction."
            )

    # --------------------------------------------------------
    # BUILD ALLOCATION METADATA
    # --------------------------------------------------------

    allocation_data = {
        "processed": True,
        "allocation_type": "combined_pay_now",
        "original_reference": payment.reference,
        "original_gateway_transaction_id": (
            payment.gateway_transaction_id
        ),
        "original_amount": str(original_amount),
        "goods_amount": str(goods_due),
        "delivery_fee_amount": str(delivery_due),
        "allocated_at": utc_now().isoformat(),
    }

    response_data["gateway_response"] = gateway_response
    response_data["allocation"] = allocation_data

    serialized_response = json.dumps(
        response_data,
        default=str,
    )

    # --------------------------------------------------------
    # CASE 1: NO GOODS BALANCE
    # --------------------------------------------------------

    if goods_due <= Decimal("0.00"):

        payment.amount = delivery_due

        payment.payment_purpose = (
            PAYMENT_PURPOSE_DELIVERY_FEE
        )

        payment.gateway_response = serialized_response

        return payment

    # --------------------------------------------------------
    # CASE 2: GOODS BALANCE EXISTS
    # --------------------------------------------------------

    payment.amount = goods_due

    payment.payment_purpose = (
        PAYMENT_PURPOSE_ORDER_BALANCE
    )

    payment.gateway_response = serialized_response

    # --------------------------------------------------------
    # CREATE DELIVERY-FEE ALLOCATION
    # --------------------------------------------------------

    if delivery_due > Decimal("0.00"):

        allocation_reference = (
            f"ALLOC-{order.company_id}-{order.id}-"
            f"{secrets.token_hex(10).upper()}"
        )

        delivery_payment = StorefrontPayment(
            company_id=order.company_id,
            order_id=order.id,

            provider=payment.provider,
            payment_method=payment.payment_method,

            payment_purpose=(
                PAYMENT_PURPOSE_DELIVERY_FEE
            ),

            reference=allocation_reference,

            amount=delivery_due,
            currency=payment.currency,

            status="Success",
            review_status="Not Required",

            paid_at=payment.paid_at or utc_now(),

            gateway_response=json.dumps({
                "allocation_type": "combined_pay_now",
                "original_reference": payment.reference,
                "original_gateway_transaction_id": (
                    payment.gateway_transaction_id
                ),
                "original_amount": str(original_amount),
                "allocated_goods": str(goods_due),
                "allocated_delivery_fee": str(delivery_due),
            }),
        )

        db.session.add(delivery_payment)

    return payment


# ============================================================
# RECORD EXTERNAL PAYMENT SUCCESS
# ============================================================



def record_external_payment_success(
    payment,
    gateway_transaction_id,
    gateway_response,
    payment_method,
):
    payment = (
        StorefrontPayment.query
        .filter_by(
            id=payment.id,
            company_id=payment.company_id,
        )
        .with_for_update()
        .first()
    )

    if not payment:
        raise ValueError("Payment record was not found.")

    order = (
        OnlineOrder.query
        .filter_by(
            id=payment.order_id,
            company_id=payment.company_id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        raise ValueError("Storefront order was not found.")

    if payment.status == "Success":
        return order

    if payment.status != "Pending":
        raise ValueError(
            "Only pending payments can be marked as successful."
        )

    transaction_id = str(
        gateway_transaction_id or ""
    ).strip()

    if not transaction_id:
        raise ValueError(
            "The verified gateway transaction ID is missing."
        )

    duplicate = (
        StorefrontPayment.query
        .filter(
            StorefrontPayment.company_id == payment.company_id,
            StorefrontPayment.gateway_transaction_id
            == transaction_id,
            StorefrontPayment.id != payment.id,
        )
        .first()
    )

    if duplicate:
        raise ValueError(
            "This gateway transaction has already been recorded."
        )

    old_order_payment_status = order.payment_status

    payment.payment_method = payment_method
    payment.paid_at = payment.paid_at or utc_now()
    payment.gateway_transaction_id = transaction_id

    # --------------------------------------------------------
    # ALLOCATE PAY NOW PAYMENT
    # --------------------------------------------------------

    allocate_combined_pay_now_payment(
        payment,
        order,
        gateway_response,
    )

    payment.status = "Success"

    # --------------------------------------------------------
    # UPDATE ORDER GOODS PAYMENT TOTALS
    # --------------------------------------------------------

    update_order_payment_totals(
        order,
        (
            f"{payment.provider} payment was verified. "
            f"Reference: {payment.reference}. "
            f"Payment purpose: {payment.payment_purpose}."
        ),
        old_order_payment_status,
    )

    # --------------------------------------------------------
    # SYNCHRONIZE NORMAL BIZTRACE PAYMENT IF SALE EXISTS
    #
    # Do not create a Sale before dispatch.
    # The dispatch process will synchronize successful
    # goods payments when it creates the Sale.
    # --------------------------------------------------------

    if order.sale_id:

        sale = (
            Sale.query
            .filter_by(
                id=order.sale_id,
                company_id=order.company_id,
                branch_id=order.branch_id,
            )
            .with_for_update()
            .first()
        )

        if not sale:
            raise ValueError(
                "The Sale linked to this storefront order "
                "could not be found."
            )

        # Delivery-fee payments are automatically excluded
        # by create_normal_payment_record().
        create_normal_payment_record(
            payment,
            order,
            sale,
        )

    db.session.commit()

    return order


# ============================================================
# PAYSTACK INITIALIZATION
# ============================================================

@storefront_payment_bp.route(
    "/initialize/<slug>/<int:order_id>",
    methods=["POST"],
)
def initialize(slug, order_id):
    storefront, order = get_storefront_order(
        slug,
        order_id,
    )

    order = (
        OnlineOrder.query
        .filter_by(
            id=order.id,
            company_id=storefront.company_id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    valid_order, error = validate_payment_order(order)

    if not valid_order:
        return jsonify({
            "success": False,
            "message": error,
        }), 400

    payment_purpose = get_order_payment_purpose(order)

    expected_method = get_expected_order_payment_method(order)

    if expected_method != "Paystack":
        return jsonify({
            "success": False,
            "message": (
                "Paystack was not selected as the payment method "
                "for this order."
            ),
        }), 400

    config = get_company_payment_config(
        storefront.company_id
    )

    if not config or not config.is_enabled:
        return jsonify({
            "success": False,
            "message": "Paystack online payment is currently unavailable.",
        }), 400

    if (
        str(config.currency or "").upper()
        != str(order.currency or "").upper()
    ):
        return jsonify({
            "success": False,
            "message": "The payment currency does not match this order.",
        }), 400

    amount = get_payment_amount_due(
        order,
        payment_purpose,
    )

    pending_payment = has_pending_payment_for_purpose(
        order,
        payment_purpose,
    )

    if pending_payment:
        return jsonify({
            "success": False,
            "message": (
                "A payment attempt is already pending. "
                "Please wait for its status to be confirmed."
            ),
            "reference": pending_payment.reference,
        }), 409

    valid, reservation_error = (
        validate_reservations_if_not_dispatched(order)
    )

    if not valid:
        flag_order_for_payment_review(
            order,
            reservation_error,
        )

        return jsonify({
            "success": False,
            "message": (
                "This order requires payment review. "
                "Please contact the company."
            ),
        }), 400

    if not order.customer_email:
        return jsonify({
            "success": False,
            "message": "A customer email address is required.",
        }), 400

    payment_reference = None

    try:
        secret_key = get_company_paystack_secret(config)

        amount_in_kobo = int(amount * Decimal("100"))

        if amount_in_kobo <= 0:
            raise ValueError("Invalid payment amount.")

        payment_reference = (
            f"STF-{order.company_id}-{order.id}-"
            f"{secrets.token_hex(12).upper()}"
        )

        payment = StorefrontPayment(
            company_id=order.company_id,
            order_id=order.id,
            provider="Paystack",
            payment_method=None,
            payment_purpose=payment_purpose,
            reference=payment_reference,
            amount=amount,
            currency=order.currency,
            status="Pending",
            review_status="Not Required",
        )

        db.session.add(payment)
        db.session.commit()

        callback_url = url_for(
            "storefront_payment.callback",
            slug=slug,
            _external=True,
        )

        payload = {
            "email": order.customer_email,
            "amount": amount_in_kobo,
            "reference": payment_reference,
            "currency": order.currency.upper(),
            "callback_url": callback_url,
            "metadata": {
                "company_id": order.company_id,
                "order_id": order.id,
                "order_number": order.order_number,
                "payment_type": "storefront",
                "payment_purpose": payment_purpose,
                "payment_option": order.payment_option,
            },
        }

        result = paystack_request(
            "POST",
            "/transaction/initialize",
            secret_key,
            json=payload,
        )

        authorization_url = (
            result.get("data") or {}
        ).get("authorization_url")

        if not authorization_url:
            raise PaystackRequestUncertainError(
                "Paystack may have initialized the transaction, "
                "but no authorization URL was returned."
            )

        return redirect(authorization_url)

    except Exception as exc:
        db.session.rollback()

        current_app.logger.exception(
            "Storefront Paystack initialization failed for order %s",
            order.id,
        )

        if payment_reference:
            try:
                failed_payment = (
                    StorefrontPayment.query
                    .filter_by(
                        reference=payment_reference,
                        company_id=order.company_id,
                    )
                    .with_for_update()
                    .first()
                )

                if failed_payment and failed_payment.status == "Pending":
                    if isinstance(exc, PaystackRequestUncertainError):
                        failed_payment.gateway_response = json.dumps({
                            "initialization_status": "uncertain",
                            "message": str(exc),
                            "verification_required": True,
                        })
                    else:
                        failed_payment.status = "Failed"
                        failed_payment.gateway_response = json.dumps({
                            "initialization_error": str(exc),
                        })

                    db.session.commit()

            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    "Could not update failed Paystack initialization."
                )

        if isinstance(exc, PaystackRequestUncertainError):
            return jsonify({
                "success": False,
                "message": (
                    "Your payment request could not be confirmed. "
                    "Please do not make another payment yet."
                ),
                "reference": payment_reference,
                "verification_required": True,
            }), 202

        return jsonify({
            "success": False,
            "message": "Unable to initialize payment. Please try again.",
        }), 400


# ============================================================
# PAYPAL API INITIALIZATION
# ============================================================

@storefront_payment_bp.route(
    "/paypal/initialize/<slug>/<int:order_id>",
    methods=["POST"],
)
def paypal_initialize(slug, order_id):
    storefront, order = get_storefront_order(
        slug,
        order_id,
    )

    order = (
        OnlineOrder.query
        .filter_by(
            id=order.id,
            company_id=storefront.company_id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    valid_order, error = validate_payment_order(order)

    if not valid_order:
        return jsonify({
            "success": False,
            "message": error,
        }), 400

    if get_expected_order_payment_method(order) != "PayPal API":
        return jsonify({
            "success": False,
            "message": (
                "PayPal API was not selected as the payment method "
                "for this order."
            ),
        }), 400

    payment_purpose = get_order_payment_purpose(order)

    config = get_company_payment_config(
        storefront.company_id
    )

    if not config or not config.paypal_api_enabled:
        return jsonify({
            "success": False,
            "message": "PayPal API payment is currently unavailable.",
        }), 400

    try:
        currency = validate_paypal_currency(order.currency)

        amount = get_payment_amount_due(
            order,
            payment_purpose,
        )

        if amount <= Decimal("0.00"):
            raise ValueError("There is no outstanding payment amount.")

        pending_payment = has_pending_payment_for_purpose(
            order,
            payment_purpose,
        )

        if pending_payment:
            return jsonify({
                "success": False,
                "message": (
                    "A payment attempt is already pending. "
                    "Please wait for its status to be confirmed."
                ),
                "reference": pending_payment.reference,
            }), 409

        valid, reservation_error = (
            validate_reservations_if_not_dispatched(order)
        )

        if not valid:
            flag_order_for_payment_review(
                order,
                reservation_error,
            )

            return jsonify({
                "success": False,
                "message": (
                    "This order requires payment review. "
                    "Please contact the company."
                ),
            }), 400

        reference = (
            f"PP-{order.company_id}-{order.id}-"
            f"{secrets.token_hex(12).upper()}"
        )

        payment = StorefrontPayment(
            company_id=order.company_id,
            order_id=order.id,
            provider="PayPal API",
            payment_method="PayPal",
            payment_purpose=payment_purpose,
            reference=reference,
            amount=amount,
            currency=currency,
            status="Pending",
            review_status="Not Required",
            gateway_response=json.dumps({
                "provider": "PayPal API",
                "initialization_status": "started",
                "payment_purpose": payment_purpose,
                "payment_option": order.payment_option,
            }),
        )

        db.session.add(payment)
        db.session.commit()

        access_token = get_paypal_access_token(config)

        callback_url = url_for(
            "storefront_payment.paypal_callback",
            slug=slug,
            reference=reference,
            _external=True,
        )

        cancel_url = url_for(
            "storefront_payment.paypal_cancel",
            slug=slug,
            reference=reference,
            _external=True,
        )

        payload = {
            "intent": "CAPTURE",
            "purchase_units": [
                {
                    "reference_id": reference,
                    "custom_id": reference,
                    "invoice_id": reference,
                    "description": (
                        f"Storefront order {order.order_number}"
                    ),
                    "amount": {
                        "currency_code": currency,
                        "value": f"{amount:.2f}",
                    },
                }
            ],
            "application_context": {
                "brand_name": (
                    order.company.name
                    if order.company
                    else "Online Store"
                )[:127],
                "landing_page": "BILLING",
                "user_action": "PAY_NOW",
                "return_url": callback_url,
                "cancel_url": cancel_url,
            },
        }

        paypal_order = paypal_api_request_with_config(
            "POST",
            "/v2/checkout/orders",
            access_token,
            config,
            request_id=reference,
            json=payload,
        )

        paypal_order_id = paypal_order.get("id")

        if not paypal_order_id:
            raise PayPalRequestUncertainError(
                "PayPal did not return an order ID."
            )

        approval_url = get_paypal_approval_url(
            paypal_order
        )

        payment.gateway_response = json.dumps({
            "provider": "PayPal API",
            "paypal_order_id": paypal_order_id,
            "paypal_status": paypal_order.get("status"),
            "payment_purpose": payment_purpose,
            "payment_option": order.payment_option,
            "approval_url": approval_url,
        })

        db.session.commit()

        if not approval_url:
            raise PayPalRequestUncertainError(
                "PayPal created an order but did not return "
                "an approval URL."
            )

        return redirect(approval_url)

    except PayPalRequestUncertainError as exc:
        db.session.rollback()

        current_app.logger.warning(
            "PayPal initialization outcome is uncertain for order %s: %s",
            order.id,
            exc,
        )

        return jsonify({
            "success": False,
            "message": (
                "PayPal could not confirm the payment request. "
                "Please do not start another payment yet. "
                "Contact the store if the problem continues."
            ),
            "reference": locals().get("reference"),
            "verification_required": True,
        }), 202

    except Exception as exc:
        db.session.rollback()

        current_app.logger.exception(
            "PayPal API initialization failed for order %s",
            order.id,
        )

        reference_value = locals().get("reference")

        if reference_value:
            try:
                payment = StorefrontPayment.query.filter_by(
                    company_id=order.company_id,
                    reference=reference_value,
                    provider="PayPal API",
                ).with_for_update().first()

                if payment and payment.status == "Pending":
                    payment.status = "Failed"
                    payment.gateway_response = json.dumps({
                        "initialization_error": str(exc),
                        "provider": "PayPal API",
                    })

                    db.session.commit()

            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    "Could not update failed PayPal initialization."
                )

        return jsonify({
            "success": False,
            "message": (
                str(exc)
                if isinstance(exc, ValueError)
                else "Unable to initialize PayPal payment."
            ),
        }), 400


# ============================================================
# PAYPAL API CALLBACK AND CAPTURE
# ============================================================

@storefront_payment_bp.route(
    "/paypal/callback/<slug>",
    methods=["GET"],
)
def paypal_callback(slug):
    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    reference = (
        request.args.get("reference") or ""
    ).strip()

    paypal_order_id = (
        request.args.get("token") or ""
    ).strip()

    if not reference or not paypal_order_id:
        return jsonify({
            "success": False,
            "message": "The PayPal payment reference is incomplete.",
        }), 400

    payment = StorefrontPayment.query.filter_by(
        company_id=storefront.company_id,
        reference=reference,
        provider="PayPal API",
    ).first()

    if not payment:
        abort(404)

    order = OnlineOrder.query.filter_by(
        id=payment.order_id,
        company_id=storefront.company_id,
    ).first()

    if not order:
        abort(404)

    if payment.status == "Success":
        return redirect(
            url_for(
                "storefront.customer_order",
                token=order.customer_access_token,
            )
        )

    config = get_company_payment_config(
        storefront.company_id
    )

    if not config or not config.paypal_api_enabled:
        return jsonify({
            "success": False,
            "message": "PayPal configuration is unavailable.",
        }), 400

    try:
        response_data = parse_gateway_response(
            payment.gateway_response
        )

        stored_paypal_order_id = str(
            response_data.get("paypal_order_id") or ""
        )

        if (
            not stored_paypal_order_id
            or stored_paypal_order_id != paypal_order_id
        ):
            raise ValueError(
                "The PayPal order ID does not match this payment."
            )

        access_token = get_paypal_access_token(config)

        capture_result = paypal_api_request_with_config(
            "POST",
            f"/v2/checkout/orders/{paypal_order_id}/capture",
            access_token,
            config,
            request_id=f"{reference}-CAPTURE",
            json={},
        )

        if capture_result.get("status") != "COMPLETED":
            return jsonify({
                "success": False,
                "message": (
                    "PayPal has not confirmed the payment as completed."
                ),
                "paypal_status": capture_result.get("status"),
            }), 202

        purchase_unit, capture = get_paypal_capture_data(
            capture_result
        )

        capture_status = str(
            capture.get("status") or ""
        ).upper()

        if capture_status != "COMPLETED":
            return jsonify({
                "success": False,
                "message": (
                    "PayPal has not completed the payment capture."
                ),
                "paypal_status": capture_status,
            }), 202

        custom_id = str(
            purchase_unit.get("custom_id") or ""
        )

        if custom_id != payment.reference:
            raise ValueError(
                "The PayPal payment reference does not match."
            )

        captured_amount = (
            capture.get("amount") or {}
        )

        received_currency = str(
            captured_amount.get("currency_code") or ""
        ).upper()

        received_value = money_value(
            captured_amount.get("value")
        )

        expected_amount = money_value(payment.amount)
        expected_currency = str(
            payment.currency or ""
        ).upper()

        if (
            received_currency != expected_currency
            or received_value != expected_amount
        ):
            raise ValueError(
                "The captured PayPal amount or currency does not "
                "match the expected payment."
            )

        capture_id = str(
            capture.get("id") or ""
        ).strip()

        if not capture_id:
            raise ValueError(
                "PayPal did not return a capture transaction ID."
            )

        process_verified_paypal_payment(
            payment,
            capture_id,
            capture_result,
        )

        updated_order = db.session.get(
            OnlineOrder,
            order.id,
        )

        if not updated_order:
            raise ValueError(
                "The storefront order could not be retrieved."
            )

        if updated_order.order_status == "Payment Review":
            flash(
                "Your PayPal payment was received, but the order "
                "requires manual review.",
                "warning",
            )
        else:
            flash(
                "Your PayPal payment was completed successfully.",
                "success",
            )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=updated_order.customer_access_token,
            )
        )

    except PayPalRequestUncertainError as exc:
        db.session.rollback()

        current_app.logger.warning(
            "PayPal capture verification is uncertain. "
            "Reference: %s. Reason: %s",
            reference,
            exc,
        )

        return jsonify({
            "success": False,
            "message": (
                "PayPal could not confirm the payment yet. "
                "Please do not pay again. Your transaction may "
                "still be processing."
            ),
            "reference": reference,
            "verification_required": True,
        }), 202

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "PayPal callback/capture failed for reference %s",
            reference,
        )

        return jsonify({
            "success": False,
            "message": (
                "We could not confirm your PayPal payment. "
                "Please contact the store before attempting another payment."
            ),
            "reference": reference,
        }), 400


def process_verified_paypal_payment(
    payment,
    capture_id,
    capture_result,
):
    payment = (
        StorefrontPayment.query
        .filter_by(id=payment.id)
        .with_for_update()
        .first()
    )

    if not payment:
        raise ValueError("PayPal payment record was not found.")

    if payment.status == "Success":
        return db.session.get(
            OnlineOrder,
            payment.order_id,
        )

    if payment.provider != "PayPal API":
        raise ValueError(
            "This payment is not a PayPal API transaction."
        )

    return process_external_paypal_capture(
        payment,
        capture_id,
        capture_result,
    )


def process_external_paypal_capture(
    payment,
    capture_id,
    capture_result,
):
    return record_external_payment_success(
        payment,
        capture_id,
        capture_result,
        "PayPal",
    )


# ============================================================
# PAYPAL API CANCELLATION
# ============================================================

@storefront_payment_bp.route(
    "/paypal/cancel/<slug>",
    methods=["GET"],
)
def paypal_cancel(slug):
    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    reference = (
        request.args.get("reference") or ""
    ).strip()

    if reference:
        payment = StorefrontPayment.query.filter_by(
            company_id=storefront.company_id,
            reference=reference,
            provider="PayPal API",
        ).first()

        if payment and payment.status == "Pending":
            response_data = parse_gateway_response(
                payment.gateway_response
            )

            response_data["customer_cancelled"] = True
            response_data["cancelled_at"] = utc_now().isoformat()

            payment.gateway_response = json.dumps(
                response_data,
                default=str,
            )

            db.session.commit()

            order = db.session.get(
                OnlineOrder,
                payment.order_id,
            )

            if order:
                flash(
                    "You cancelled the PayPal payment. "
                    "Your order has not been marked as paid.",
                    "warning",
                )

                return redirect(
                    url_for(
                        "storefront.customer_order",
                        token=order.customer_access_token,
                    )
                )

    flash(
        "PayPal checkout was cancelled.",
        "warning",
    )

    return redirect(
        url_for(
            "storefront.index",
            slug=slug,
        )
    )


# ============================================================
# CUSTOMER BANK TRANSFER AND MANUAL PAYPAL SUBMISSION
# ============================================================

@storefront_payment_bp.route(
    "/submit-manual/<token>",
    methods=["POST"],
)
def submit_manual_payment(token):
    order = get_customer_order_by_token(token)

    order = (
        OnlineOrder.query
        .filter_by(id=order.id)
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    valid_order, error = validate_payment_order(order)

    if not valid_order:
        flash(error, "warning")
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    # ========================================================
    # PAY NOW - REQUIRE DELIVERY QUOTE ACCEPTANCE
    # ========================================================

    payment_option = (
            getattr(order, "payment_option", None) or ""
    ).strip().lower()

    delivery_fee = money_value(
        getattr(order, "delivery_fee", 0)
    )

    delivery_fee_status = (
            getattr(order, "delivery_fee_status", None) or ""
    ).strip()

    if (
            payment_option == "pay_now"
            and delivery_fee > Decimal("0.00")
            and delivery_fee_status != "Accepted"
    ):
        if delivery_fee_status == "Quoted":
            message = (
                "Please accept the delivery fee quotation before "
                "submitting your Pay Now payment."
            )
        else:
            message = (
                "The store must provide a delivery fee quotation "
                "and you must accept it before making payment."
            )

        flash(message, "warning")

        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    payment_purpose = get_order_payment_purpose(order)

    if payment_purpose is None:
        flash(
            "This order was not configured for manual online payment.",
            "warning",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    expected_order_method = get_expected_order_payment_method(order)

    method = (
        request.form.get("payment_method") or ""
    ).strip()

    if method == "Bank Transfer":
        if expected_order_method != "Bank Transfer":
            flash(
                "Bank Transfer was not selected for this order.",
                "warning",
            )
            return redirect(
                url_for(
                    "storefront.customer_order",
                    token=token,
                )
            )

        config = get_company_payment_config(order.company_id)

        if not config or not config.bank_transfer_enabled:
            flash(
                "Bank transfer is not currently available.",
                "warning",
            )
            return redirect(
                url_for(
                    "storefront.customer_order",
                    token=token,
                )
            )

        provider = "Bank Transfer"
        payment_method = "Bank Transfer"

    elif method == "PayPal Manual":
        if expected_order_method != "PayPal Manual":
            flash(
                "Manual PayPal was not selected for this order.",
                "warning",
            )
            return redirect(
                url_for(
                    "storefront.customer_order",
                    token=token,
                )
            )

        config = get_company_payment_config(order.company_id)

        if not config or not config.paypal_manual_enabled:
            flash(
                "Manual PayPal payment is not available.",
                "warning",
            )
            return redirect(
                url_for(
                    "storefront.customer_order",
                    token=token,
                )
            )

        provider = "PayPal Manual"
        payment_method = "PayPal"

    else:
        flash("Select a valid manual payment method.", "danger")
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    pending_payment = has_pending_payment_for_purpose(
        order,
        payment_purpose,
    )

    if (
            (getattr(order, "payment_option", None) or "").strip().lower()
            == "pay_now"
    ):
        pending_payment = (
                pending_payment
                or has_pending_payment_for_purpose(
            order,
            PAYMENT_PURPOSE_DELIVERY_FEE,
        )
        )
    if pending_payment:
        flash(
            "A payment submission is already awaiting verification. "
            "Please wait for the store to review it.",
            "warning",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    try:
        submitted_amount = money_value(
            request.form.get("amount")
        )
    except Exception:
        submitted_amount = Decimal("0.00")

    amount_due = get_payment_amount_due(
        order,
        payment_purpose,
    )

    if amount_due <= Decimal("0.00"):
        flash(
            "There is no outstanding amount for this payment.",
            "warning",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    if submitted_amount <= Decimal("0.00"):
        flash("Enter a valid payment amount.", "danger")
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    if submitted_amount > amount_due:
        flash(
            (
                "The submitted amount cannot exceed the amount due "
                f"({amount_due} {order.currency})."
            ),
            "danger",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    option = (
        getattr(order, "payment_option", None) or ""
    ).strip().lower()

    if option == "pay_now" and submitted_amount != amount_due:
        flash(
            (
                "Pay Now requires the full outstanding goods balance "
                "and delivery fee in one payment. "
                f"Amount required: {amount_due} {order.currency}."
            ),
            "warning",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    customer_reference = (
        request.form.get("customer_reference") or ""
    ).strip()

    if not customer_reference:
        flash(
            "Enter your payment transaction reference.",
            "danger",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    if len(customer_reference) > 150:
        flash(
            "The transaction reference is too long.",
            "danger",
        )
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    evidence = request.files.get("evidence")

    if not evidence or not evidence.filename:
        flash("Upload your payment evidence.", "danger")
        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    evidence_path = None

    try:
        evidence_path = upload_payment_evidence(
            evidence,
            order.company_id,
            order.id,
        )

        old_payment_status = order.payment_status

        if option == "pay_now":
            goods_amount = get_outstanding_balance(order)
            delivery_amount = get_outstanding_delivery_fee(order)

            if (
                    goods_amount <= Decimal("0.00")
                    and delivery_amount <= Decimal("0.00")
            ):
                raise ValueError(
                    "There is no outstanding amount for this payment."
                )

            if money_value(goods_amount + delivery_amount) != submitted_amount:
                raise ValueError(
                    "The payment allocations do not match the submitted amount."
                )

            goods_reference = None

            if goods_amount > Decimal("0.00"):
                goods_reference = (
                    f"MAN-{order.company_id}-{order.id}-"
                    f"{secrets.token_hex(10).upper()}"
                )

                goods_payment = StorefrontPayment(
                    company_id=order.company_id,
                    order_id=order.id,
                    provider=provider,
                    payment_method=payment_method,
                    payment_purpose=PAYMENT_PURPOSE_ORDER_BALANCE,
                    reference=goods_reference,
                    amount=goods_amount,
                    currency=order.currency,
                    status="Pending",
                    customer_reference=customer_reference,
                    evidence_storage_path=evidence_path,
                    evidence_submitted_at=utc_now(),
                    review_status="Pending",
                    gateway_response=json.dumps({
                        "submission_type": "customer_manual_payment",
                        "provider": provider,
                        "payment_option": "pay_now",
                        "combined_payment": True,
                        "combined_amount": str(submitted_amount),
                        "goods_amount": str(goods_amount),
                        "delivery_fee_amount": str(delivery_amount),
                        "allocation_part": "order_balance",
                    }),
                )

                db.session.add(goods_payment)

            if delivery_amount > Decimal("0.00"):
                delivery_reference = (
                    f"MAN-DEL-{order.company_id}-{order.id}-"
                    f"{secrets.token_hex(10).upper()}"
                )

                delivery_metadata = {
                    "submission_type": "customer_manual_payment",
                    "provider": provider,
                    "payment_option": "pay_now",
                    "combined_payment": True,
                    "combined_amount": str(submitted_amount),
                    "goods_amount": str(goods_amount),
                    "delivery_fee_amount": str(delivery_amount),
                    "allocation_part": "delivery_fee",
                }

                if goods_reference:
                    delivery_metadata[
                        "related_goods_payment_reference"
                    ] = goods_reference

                delivery_payment = StorefrontPayment(
                    company_id=order.company_id,
                    order_id=order.id,
                    provider=provider,
                    payment_method=payment_method,
                    payment_purpose=PAYMENT_PURPOSE_DELIVERY_FEE,
                    reference=delivery_reference,
                    amount=delivery_amount,
                    currency=order.currency,
                    status="Pending",
                    customer_reference=customer_reference,
                    evidence_storage_path=evidence_path,
                    evidence_submitted_at=utc_now(),
                    review_status="Pending",
                    gateway_response=json.dumps(delivery_metadata),
                )

                db.session.add(delivery_payment)

        else:
            payment_reference = (
                f"MAN-{order.company_id}-{order.id}-"
                f"{secrets.token_hex(10).upper()}"
            )

            payment = StorefrontPayment(
                company_id=order.company_id,
                order_id=order.id,
                provider=provider,
                payment_method=payment_method,
                payment_purpose=payment_purpose,
                reference=payment_reference,
                amount=submitted_amount,
                currency=order.currency,
                status="Pending",
                customer_reference=customer_reference,
                evidence_storage_path=evidence_path,
                evidence_submitted_at=utc_now(),
                review_status="Pending",
                gateway_response=json.dumps({
                    "submission_type": "customer_manual_payment",
                    "provider": provider,
                    "payment_purpose": payment_purpose,
                }),
            )

            db.session.add(payment)

        add_order_history(
            order,
            "payment",
            old_payment_status,
            "Pending Verification",
            (
                f"Customer submitted {provider} payment evidence. "
                f"Payment option: {option}. "
                f"Customer reference: {customer_reference}. "
                f"Amount submitted: {submitted_amount} {order.currency}. "
                "Payment is awaiting staff verification."
            ),
        )

        db.session.commit()

        # ========================================================
        # STOREFRONT PAYMENT EVIDENCE NOTIFICATIONS
        # ========================================================

        notification_events = []

        if option == "pay_now":

            # Combined Pay Now submission can contain both payments.

            if goods_amount > Decimal("0.00"):
                notification_events.append({
                    "category": "storefront_payment",
                    "title": "Goods Payment Evidence Submitted",
                    "message": (
                        f"Customer {order.customer_name} submitted "
                        f"{submitted_amount if delivery_amount <= Decimal('0.00') else goods_amount} "
                        f"{order.currency} for the goods balance on order "
                        f"{order.order_number}. Awaiting verification."
                    ),
                })

            if delivery_amount > Decimal("0.00"):
                notification_events.append({
                    "category": "storefront_payment",
                    "title": "Delivery Fee Payment Evidence Submitted",
                    "message": (
                        f"Customer {order.customer_name} submitted "
                        f"{delivery_amount} {order.currency} "
                        f"towards the delivery fee for order "
                        f"{order.order_number}. Awaiting verification."
                    ),
                })

        else:

            if payment_purpose == PAYMENT_PURPOSE_ORDER_BALANCE:
                notification_events.append({
                    "category": "storefront_payment",
                    "title": "Goods Payment Evidence Submitted",
                    "message": (
                        f"Customer {order.customer_name} submitted "
                        f"{submitted_amount} {order.currency} "
                        f"for the goods balance on order "
                        f"{order.order_number}. Awaiting verification."
                    ),
                })

            elif payment_purpose == PAYMENT_PURPOSE_DELIVERY_FEE:
                notification_events.append({
                    "category": "storefront_payment",
                    "title": "Delivery Fee Payment Evidence Submitted",
                    "message": (
                        f"Customer {order.customer_name} submitted "
                        f"{submitted_amount} {order.currency} "
                        f"for the delivery fee on order "
                        f"{order.order_number}. Awaiting verification."
                    ),
                })

        # Send each notification independently.
        for event in notification_events:

            try:
                notify_success(
                    company_id=order.company_id,
                    branch_id=order.branch_id,
                    title=event["title"],
                    message=event["message"],
                    notification_category=event["category"],
                    reference_type="online_order",
                    reference_id=order.id,
                    link=url_for(
                        "storefront_admin.order_detail",
                        order_id=order.id,
                    ),
                )

            except Exception:
                current_app.logger.exception(
                    "Failed to send storefront payment notification "
                    "for order %s, category %s.",
                    order.id,
                    event["category"],
                )

        # ========================================================
        # CUSTOMER BROWSER PUSH NOTIFICATIONS
        # ========================================================

        if option == "pay_now":

            # Combined goods and delivery payment submission.

            send_customer_order_push(
                order=order,
                title="Payment Evidence Submitted",
                message=(
                    f"Your combined payment submission of "
                    f"{format_currency(submitted_amount, company=order.company_id)} "
                    f"for order {order.order_number} has been received. "
                    "The goods and delivery fee payment evidence "
                    "is awaiting verification by the store."
                ),
                category="storefront_payment",
            )

        elif payment_purpose == PAYMENT_PURPOSE_ORDER_BALANCE:

            send_customer_order_push(
                order=order,
                title="Goods Payment Evidence Submitted",
                message=(
                    f"Your payment evidence of "
                    f"{format_currency(submitted_amount, company=order.company_id)} "
                    f"for the goods balance on order "
                    f"{order.order_number} has been submitted successfully. "
                    "The store will verify your payment shortly."
                ),
                category="storefront_payment",
            )

        elif payment_purpose == PAYMENT_PURPOSE_DELIVERY_FEE:

            send_customer_order_push(
                order=order,
                title="Delivery Payment Evidence Submitted",
                message=(
                    f"Your delivery fee payment evidence of "
                    f"{format_currency(submitted_amount, company=order.company_id)} "
                    f"for order {order.order_number} has been submitted successfully. "
                    "The store will verify your payment shortly."
                ),
                category="storefront_payment",
            )

        flash(
            "Your payment evidence has been submitted. "
            "The store will verify it before updating your payment balance.",
            "success",
        )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )

    except Exception:
        db.session.rollback()

        if evidence_path:
            try:
                delete_payment_evidence(evidence_path)
            except Exception:
                current_app.logger.exception(
                    "Could not remove unlinked payment evidence."
                )

        current_app.logger.exception(
            "Could not save manual payment submission for order %s",
            order.id,
        )

        flash(
            "Your payment evidence could not be submitted. "
            "Please try again.",
            "danger",
        )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=token,
            )
        )


# ============================================================
# VERIFY PAYSTACK TRANSACTIONS
# ============================================================

def verify_paystack_transaction(reference, secret_key):
    result = paystack_request(
        "GET",
        f"/transaction/verify/{reference}",
        secret_key,
    )

    data = result.get("data") or {}

    if data.get("reference") != reference:
        raise ValueError(
            "Paystack returned a different transaction reference."
        )

    return data



def validate_verified_transaction(payment, data):
    """
    Validate a successful Paystack transaction against the
    original StorefrontPayment record.
    """

    if not payment or not isinstance(data, dict):
        return False

    if payment.provider != "Paystack":
        return False

    if data.get("status") != "success":
        return False

    # --------------------------------------------------------
    # REFERENCE
    # --------------------------------------------------------

    received_reference = str(
        data.get("reference") or ""
    ).strip()

    expected_reference = str(
        payment.reference or ""
    ).strip()

    if not expected_reference:
        return False

    if received_reference != expected_reference:
        return False

    # --------------------------------------------------------
    # TRANSACTION ID
    # --------------------------------------------------------

    transaction_id = data.get("id")

    if transaction_id is None:
        return False

    try:
        transaction_id = int(transaction_id)
    except (TypeError, ValueError):
        return False

    if transaction_id <= 0:
        return False

    # --------------------------------------------------------
    # AMOUNT
    # Paystack returns the amount in kobo.
    # --------------------------------------------------------

    try:
        expected_amount = int(
            money_value(payment.amount) * Decimal("100")
        )

        received_amount = int(data.get("amount"))

    except (TypeError, ValueError, InvalidOperation):
        return False

    if expected_amount <= 0:
        return False

    if received_amount != expected_amount:
        return False

    # --------------------------------------------------------
    # CURRENCY
    # --------------------------------------------------------

    received_currency = str(
        data.get("currency") or ""
    ).strip().upper()

    expected_currency = str(
        payment.currency or ""
    ).strip().upper()

    if not expected_currency:
        return False

    if received_currency != expected_currency:
        return False

    return True


def record_verified_payment_success(payment, data):
    """
    Verify and record a successful Paystack transaction.

    The function is idempotent: a repeated verification of
    the same successful transaction does not allocate it again.
    """

    if not payment:
        raise ValueError(
            "Payment record was not provided."
        )

    # --------------------------------------------------------
    # LOCK PAYMENT
    # --------------------------------------------------------

    payment = (
        StorefrontPayment.query
        .filter_by(
            id=payment.id,
            company_id=payment.company_id,
        )
        .with_for_update()
        .first()
    )

    if not payment:
        raise ValueError(
            "Payment record was not found."
        )

    # --------------------------------------------------------
    # LOCK ORDER
    # --------------------------------------------------------

    order = (
        OnlineOrder.query
        .filter_by(
            id=payment.order_id,
            company_id=payment.company_id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        raise ValueError(
            "Storefront order was not found."
        )

    # --------------------------------------------------------
    # VERIFY GATEWAY RESPONSE
    # --------------------------------------------------------

    if not validate_verified_transaction(payment, data):
        raise ValueError(
            "Paystack transaction validation failed."
        )

    transaction_id = str(
        int(data.get("id"))
    )

    # --------------------------------------------------------
    # CHECK DUPLICATE GATEWAY TRANSACTION
    # --------------------------------------------------------

    duplicate_transaction = (
        StorefrontPayment.query
        .filter(
            StorefrontPayment.company_id == payment.company_id,
            StorefrontPayment.gateway_transaction_id
            == transaction_id,
            StorefrontPayment.id != payment.id,
        )
        .first()
    )

    if duplicate_transaction:
        raise ValueError(
            "This Paystack transaction has already been recorded."
        )

    # --------------------------------------------------------
    # IDEMPOTENCY
    # --------------------------------------------------------

    if payment.status == "Success":

        if (
            payment.gateway_transaction_id
            and payment.gateway_transaction_id != transaction_id
        ):
            raise ValueError(
                "This payment is already linked to another "
                "gateway transaction."
            )

        return order

    if payment.status != "Pending":
        raise ValueError(
            "Only pending payments can be verified."
        )

    # --------------------------------------------------------
    # ORDER ELIGIBILITY
    # --------------------------------------------------------

    if order.order_status in (
        "Cancelled",
        "Payment Review",
        "Returned",
    ):
        raise ValueError(
            "This order is not eligible for payment."
        )

    if (
        money_value(order.delivery_fee or 0) > 0
        and order.delivery_fee_status != "Accepted"
    ):
        raise ValueError(
            "The delivery fee must be accepted before payment."
        )

    payment_option = (
        getattr(order, "payment_option", None) or ""
    ).strip().lower()

    payment_purpose = (
        getattr(payment, "payment_purpose", None) or ""
    ).strip().lower()

    # --------------------------------------------------------
    # VALIDATE PAYMENT OPTION AND PURPOSE
    # --------------------------------------------------------

    if payment_purpose == PAYMENT_PURPOSE_DELIVERY_FEE:

        if payment_option != "delivery_fee_now":
            raise ValueError(
                "This order does not support a separate "
                "delivery-fee payment."
            )

    elif payment_purpose == PAYMENT_PURPOSE_ORDER_BALANCE:

        if payment_option not in (
            "pay_now",
            "pay_on_delivery",
            "delivery_fee_now",
        ):
            raise ValueError(
                "Invalid payment option for this order."
            )

        # Pay on delivery and delivery-fee-now allow the
        # goods balance to be paid after dispatch.
        if payment_option in (
            "pay_on_delivery",
            "delivery_fee_now",
        ) and not order.dispatched_at:

            raise ValueError(
                "The goods balance can only be paid after dispatch."
            )

    else:
        raise ValueError(
            "Invalid payment purpose."
        )

    # --------------------------------------------------------
    # MAP PAYSTACK PAYMENT CHANNEL
    # --------------------------------------------------------

    paystack_channel = (
        data.get("channel") or ""
    ).strip().lower()

    channel_mapping = {
        "card": "Card",
        "bank_transfer": "Bank Transfer",
        "bank": "Bank Transfer",
        "pos": "POS",
    }

    payment_method = channel_mapping.get(
        paystack_channel,
        "Other",
    )

    # --------------------------------------------------------
    # RECORD VERIFIED PAYMENT
    # --------------------------------------------------------

    return record_external_payment_success(
        payment,
        transaction_id,
        data,
        payment_method,
    )


# ============================================================
# CREATE OR UPDATE SALE AND NORMAL PAYMENT RECORDS
# ============================================================


def create_sale_for_paid_order(order_id):
    """
    Create or update a Sale for a storefront order.

    Delivery-fee payments are excluded from:
    - Sale total
    - Sale paid_amount
    - Sale balance
    - Normal Payment records

    Inventory deduction remains the responsibility of dispatch.
    """

    try:
        order = (
            OnlineOrder.query
            .filter_by(id=order_id)
            .with_for_update()
            .first()
        )

        if not order:
            raise ValueError(
                "Storefront order was not found."
            )

        if order.order_status == "Payment Review":
            return None

        if money_value(order.amount_paid) <= Decimal("0.00"):
            return None

        # ----------------------------------------------------
        # CALCULATE GOODS-ONLY SALE TOTAL
        # ----------------------------------------------------

        order_total = money_value(order.total or 0)
        delivery_fee = money_value(order.delivery_fee or 0)

        goods_total = max(
            order_total - delivery_fee,
            Decimal("0.00"),
        )

        if goods_total <= Decimal("0.00"):
            raise ValueError(
                "The storefront order has no valid goods total."
            )

        # ----------------------------------------------------
        # GET OR CREATE SALE
        # ----------------------------------------------------

        if order.sale_id:

            sale = (
                Sale.query
                .filter_by(
                    id=order.sale_id,
                    company_id=order.company_id,
                )
                .with_for_update()
                .first()
            )

            if not sale:
                raise ValueError(
                    "The linked Sale record could not be found."
                )

        else:

            old_order_status = order.order_status

            sale = Sale(
                company_id=order.company_id,
                branch_id=order.branch_id,
                customer_id=order.customer_id,

                invoice_number=generate_company_invoice_number(
                    order.company_id
                ),

                sale_date=utc_now(),

                subtotal=order.subtotal,
                discount=order.discount,
                tax=order.tax,

                # Delivery fee is not part of the Sale.
                total=goods_total,

                paid_amount=Decimal("0.00"),
                balance=goods_total,

                status="Completed",
                payment_status="Unpaid",

                notes=(
                    f"Online storefront order {order.order_number}. "
                    f"Delivery fee: {delivery_fee}."
                ),

                created_by=None,
            )

            db.session.add(sale)
            db.session.flush()

            # ------------------------------------------------
            # COPY ORDER ITEMS INTO SALE ITEMS
            # INCLUDING BRANCH-SPECIFIC UNIT COST
            # ------------------------------------------------

            for item in order.items:

                unit_cost = None

                # Physical inventory products contribute to COGS.
                if (
                        item.item_type == "product"
                        and item.product_id
                ):

                    branch_stock = (
                        BranchStock.query
                        .filter_by(
                            branch_id=order.branch_id,
                            product_id=item.product_id,
                        )
                        .first()
                    )

                    if not branch_stock:
                        raise ValueError(
                            f"Branch stock was not found for "
                            f"product {item.item_name} "
                            f"in branch {order.branch_id}."
                        )

                    if branch_stock.branch_purchase_price is None:
                        raise ValueError(
                            f"Purchase cost is missing for "
                            f"product {item.item_name} "
                            f"in branch {order.branch_id}."
                        )

                    unit_cost = Decimal(
                        str(branch_stock.branch_purchase_price)
                    )

                db.session.add(
                    SaleItem(
                        sale_id=sale.id,

                        item_type=item.item_type,

                        product_id=item.product_id,
                        service_id=item.service_id,

                        item_name=item.item_name,
                        item_code=item.item_code,

                        quantity=item.quantity,
                        unit_price=item.unit_price,

                        # Historical purchase-cost snapshot.
                        unit_cost=unit_cost,

                        discount=Decimal("0.00"),
                        tax=Decimal("0.00"),

                        total=item.total,
                    )
                )

            order.sale_id = sale.id

            if order.order_status not in (
                "Dispatched",
                "Delivered",
                "Completed",
            ):
                order.order_status = "Confirmed"

            add_order_history(
                order,
                "order",
                old_order_status,
                order.order_status,
                (
                    "A verified goods payment was received "
                    "and the sales record was created."
                ),
            )

        # ----------------------------------------------------
        # GET SUCCESSFUL GOODS PAYMENTS ONLY
        # ----------------------------------------------------

        successful_payments = (
            StorefrontPayment.query
            .filter_by(
                company_id=order.company_id,
                order_id=order.id,
                payment_purpose=PAYMENT_PURPOSE_ORDER_BALANCE,
                status="Success",
            )
            .with_for_update()
            .all()
        )

        # ----------------------------------------------------
        # CREATE NORMAL BIZTRACE PAYMENT RECORDS
        # ----------------------------------------------------

        for storefront_payment in successful_payments:

            if not storefront_payment.reference:
                raise ValueError(
                    "A successful storefront payment has no reference."
                )

            existing_payment = (
                Payment.query
                .filter_by(
                    company_id=order.company_id,
                    reference=storefront_payment.reference,
                )
                .with_for_update()
                .first()
            )

            if existing_payment:

                if existing_payment.sale_id not in (
                    None,
                    sale.id,
                ):
                    raise ValueError(
                        "This payment reference is linked "
                        "to another Sale."
                    )

                if (
                    money_value(existing_payment.amount)
                    != money_value(storefront_payment.amount)
                ):
                    raise ValueError(
                        "The existing payment amount does not match."
                    )

                if existing_payment.sale_id is None:
                    existing_payment.sale_id = sale.id

                continue

            method = (
                storefront_payment.payment_method or "Other"
            )

            allowed_methods = {
                "Cash",
                "Bank Transfer",
                "Card",
                "POS",
                "Other",
                "PayPal",
            }

            if method not in allowed_methods:
                method = "Other"

            db.session.add(
                Payment(
                    company_id=order.company_id,
                    branch_id=order.branch_id,
                    sale_id=sale.id,
                    purchase_id=None,
                    amount=storefront_payment.amount,
                    method=method,
                    reference=storefront_payment.reference,
                    payment_date=(
                        storefront_payment.paid_at or utc_now()
                    ),
                    notes=(
                        f"Storefront payment via "
                        f"{storefront_payment.provider}. "
                        f"Purpose: "
                        f"{storefront_payment.payment_purpose}."
                    ),
                    created_by=storefront_payment.recorded_by,
                )
            )

        # ----------------------------------------------------
        # UPDATE SALE FINANCIAL TOTALS
        # ----------------------------------------------------

        total_paid = money_value(order.amount_paid)

        sale.total = goods_total
        sale.paid_amount = total_paid

        sale.balance = max(
            Decimal("0.00"),
            goods_total - total_paid,
        )

        sale.payment_status = (
            "Paid"
            if total_paid >= goods_total
            else "Partially Paid"
            if total_paid > Decimal("0.00")
            else "Unpaid"
        )

        db.session.commit()

        return sale

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Failed to create or update Sale for storefront order %s",
            order_id,
        )

        try:

            failed_order = db.session.get(
                OnlineOrder,
                order_id,
            )

            if failed_order:
                flag_order_for_payment_review(
                    failed_order,
                    (
                        "Payment was received but the sales record "
                        "could not be completed. Manual investigation "
                        "is required."
                    ),
                )

        except Exception:

            db.session.rollback()

            current_app.logger.exception(
                "Could not flag storefront order %s for review.",
                order_id,
            )

        return None


# ============================================================
# COMPLETE VERIFIED PAYMENT
# ============================================================

def process_verified_payment(payment, data):
    order = record_verified_payment_success(
        payment,
        data,
    )

    if not order:
        raise ValueError(
            "Unable to retrieve the storefront order."
        )

    if money_value(order.amount_paid) > Decimal("0.00"):
        create_sale_for_paid_order(order.id)

    return db.session.get(
        OnlineOrder,
        order.id,
    )


# ============================================================
# RECORD VERIFIED PAYMENT FAILURE
# ============================================================

def record_verified_payment_failure(payment, data):
    payment = (
        StorefrontPayment.query
        .filter_by(id=payment.id)
        .with_for_update()
        .first()
    )

    if not payment:
        raise ValueError("Payment record was not found.")

    order = (
        OnlineOrder.query
        .filter_by(id=payment.order_id)
        .with_for_update()
        .first()
    )

    if not order:
        raise ValueError("Storefront order was not found.")

    if payment.status == "Success":
        return order

    old_status = payment.status

    payment.status = "Failed"
    payment.gateway_response = json.dumps(
        data,
        default=str,
    )

    update_order_payment_totals(
        order,
        (
            "Storefront payment attempt failed. "
            f"Reference: {payment.reference}."
        ),
        old_status,
    )

    db.session.commit()

    return order


# ============================================================
# CUSTOMER PAYMENT CALLBACK - PAYSTACK
# ============================================================

@storefront_payment_bp.route(
    "/callback/<slug>",
    methods=["GET"],
)
def callback(slug):
    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    reference = (
        request.args.get("reference")
        or request.args.get("trxref")
    )

    if not reference:
        return jsonify({
            "success": False,
            "message": "Payment reference is missing.",
        }), 400

    payment = StorefrontPayment.query.filter_by(
        company_id=storefront.company_id,
        reference=reference,
        provider="Paystack",
    ).first()

    if not payment:
        abort(404)

    config = get_company_payment_config(
        storefront.company_id
    )

    if not config or not config.is_enabled:
        return jsonify({
            "success": False,
            "message": "Paystack configuration is unavailable.",
        }), 400

    try:
        secret_key = get_company_paystack_secret(config)

        data = verify_paystack_transaction(
            reference,
            secret_key,
        )

        if data.get("status") == "success":
            if not validate_verified_transaction(payment, data):
                return jsonify({
                    "success": False,
                    "message": (
                        "The transaction could not be validated. "
                        "Please contact the company."
                    ),
                }), 400

            order = process_verified_payment(
                payment,
                data,
            )

            if order.payment_status == "Partially Paid":
                message = (
                    "Your payment was received successfully. "
                    "The remaining goods balance is still outstanding."
                )

            elif order.payment_status == "Paid" and order.sale_id:
                message = (
                    "Payment received successfully. "
                    "Your order has been updated."
                )

            elif order.payment_status == "Paid":
                message = (
                    "Payment received, but the order requires "
                    "manual review. Please contact the company."
                )

            else:
                message = "Payment received and is being processed."

            return jsonify({
                "success": True,
                "payment_status": order.payment_status,
                "order_status": order.order_status,
                "order_number": order.order_number,
                "sale_created": bool(order.sale_id),
                "payment_purpose": payment.payment_purpose,
                "message": message,
            })

        if data.get("status") == "failed":
            record_verified_payment_failure(
                payment,
                data,
            )

            return jsonify({
                "success": False,
                "message": "The payment was unsuccessful.",
            }), 400

        return jsonify({
            "success": False,
            "message": (
                "Payment is still being processed. "
                "Please check again shortly."
            ),
            "payment_status": data.get("status"),
        }), 202

    except PaystackRequestUncertainError as exc:
        db.session.rollback()

        current_app.logger.warning(
            "Paystack callback verification is uncertain. "
            "Reference: %s. Reason: %s",
            reference,
            exc,
        )

        return jsonify({
            "success": False,
            "message": (
                "Your payment status could not be confirmed yet. "
                "Please do not make another payment."
            ),
            "reference": reference,
            "verification_required": True,
        }), 202

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Storefront Paystack callback verification failed. "
            "Reference: %s",
            reference,
        )

        return jsonify({
            "success": False,
            "message": (
                "We could not verify this payment at the moment. "
                "Please do not make another payment until you "
                "confirm the transaction status."
            ),
        }), 400


# ============================================================
# PAYSTACK WEBHOOK
# ============================================================

@storefront_payment_bp.route(
    "/webhook/<slug>",
    methods=["POST"],
)
def webhook(slug):
    storefront = get_storefront_by_slug(slug)

    if not storefront:
        abort(404)

    config = get_company_payment_config(
        storefront.company_id
    )

    if not config or not config.is_enabled:
        abort(400)

    reference = None

    try:
        secret_key = get_company_paystack_secret(config)

        signature = request.headers.get(
            "x-paystack-signature",
            "",
        )

        raw_body = request.get_data()

        expected_signature = hmac.new(
            secret_key.encode("utf-8"),
            raw_body,
            hashlib.sha512,
        ).hexdigest()

        if not hmac.compare_digest(
            signature,
            expected_signature,
        ):
            abort(403)

        event = request.get_json(silent=True) or {}
        event_type = event.get("event")

        if event_type not in (
            "charge.success",
            "charge.failed",
        ):
            return jsonify({
                "success": True,
                "message": "Webhook event received.",
            }), 200

        event_data = event.get("data") or {}
        reference = event_data.get("reference")

        if not reference:
            return jsonify({
                "success": False,
                "message": "Transaction reference is missing.",
            }), 400

        payment = StorefrontPayment.query.filter_by(
            company_id=storefront.company_id,
            reference=reference,
            provider="Paystack",
        ).first()

        if not payment:
            return jsonify({
                "success": True,
                "message": "No matching payment record.",
            }), 200

        verified_data = verify_paystack_transaction(
            reference,
            secret_key,
        )

        if verified_data.get("status") == "success":
            if not validate_verified_transaction(
                payment,
                verified_data,
            ):
                logger.warning(
                    "Webhook transaction validation failed: %s",
                    reference,
                )

                return jsonify({
                    "success": False,
                    "message": "Transaction validation failed.",
                }), 400

            process_verified_payment(
                payment,
                verified_data,
            )

        elif verified_data.get("status") == "failed":
            record_verified_payment_failure(
                payment,
                verified_data,
            )

        return jsonify({
            "success": True,
            "message": "Webhook processed.",
        }), 200

    except HTTPException:
        raise

    except PaystackRequestUncertainError as exc:
        db.session.rollback()

        current_app.logger.warning(
            "Paystack webhook verification is uncertain. "
            "Reference: %s. Reason: %s",
            reference,
            exc,
        )

        return jsonify({
            "success": False,
            "message": (
                "Transaction verification is temporarily unavailable."
            ),
        }), 500

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Storefront Paystack webhook processing failed."
        )

        return jsonify({
            "success": False,
            "message": "Webhook processing failed.",
        }), 500
