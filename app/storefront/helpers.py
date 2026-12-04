
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import abort
from sqlalchemy import or_

from app.extensions import db
from app.models import (
    Storefront,
    Branch,
    BranchStock,
    Product,
    Service,
    Customer,
    OnlineOrder,
)

import secrets
import hmac

from hashlib import sha256
from datetime import datetime, timedelta, timezone
from html import escape

import resend

from flask import current_app

# ============================================================
# DECIMAL HELPERS
# ============================================================

def to_decimal(value, default="0"):
    try:
        return Decimal(str(value if value is not None else default))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def money(value):
    return to_decimal(value).quantize(Decimal("0.01"))


def quantity_value(value):
    return to_decimal(value).quantize(Decimal("0.001"))


# ============================================================
# STOREFRONT LOOKUP
# ============================================================

def get_storefront_by_slug(slug):
    storefront = Storefront.query.filter_by(
        slug=slug,
        is_published=True
    ).first()

    if not storefront:
        abort(404)

    company = storefront.company

    if not company or not company.is_active:
        abort(404)

    return storefront


# ============================================================
# BRANCH HELPERS
# ============================================================

def get_storefront_branch(storefront, branch_id):
    if not branch_id:
        return None

    branch = Branch.query.filter_by(
        id=branch_id,
        company_id=storefront.company_id,
        is_active=True
    ).first()

    if not branch:
        abort(404)

    return branch


def get_storefront_branches(storefront):
    return Branch.query.filter_by(
        company_id=storefront.company_id,
        is_active=True
    ).order_by(
        Branch.is_default.desc(),
        Branch.name.asc()
    ).all()



# ============================================================
# PRODUCT HELPERS
# ============================================================

def get_storefront_products(storefront, branch):
    if not storefront.allow_products:
        return []

    if not branch:
        return []

    return (
        db.session.query(Product, BranchStock)
        .join(
            BranchStock,
            BranchStock.product_id == Product.id
        )
        .filter(
            Product.company_id == storefront.company_id,
            Product.is_active.is_(True),
            Product.show_in_storefront.is_(True),
            Product.classification.in_([
                "standard",
                "finished_good"
            ]),
            BranchStock.branch_id == branch.id
        )
        .order_by(Product.name.asc())
        .all()
    )


def get_storefront_product(storefront, branch, product_id):
    if not storefront.allow_products or not branch:
        abort(404)

    result = (
        db.session.query(Product, BranchStock)
        .join(
            BranchStock,
            BranchStock.product_id == Product.id
        )
        .filter(
            Product.id == product_id,
            Product.company_id == storefront.company_id,
            Product.is_active.is_(True),
            Product.show_in_storefront.is_(True),
            Product.classification.in_([
                "standard",
                "finished_good"
            ]),
            BranchStock.branch_id == branch.id
        )
        .first()
    )

    if not result:
        abort(404)

    product, stock = result

    return product, stock


def get_product_available_quantity(stock):
    quantity = to_decimal(stock.quantity)
    reserved = to_decimal(stock.reserved_quantity)

    return max(quantity - reserved, Decimal("0"))


def get_product_branch_price(stock, product):
    if stock.branch_selling_price is not None:
        return money(stock.branch_selling_price)

    return money(product.selling_price)


# ============================================================
# SERVICE HELPERS
# ============================================================

def get_storefront_services(storefront):
    if not storefront.allow_services:
        return []

    return Service.query.filter_by(
        company_id=storefront.company_id,
        is_active=True,
        show_in_storefront=True
    ).order_by(
        Service.name.asc()
    ).all()


def get_storefront_service(storefront, service_id):
    if not storefront.allow_services:
        abort(404)

    service = Service.query.filter_by(
        id=service_id,
        company_id=storefront.company_id,
        is_active=True,
        show_in_storefront=True
    ).first()

    if not service:
        abort(404)

    return service


# ============================================================
# CUSTOMER MATCHING
# ============================================================

def get_or_create_storefront_customer(
    company_id,
    name,
    email,
    phone,
    address=None
):
    name = (name or "").strip()
    email = (email or "").strip().lower()
    phone = (phone or "").strip()
    address = (address or "").strip()

    if not name or not phone:
        raise ValueError("Customer name and phone are required.")

    customer = None

    conditions = []

    if email:
        conditions.append(Customer.email.ilike(email))

    if phone:
        conditions.append(Customer.phone == phone)

    if conditions:
        customer = Customer.query.filter(
            Customer.company_id == company_id,
            or_(*conditions)
        ).first()

    if customer:
        customer.name = name

        if email and not customer.email:
            customer.email = email

        if phone and not customer.phone:
            customer.phone = phone

        if address:
            customer.address = address

        return customer

    customer = Customer(
        company_id=company_id,
        name=name,
        email=email or None,
        phone=phone,
        address=address or None,
        is_active=True
    )

    db.session.add(customer)
    db.session.flush()

    return customer


# ============================================================
# ORDER NUMBER
# ============================================================

def generate_online_order_number(company_id):
    while True:
        order_number = (
            f"WEB-{company_id}-"
            f"{uuid4().hex[:10].upper()}"
        )

        exists = OnlineOrder.query.filter_by(
            company_id=company_id,
            order_number=order_number
        ).first()

        if not exists:
            return order_number


# ============================================================
# STOREFRONT ORDER EMAIL VERIFICATION
# ============================================================

STOREFRONT_OTP_LENGTH = 6

STOREFRONT_OTP_EXPIRY_MINUTES = 10

STOREFRONT_OTP_MAX_ATTEMPTS = 5

STOREFRONT_OTP_RESEND_COOLDOWN_SECONDS = 60


def generate_storefront_order_code():

    minimum = 10 ** (STOREFRONT_OTP_LENGTH - 1)

    maximum = 10 ** STOREFRONT_OTP_LENGTH

    return str(
        secrets.randbelow(maximum - minimum) + minimum
    )


def get_storefront_order_fingerprint(
    company_id,
    email,
):

    secret_key = current_app.config["SECRET_KEY"]

    if isinstance(secret_key, str):
        secret_key = secret_key.encode()

    normalized_email = (
        email or ""
    ).strip().lower()

    return hmac.new(
        secret_key,
        (
            f"storefront-order:{company_id}:"
            f"{normalized_email}"
        ).encode(),
        sha256,
    ).hexdigest()


def hash_storefront_order_code(
    company_id,
    email,
    code,
):

    fingerprint = get_storefront_order_fingerprint(
        company_id,
        email,
    )

    return hmac.new(
        fingerprint.encode(),
        code.encode(),
        sha256,
    ).hexdigest()


def verify_storefront_order_code(
    company_id,
    email,
    code,
    stored_hash,
):

    calculated_hash = hash_storefront_order_code(
        company_id,
        email,
        code,
    )

    return hmac.compare_digest(
        calculated_hash,
        stored_hash or "",
    )


def send_storefront_order_verification_email(
    email,
    code,
):

    resend_api_key = current_app.config.get(
        "RESEND_API_KEY"
    )

    sender_email = current_app.config.get(
        "RESEND_FROM_EMAIL"
    )

    recipient_email = (
        email or ""
    ).strip().lower()

    if not resend_api_key:

        current_app.logger.error(
            "STOREFRONT OTP ERROR: "
            "RESEND_API_KEY is not configured."
        )

        return False

    if not sender_email:

        current_app.logger.error(
            "STOREFRONT OTP ERROR: "
            "RESEND_FROM_EMAIL is not configured."
        )

        return False

    if not recipient_email:

        return False

    resend.api_key = resend_api_key

    safe_code = escape(code)

    html_content = f"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Your order history verification code</title>
</head>

<body style="
margin:0;
padding:0;
background:#f5f7fb;
font-family:-apple-system,BlinkMacSystemFont,
'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
">

<div style="
max-width:600px;
margin:40px auto;
padding:20px;
">

<div style="
background:#ffffff;
border-radius:18px;
padding:40px 30px;
box-shadow:0 4px 20px rgba(0,0,0,0.06);
">

<div style="text-align:center;margin-bottom:30px;">

<h1 style="
margin:0;
color:#0a84ff;
font-size:28px;
font-weight:700;
">
BizTrace IMS
</h1>

<p style="color:#6b7280;font-size:14px;">
Storefront Order History
</p>

</div>

<h2 style="color:#111827;font-size:22px;">
Verify your email address
</h2>

<p style="color:#374151;font-size:15px;line-height:1.7;">
Use the verification code below to access your
storefront order history.
</p>

<div style="
text-align:center;
margin:32px 0;
">

<div style="
display:inline-block;
padding:18px 30px;
background:#f0f7ff;
border:1px solid #dbeafe;
border-radius:14px;
color:#0a84ff;
font-size:34px;
font-weight:700;
letter-spacing:8px;
">
{safe_code}
</div>

</div>

<p style="
color:#374151;
font-size:15px;
text-align:center;
">

This code expires in
<strong>{STOREFRONT_OTP_EXPIRY_MINUTES} minutes</strong>.

</p>

<p style="
color:#6b7280;
font-size:13px;
line-height:1.6;
">
If you did not request access to your order history,
you can safely ignore this email.
</p>

<div style="
margin-top:30px;
padding-top:20px;
border-top:1px solid #e5e7eb;
text-align:center;
">

<p style="color:#9ca3af;font-size:12px;">
Regards,<br>
<strong>BizTrace IMS</strong>
</p>

</div>

</div>
</div>

</body>
</html>
"""

    try:

        response = resend.Emails.send(
            {
                "from": sender_email,
                "to": [recipient_email],
                "subject": (
                    "Your BizTrace IMS order history verification code"
                ),
                "html": html_content,
            }
        )

        current_app.logger.info(
            "STOREFRONT OTP: "
            "Resend accepted verification email. "
            "Recipient=%s Response=%s",
            recipient_email,
            response,
        )

        return True

    except Exception:

        current_app.logger.exception(
            "STOREFRONT OTP EMAIL ERROR"
        )

        return False
