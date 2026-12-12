from app.utils.company_settings import (
    format_currency,
    get_currency_code,
)
from app.notifications.service import notify_success
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
import uuid
import json

from flask import (
    render_template,
    redirect,
    url_for,
    request,
    flash,
    abort,
    g,
    current_app,
)
from flask_login import login_required, current_user
from sqlalchemy import or_, func

from app.extensions import db

from app.models import (
    Storefront,
    StorefrontPaymentConfig,
    OnlineOrder,
    OnlineOrderItem,
    OnlineOrderStatusHistory,
    StorefrontStockReservation,
    StorefrontPayment,
    CompanyMembership,
    BranchMembership,
    Branch,
    BranchStock,
    Customer,
    Sale,
    SaleItem,
    Payment,
    Category,
    Product,
    Service,
    CustomerPushSubscription,
    CustomerPushSubscriptionOrder,

)
from app.storage.storage import get_storefront_image_url
from app.utils.document_numbers import generate_company_invoice_number

from .helpers import money, to_decimal
from .security import encrypt_storefront_secret
from . import storefront_admin_bp

def utc_now():
    return datetime.now(timezone.utc)



# ============================================================
# CUSTOMER STOREFRONT PUSH NOTIFICATIONS
# ============================================================

def send_customer_order_push(
    order,
    title,
    message,
    category="storefront_order",
):
    """
    Send a browser push notification to customers whose
    subscriptions are linked to this specific order.

    This function:
    - Does not use staff Notification records.
    - Does not change order status.
    - Does not modify stock or payments.
    - Does not fail the order transaction if push delivery fails.
    - Deactivates subscriptions that are no longer valid.
    """

    if not order:
        return

    try:

        private_key = current_app.config.get(
            "VAPID_PRIVATE_KEY"
        )

        vapid_subject = current_app.config.get(
            "VAPID_SUBJECT"
        )

        if not private_key or not vapid_subject:
            current_app.logger.warning(
                "Customer push skipped: VAPID configuration "
                "is missing."
            )
            return

        if not order.customer_access_token:
            current_app.logger.warning(
                "Customer push skipped: order %s has no "
                "customer access token.",
                order.id,
            )
            return

        # ----------------------------------------------------
        # FIND ONLY SUBSCRIPTIONS LINKED TO THIS ORDER
        # ----------------------------------------------------

        subscriptions = (
            CustomerPushSubscription.query
            .join(
                CustomerPushSubscriptionOrder,
                CustomerPushSubscriptionOrder.subscription_id
                == CustomerPushSubscription.id,
            )
            .filter(
                CustomerPushSubscriptionOrder.order_id == order.id,
                CustomerPushSubscription.company_id == order.company_id,
                CustomerPushSubscription.is_active.is_(True),
            )
            .all()
        )

        if not subscriptions:
            current_app.logger.info(
                "No active customer push subscriptions found "
                "for storefront order %s.",
                order.order_number,
            )
            return

        # ----------------------------------------------------
        # CUSTOMER ORDER TRACKING URL
        # ----------------------------------------------------

        tracking_url = url_for(
            "storefront.customer_order",
            token=order.customer_access_token,
            _external=True,
        )

        # ========================================================
        # STOREFRONT NOTIFICATION BRANDING
        # ========================================================

        from app.storage.storage import get_storefront_image_url

        storefront = Storefront.query.filter_by(
            company_id=order.company_id
        ).first()

        storefront_logo_url = None

        if storefront and storefront.logo_path:
            try:
                storefront_logo_url = get_storefront_image_url(
                    storefront.logo_path
                )
            except Exception:
                current_app.logger.exception(
                    "Could not resolve storefront logo for order %s.",
                    order.order_number,
                )

        # ----------------------------------------------------
        # PUSH PAYLOAD
        # ----------------------------------------------------

        payload = {
            "title": title,
            "body": message,
            "message": message,
            "url": tracking_url,
            "category": category,
            "notification_type": "storefront_order",
            "order_id": order.id,
            "order_number": order.order_number,
            "created_at": utc_now().isoformat(),

            # Storefront branding
            "icon": (
                    storefront_logo_url
                    or "/static/icons/7.png"
            ),
        }
        # ----------------------------------------------------
        # SEND PUSH NOTIFICATIONS
        # ----------------------------------------------------

        from pywebpush import webpush, WebPushException

        invalid_subscriptions = []

        for subscription in subscriptions:

            subscription_info = {
                "endpoint": subscription.endpoint,
                "keys": {
                    "p256dh": subscription.p256dh,
                    "auth": subscription.auth,
                },
            }

            try:

                webpush(
                    subscription_info=subscription_info,
                    data=json.dumps(payload),
                    vapid_private_key=private_key,
                    vapid_claims={
                        "sub": vapid_subject,
                    },
                )

                current_app.logger.info(
                    "Customer push sent for order %s.",
                    order.order_number,
                )

            except WebPushException as error:

                response = getattr(
                    error,
                    "response",
                    None,
                )

                status_code = getattr(
                    response,
                    "status_code",
                    None,
                )

                current_app.logger.warning(
                    "Customer push failed for order %s. "
                    "HTTP status: %s. Error: %s",
                    order.order_number,
                    status_code,
                    error,
                )

                # 404 and 410 mean the push subscription
                # is no longer valid.
                if status_code in (404, 410):
                    invalid_subscriptions.append(
                        subscription
                    )

            except Exception:

                current_app.logger.exception(
                    "Unexpected customer push error "
                    "for order %s.",
                    order.order_number,
                )

        # ----------------------------------------------------
        # DEACTIVATE EXPIRED SUBSCRIPTIONS
        # ----------------------------------------------------

        if invalid_subscriptions:

            for subscription in invalid_subscriptions:
                subscription.is_active = False

            try:
                db.session.commit()

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "Unable to deactivate expired customer "
                    "push subscriptions for order %s.",
                    order.order_number,
                )

    except Exception:

        current_app.logger.exception(
            "Customer push notification processing failed "
            "for order %s.",
            getattr(order, "id", None),
        )


# ============================================================
# ACCESS CONTROL
# ============================================================

def get_management_company():
    """
    Resolve the company selected by the authenticated user.

    System Administrators must also select a company before
    managing that company's storefront.
    """

    company = getattr(g, "current_company", None)

    if company is None and not current_user.is_system_admin:
        company = getattr(current_user, "company", None)

    if company is None:
        abort(403)

    if not company.is_active:
        abort(403)

    return company


def require_storefront_permission(permission):
    company = get_management_company()

    if not current_user.has_permission(
        permission,
        company=company.id
    ):
        abort(403)

    return company


def get_company_storefront(company):
    """
    Management lookup deliberately does not require publication.
    """

    return Storefront.query.filter_by(
        company_id=company.id
    ).first()


def get_company_order(company, order_id):
    order = OnlineOrder.query.filter_by(
        id=order_id,
        company_id=company.id
    ).first()

    if not order:
        abort(404)

    return order


def user_can_access_branch(company, branch_id):
    """
    Company Administrators can access every branch.
    Other users need an active branch membership.
    """

    if current_user.is_system_admin:
        return True

    if current_user.is_company_admin:
        membership = CompanyMembership.query.filter_by(
            user_id=current_user.id,
            company_id=company.id,
            status="active"
        ).first()

        return membership is not None

    branch_membership = (
        BranchMembership.query
        .join(Branch, Branch.id == BranchMembership.branch_id)
        .filter(
            BranchMembership.user_id == current_user.id,
            BranchMembership.branch_id == branch_id,
            BranchMembership.status == "active",
            Branch.company_id == company.id,
            Branch.is_active.is_(True)
        )
        .first()
    )

    return branch_membership is not None


def require_order_branch_access(company, order):
    if not user_can_access_branch(company, order.branch_id):
        abort(403)


def get_accessible_orders_query(company):
    query = OnlineOrder.query.filter_by(
        company_id=company.id
    )

    if current_user.is_system_admin:
        return query

    if current_user.is_company_admin:
        membership = CompanyMembership.query.filter_by(
            user_id=current_user.id,
            company_id=company.id,
            status="active"
        ).first()

        if not membership:
            abort(403)

        return query

    branch_ids = [
        membership.branch_id
        for membership in (
            BranchMembership.query
            .join(Branch, Branch.id == BranchMembership.branch_id)
            .filter(
                BranchMembership.user_id == current_user.id,
                BranchMembership.status == "active",
                Branch.company_id == company.id,
                Branch.is_active.is_(True)
            )
            .all()
        )
    ]

    return query.filter(
        OnlineOrder.branch_id.in_(branch_ids)
    )


# ============================================================
# ORDER HISTORY
# ============================================================

def add_order_history(
    order,
    status_type,
    old_status,
    new_status,
    notes=None
):
    history = OnlineOrderStatusHistory(
        order_id=order.id,
        status_type=status_type,
        old_status=old_status,
        new_status=new_status,
        notes=notes,
        updated_by=current_user.id
    )

    db.session.add(history)


# ============================================================
# STOREFRONT PAYMENT HELPERS
# ============================================================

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

def update_order_payment_totals(order):
    """
    Recalculate successful goods payments only.

    OnlineOrder.amount_paid remains a goods-payment figure.
    Delivery-fee payments are tracked separately.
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
            StorefrontPayment.payment_purpose == "order_balance",
            StorefrontPayment.status == "Success",
        )
        .scalar()
    )

    order_total = money(order.total or 0)
    delivery_fee = money(order.delivery_fee or 0)

    goods_total = max(
        order_total - delivery_fee,
        Decimal("0.00"),
    )

    paid = money(successful_payments or 0)

    paid = min(paid, goods_total)

    balance = max(
        goods_total - paid,
        Decimal("0.00"),
    )

    if paid >= goods_total:
        payment_status = "Paid"
    elif paid > Decimal("0.00"):
        payment_status = "Partially Paid"
    else:
        payment_status = "Unpaid"

    order.amount_paid = paid
    order.payment_status = payment_status

    if payment_status == "Paid":
        if not order.paid_at:
            order.paid_at = datetime.now(timezone.utc)
    else:
        order.paid_at = None

    return paid, balance, payment_status



def get_or_create_storefront_sale(order, company):
    """
    Create or retrieve the normal BizTrace Sale for a storefront order.

    Financial treatment:
    - Sale.tax stores the delivery fee (displayed as Charges).
    - Sale.vat_amount stores VAT separately.
    - Sale.total includes goods, delivery fee and VAT.
    - Sale.paid_amount includes successful goods and delivery payments.
    - Sale.balance is the remaining balance on the complete Sale.

    OnlineOrder.amount_paid continues to track goods payments only.

    This function does not:
    - Deduct inventory.
    - Consume stock reservations.
    - Require full payment.
    - Change dispatch or delivery status.
    - Commit the database transaction.
    """

    now = datetime.now(timezone.utc)

    # --------------------------------------------------------
    # VALIDATE ORDER
    # --------------------------------------------------------

    if not order:
        raise ValueError("A valid storefront order is required.")

    if not company or order.company_id != company.id:
        raise ValueError(
            "The storefront order does not belong to this company."
        )

    if not order.branch_id:
        raise ValueError(
            "The storefront order must have an assigned branch."
        )

    # --------------------------------------------------------
    # CALCULATE SALE FINANCIALS
    # --------------------------------------------------------

    subtotal = money(order.subtotal or 0)
    discount = money(order.discount or 0)
    delivery_fee = money(order.delivery_fee or 0)
    vat_amount = money(order.vat_amount or 0)

    if subtotal < Decimal("0.00"):
        raise ValueError("The order subtotal cannot be negative.")

    if discount < Decimal("0.00"):
        raise ValueError("The order discount cannot be negative.")

    if discount > subtotal:
        raise ValueError(
            "The order discount cannot exceed the subtotal."
        )

    if delivery_fee < Decimal("0.00"):
        raise ValueError("The delivery fee cannot be negative.")

    if vat_amount < Decimal("0.00"):
        raise ValueError("The VAT amount cannot be negative.")

    # The order total must already contain:
    # discounted subtotal + VAT + delivery fee.
    # Do not add delivery fee or VAT again.

    sale_total = money(order.total or 0)

    if sale_total < Decimal("0.00"):
        raise ValueError(
            "The storefront order total cannot be negative."
        )

    expected_sale_total = money(
        max(
            subtotal - discount,
            Decimal("0.00")
        )
        + vat_amount
        + delivery_fee
    )

    if sale_total != expected_sale_total:
        raise ValueError(
            "The storefront order total is inconsistent. "
            "Expected the discounted subtotal plus VAT and "
            "delivery fee. Please correct the order financials "
            "before creating the Sale."
        )

    # --------------------------------------------------------
    # CALCULATE SUCCESSFUL GOODS PAYMENTS
    # --------------------------------------------------------

    goods_paid_result = (
        db.session.query(
            func.coalesce(
                func.sum(StorefrontPayment.amount),
                0,
            )
        )
        .filter(
            StorefrontPayment.company_id == order.company_id,
            StorefrontPayment.order_id == order.id,
            StorefrontPayment.payment_purpose == "order_balance",
            StorefrontPayment.status == "Success",
        )
        .scalar()
    )

    goods_paid = money(goods_paid_result or 0)

    # --------------------------------------------------------
    # CALCULATE SUCCESSFUL DELIVERY-FEE PAYMENTS
    # --------------------------------------------------------

    delivery_paid_result = (
        db.session.query(
            func.coalesce(
                func.sum(StorefrontPayment.amount),
                0,
            )
        )
        .filter(
            StorefrontPayment.company_id == order.company_id,
            StorefrontPayment.order_id == order.id,
            StorefrontPayment.payment_purpose == "delivery_fee",
            StorefrontPayment.status == "Success",
        )
        .scalar()
    )

    delivery_paid = money(delivery_paid_result or 0)

    # --------------------------------------------------------
    # CALCULATE TOTAL SALE PAYMENTS
    # --------------------------------------------------------

    paid_amount = money(
        goods_paid + delivery_paid
    )

    if goods_paid < Decimal("0.00"):
        raise ValueError(
            "Successful goods payments cannot be negative."
        )

    if delivery_paid < Decimal("0.00"):
        raise ValueError(
            "Successful delivery payments cannot be negative."
        )

    if paid_amount > sale_total:
        raise ValueError(
            "Successful storefront payments exceed the Sale total. "
            "Please reconcile the payment records before "
            "synchronizing the Sale."
        )

    balance = money(
        sale_total - paid_amount
    )

    if paid_amount >= sale_total:
        sale_payment_status = "Paid"
    elif paid_amount > Decimal("0.00"):
        sale_payment_status = "Partially Paid"
    else:
        sale_payment_status = "Unpaid"

    # --------------------------------------------------------
    # LOAD ORDER ITEMS
    # --------------------------------------------------------

    order_items = (
        OnlineOrderItem.query
        .filter_by(
            order_id=order.id,
        )
        .order_by(
            OnlineOrderItem.id.asc()
        )
        .all()
    )

    if not order_items:
        raise ValueError(
            "This storefront order has no items to convert "
            "into a Sale."
        )

    # --------------------------------------------------------
    # LOAD BRANCH PURCHASE COSTS
    # --------------------------------------------------------

    product_ids = {
        item.product_id
        for item in order_items
        if item.item_type == "product" and item.product_id
    }

    branch_stock_costs = {}

    if product_ids:

        branch_stocks = (
            BranchStock.query
            .filter(
                BranchStock.branch_id == order.branch_id,
                BranchStock.product_id.in_(product_ids),
            )
            .all()
        )

        branch_stock_costs = {
            stock.product_id: (
                Decimal(str(stock.branch_purchase_price))
                if stock.branch_purchase_price is not None
                else None
            )
            for stock in branch_stocks
        }

    # --------------------------------------------------------
    # FIND EXISTING SALE
    # --------------------------------------------------------

    sale = None

    if order.sale_id:

        sale = (
            Sale.query
            .filter_by(
                id=order.sale_id,
                company_id=company.id,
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

    # --------------------------------------------------------
    # CREATE SALE IF IT DOES NOT EXIST
    # --------------------------------------------------------

    else:

        sale_notes = (
            f"Storefront order: {order.order_number}"
        )

        if delivery_fee > Decimal("0.00"):
            sale_notes += (
                f"\nDelivery fee recorded under Charges: "
                f"{delivery_fee:,.2f} "
                f"{order.currency or 'NGN'}"
            )

        if order.delivery_address:
            sale_notes += (
                f"\nDelivery address: {order.delivery_address}"
            )

        sale = Sale(
            company_id=company.id,
            branch_id=order.branch_id,
            customer_id=order.customer_id,

            invoice_number=generate_company_invoice_number(
                company.id
            ),

            sale_date=now.date(),

            subtotal=subtotal,
            discount=discount,

            # Delivery fee is the Sale Charges amount.
            tax=delivery_fee,

            # VAT remains separate.
            vat_amount=vat_amount,

            # Already includes delivery fee and VAT.
            total=sale_total,

            paid_amount=paid_amount,
            balance=balance,

            status="Completed",
            payment_status=sale_payment_status,

            notes=sale_notes,
            created_by=current_user.id,
        )

        db.session.add(sale)
        db.session.flush()

        order.sale_id = sale.id

    # --------------------------------------------------------
    # SYNCHRONIZE SALE ITEM SNAPSHOTS AND UNIT COSTS
    # --------------------------------------------------------

    existing_sale_items = (
        SaleItem.query
        .filter_by(
            sale_id=sale.id,
        )
        .order_by(
            SaleItem.id.asc()
        )
        .with_for_update()
        .all()
    )

    unmatched_sale_items = list(existing_sale_items)

    for item in order_items:

        # Product cost comes from the order's branch stock.
        # Service items do not carry inventory purchase costs.

        unit_cost = None

        if item.item_type == "product" and item.product_id:

            unit_cost = branch_stock_costs.get(
                item.product_id
            )

            if unit_cost is None:
                current_app.logger.warning(
                    "Purchase cost is missing for storefront order "
                    "%s, product ID %s, branch ID %s.",
                    order.order_number,
                    item.product_id,
                    order.branch_id,
                )

        item_discount = money(item.discount or 0)
        item_unit_price = money(item.unit_price or 0)
        item_total = money(item.total or 0)
        item_quantity = item.quantity

        # ----------------------------------------------------
        # FIND EXISTING MATCHING SALE ITEM
        # ----------------------------------------------------

        matching_sale_item = next(
            (
                sale_item
                for sale_item in unmatched_sale_items
                if (
                    sale_item.item_type == item.item_type
                    and sale_item.product_id == item.product_id
                    and sale_item.service_id == item.service_id
                    and sale_item.item_name == item.item_name
                    and sale_item.item_code == item.item_code
                    and sale_item.quantity == item_quantity
                    and money(sale_item.unit_price or 0)
                    == item_unit_price
                )
            ),
            None,
        )

        if matching_sale_item:

            unmatched_sale_items.remove(
                matching_sale_item
            )

            # Refresh the existing SaleItem snapshot.
            matching_sale_item.unit_price = item_unit_price
            matching_sale_item.unit_cost = unit_cost
            matching_sale_item.discount = item_discount

            # Storefront item tax is not the delivery charge.
            matching_sale_item.tax = Decimal("0.00")

            matching_sale_item.total = item_total

        else:

            # Create the missing SaleItem.
            sale_item = SaleItem(
                sale_id=sale.id,

                item_type=item.item_type,
                product_id=item.product_id,
                service_id=item.service_id,

                item_name=item.item_name,
                item_code=item.item_code,

                quantity=item_quantity,
                unit_price=item_unit_price,
                unit_cost=unit_cost,

                discount=item_discount,
                tax=Decimal("0.00"),

                total=item_total,
            )

            db.session.add(sale_item)

    # --------------------------------------------------------
    # SYNCHRONIZE SALE FINANCIALS
    # --------------------------------------------------------

    sale.subtotal = subtotal
    sale.discount = discount

    # Delivery fee is recorded once as Charges.
    sale.tax = delivery_fee

    # VAT remains separate.
    sale.vat_amount = vat_amount

    # Do not add delivery fee or VAT again.
    sale.total = sale_total

    # Both successful payment purposes contribute to the Sale.
    sale.paid_amount = paid_amount
    sale.balance = balance

    sale.payment_status = sale_payment_status

    # --------------------------------------------------------
    # SYNCHRONIZE SUCCESSFUL STOREFRONT PAYMENTS
    # --------------------------------------------------------

    sync_storefront_sale_payments(
        order,
        sale,
    )

    return sale



def sync_storefront_sale_payments(order, sale):
    """
    Synchronize every successful goods and delivery-fee
    payment belonging to a storefront order.

    Existing Payment records are updated instead of duplicated.

    This function does not commit the transaction.
    """

    if not order or not sale:
        raise ValueError(
            "An order and Sale are required for payment synchronization."
        )

    successful_payments = (
        StorefrontPayment.query
        .filter(
            StorefrontPayment.company_id == order.company_id,
            StorefrontPayment.order_id == order.id,
            StorefrontPayment.payment_purpose.in_([
                "order_balance",
                "delivery_fee",
            ]),
            StorefrontPayment.status == "Success",
        )
        .order_by(
            StorefrontPayment.id.asc()
        )
        .all()
    )

    synchronized_payments = []

    for storefront_payment in successful_payments:

        normal_payment = create_normal_payment_record(
            storefront_payment=storefront_payment,
            order=order,
            sale=sale,
        )

        if normal_payment:
            synchronized_payments.append(
                normal_payment
            )

    return synchronized_payments


def create_normal_payment_record(
    storefront_payment,
    order,
    sale,
):
    """
    Synchronize successful storefront payments into the normal
    BizTrace Payment table.

    Both goods payments and delivery-fee payments are linked
    to the same Sale.

    Supported purposes:
        - order_balance
        - delivery_fee

    This function does not commit the transaction.
    """

    # --------------------------------------------------------
    # VALIDATE INPUTS
    # --------------------------------------------------------

    if not storefront_payment or not order or not sale:
        raise ValueError(
            "Storefront payment, order and Sale are required."
        )

    if storefront_payment.order_id != order.id:
        raise ValueError(
            "The storefront payment does not belong to this order."
        )

    if storefront_payment.company_id != order.company_id:
        raise ValueError(
            "The storefront payment company does not match the order."
        )

    if (
        sale.company_id != order.company_id
        or sale.branch_id != order.branch_id
    ):
        raise ValueError(
            "The Sale does not belong to the order's company and branch."
        )

    # --------------------------------------------------------
    # PAYMENT STATUS
    # --------------------------------------------------------

    if storefront_payment.status != "Success":
        raise ValueError(
            "Only successful storefront payments can be "
            "synchronized with a normal Payment record."
        )

    # --------------------------------------------------------
    # PAYMENT PURPOSE
    # --------------------------------------------------------

    payment_purpose = (
        storefront_payment.payment_purpose or ""
    ).strip().lower()

    if payment_purpose not in (
        "order_balance",
        "delivery_fee",
    ):
        raise ValueError(
            "Unsupported storefront payment purpose."
        )

    # --------------------------------------------------------
    # AMOUNT
    # --------------------------------------------------------

    amount = money(
        storefront_payment.amount or 0
    )

    if amount <= Decimal("0.00"):
        raise ValueError(
            "The storefront payment amount must be greater than zero."
        )

    # --------------------------------------------------------
    # REFERENCE
    # --------------------------------------------------------

    reference = str(
        storefront_payment.reference or ""
    ).strip()

    if not reference:
        raise ValueError(
            "The storefront payment reference is missing."
        )

    # --------------------------------------------------------
    # PAYMENT DETAILS
    # --------------------------------------------------------

    payment_method = (
        storefront_payment.payment_method or "Other"
    )

    bank_name = (
        storefront_payment.bank_name or None
    )

    account_name = (
        storefront_payment.account_name or None
    )

    account_number = (
        storefront_payment.account_number or None
    )

    payment_notes = (
        f"Storefront order {order.order_number}. "
        f"Payment purpose: {payment_purpose.replace('_', ' ')}. "
        f"Customer reference: "
        f"{storefront_payment.customer_reference or 'N/A'}"
    )

    payment_date = (
        storefront_payment.paid_at
        or utc_now()
    )

    # --------------------------------------------------------
    # FIND EXISTING NORMAL PAYMENT
    # --------------------------------------------------------

    existing_payment = (
        Payment.query
        .filter_by(
            company_id=order.company_id,
            reference=reference,
        )
        .with_for_update()
        .first()
    )

    if existing_payment:

        if existing_payment.sale_id not in (None, sale.id):
            raise ValueError(
                "This payment reference is already linked "
                "to another Sale."
            )

        if existing_payment.branch_id != order.branch_id:
            raise ValueError(
                "This payment reference belongs to another branch."
            )

        if existing_payment.purchase_id is not None:
            raise ValueError(
                "This payment reference is already linked "
                "to a Purchase."
            )

        # ----------------------------------------------------
        # UPDATE EXISTING PAYMENT
        # ----------------------------------------------------

        existing_payment.sale_id = sale.id
        existing_payment.amount = amount
        existing_payment.method = payment_method

        # Preserve existing bank details when the source
        # storefront payment does not contain them.
        existing_payment.bank_name = (
            bank_name
            or existing_payment.bank_name
        )

        existing_payment.account_name = (
            account_name
            or existing_payment.account_name
        )

        existing_payment.account_number = (
            account_number
            or existing_payment.account_number
        )

        existing_payment.payment_date = (
            payment_date
            or existing_payment.payment_date
            or utc_now()
        )

        existing_payment.notes = payment_notes

        return existing_payment

    # --------------------------------------------------------
    # GET CREATOR
    # --------------------------------------------------------

    try:
        creator_id = (
            current_user.id
            if current_user.is_authenticated
            else None
        )

    except (AttributeError, RuntimeError):
        creator_id = None

    # --------------------------------------------------------
    # CREATE NORMAL BIZTRACE PAYMENT
    # --------------------------------------------------------

    payment = Payment(
        company_id=order.company_id,
        branch_id=order.branch_id,
        sale_id=sale.id,

        amount=amount,

        method=payment_method,

        bank_name=bank_name,
        account_name=account_name,
        account_number=account_number,

        reference=reference,

        payment_date=payment_date,

        notes=payment_notes,

        created_by=creator_id,
    )

    db.session.add(payment)

    return payment

def get_manual_payment_pair(order, storefront_payment):
    """
    Return the payment record(s) belonging to one combined
    manual Pay Now submission.

    Supports:
    - Goods payment only.
    - Delivery-fee payment only.
    - Goods and delivery-fee payments together.
    """

    def parse_metadata(payment):
        try:
            data = json.loads(payment.gateway_response or "{}")
        except (TypeError, ValueError):
            raise ValueError(
                "The payment allocation information is invalid."
            )

        if not isinstance(data, dict):
            raise ValueError(
                "The payment allocation information is invalid."
            )

        return data

    def parse_money(value):
        try:
            return money(Decimal(str(value)))
        except (TypeError, ValueError, ArithmeticError):
            raise ValueError(
                "The combined payment allocation information is invalid."
            )

    selected_data = parse_metadata(storefront_payment)

    if (
        selected_data.get("submission_type")
        != "customer_manual_payment"
        or selected_data.get("combined_payment") is not True
    ):
        return [storefront_payment]

    if (
        storefront_payment.company_id != order.company_id
        or storefront_payment.order_id != order.id
    ):
        raise ValueError(
            "This payment does not belong to the selected order."
        )

    payment_purpose = storefront_payment.payment_purpose

    if payment_purpose not in {
        "order_balance",
        "delivery_fee",
    }:
        raise ValueError(
            "This combined payment has an unsupported payment purpose."
        )

    combined_amount = parse_money(
        selected_data.get("combined_amount")
    )
    goods_amount = parse_money(
        selected_data.get("goods_amount")
    )
    delivery_amount = parse_money(
        selected_data.get("delivery_fee_amount")
    )

    if (
        combined_amount <= Decimal("0.00")
        or goods_amount < Decimal("0.00")
        or delivery_amount < Decimal("0.00")
        or goods_amount + delivery_amount != combined_amount
    ):
        raise ValueError(
            "The combined payment allocation information is invalid."
        )

    if payment_purpose == "order_balance":
        if goods_amount <= Decimal("0.00"):
            raise ValueError(
                "The goods payment allocation is inconsistent."
            )

        if selected_data.get("allocation_part") != "order_balance":
            raise ValueError(
                "The goods payment allocation information is invalid."
            )

        goods_payment = storefront_payment

        goods_reference = storefront_payment.reference

        delivery_payment = None

    else:
        if selected_data.get("allocation_part") != "delivery_fee":
            raise ValueError(
                "The delivery-fee allocation information is invalid."
            )

        if delivery_amount <= Decimal("0.00"):
            raise ValueError(
                "The delivery-fee payment allocation is inconsistent."
            )

        delivery_payment = storefront_payment

        goods_reference = selected_data.get(
            "related_goods_payment_reference"
        )

        goods_payment = None

        if goods_amount > Decimal("0.00"):
            if not goods_reference:
                raise ValueError(
                    "The combined payment is missing its linked "
                    "goods payment reference."
                )

            goods_payment = (
                StorefrontPayment.query
                .filter_by(
                    company_id=order.company_id,
                    order_id=order.id,
                    reference=goods_reference,
                    payment_purpose="order_balance",
                )
                .with_for_update()
                .first()
            )

    # Find the delivery-fee record when the selected record is
    # the goods payment.
    if (
        payment_purpose == "order_balance"
        and delivery_amount > Decimal("0.00")
    ):
        candidates = (
            StorefrontPayment.query
            .filter_by(
                company_id=order.company_id,
                order_id=order.id,
                payment_purpose="delivery_fee",
                provider=storefront_payment.provider,
            )
            .with_for_update()
            .all()
        )

        for candidate in candidates:
            candidate_data = parse_metadata(candidate)

            if (
                candidate_data.get("submission_type")
                == "customer_manual_payment"
                and candidate_data.get("combined_payment") is True
                and candidate_data.get(
                    "related_goods_payment_reference"
                ) == goods_reference
            ):
                delivery_payment = candidate
                break

    # Validate the records required by the allocation.
    if (
        goods_amount > Decimal("0.00")
        and goods_payment is None
    ):
        raise ValueError(
            "The linked goods payment could not be found."
        )

    if (
        delivery_amount > Decimal("0.00")
        and delivery_payment is None
    ):
        raise ValueError(
            "The linked delivery-fee payment could not be found."
        )

    if (
        goods_amount == Decimal("0.00")
        and goods_payment is not None
    ):
        raise ValueError(
            "An unexpected goods payment record was found."
        )

    if (
        delivery_amount == Decimal("0.00")
        and delivery_payment is not None
    ):
        raise ValueError(
            "An unexpected delivery-fee payment record was found."
        )

    payments = []

    if goods_payment is not None:
        payments.append(goods_payment)

    if delivery_payment is not None:
        payments.append(delivery_payment)

    # Ensure both records describe the same submission.
    for payment in payments:
        payment_data = parse_metadata(payment)

        if (
            payment.company_id != order.company_id
            or payment.order_id != order.id
        ):
            raise ValueError(
                "A linked payment belongs to a different order."
            )

        if (
            payment.provider != storefront_payment.provider
            or payment.payment_method != storefront_payment.payment_method
            or payment.currency != storefront_payment.currency
            or payment.customer_reference
            != storefront_payment.customer_reference
            or payment.evidence_storage_path
            != storefront_payment.evidence_storage_path
        ):
            raise ValueError(
                "The linked payment records do not belong to "
                "the same customer payment submission."
            )

        if (
            payment.status != "Pending"
            or payment.review_status != "Pending"
        ):
            raise ValueError(
                "This combined payment has already been processed "
                "or one of its payment records is no longer pending."
            )

        if (
            payment_data.get("submission_type")
            != "customer_manual_payment"
            or payment_data.get("combined_payment") is not True
        ):
            raise ValueError(
                "A linked payment has invalid allocation information."
            )

        if (
            parse_money(payment_data.get("combined_amount"))
            != combined_amount
            or parse_money(payment_data.get("goods_amount"))
            != goods_amount
            or parse_money(payment_data.get("delivery_fee_amount"))
            != delivery_amount
        ):
            raise ValueError(
                "The linked payment allocations do not match."
            )

    if (
        goods_payment is not None
        and money(goods_payment.amount or 0) != goods_amount
    ):
        raise ValueError(
            "The goods payment amount does not match "
            "the submitted allocation."
        )

    if (
        delivery_payment is not None
        and money(delivery_payment.amount or 0) != delivery_amount
    ):
        raise ValueError(
            "The delivery-fee payment amount does not match "
            "the submitted allocation."
        )

    return payments


# ============================================================
# STOREFRONT SETTINGS
# ============================================================

@storefront_admin_bp.route(
    "/settings",
    methods=["GET", "POST"]
)
@login_required
def storefront_settings():

    company = require_storefront_permission(
        "manage_storefront_settings"
    )

    storefront = get_company_storefront(company)

    if request.method == "POST":

        name = (
            request.form.get("name") or ""
        ).strip()

        slug = (
            request.form.get("slug") or ""
        ).strip().lower()

        description = (
            request.form.get("description") or ""
        ).strip()

        allow_products = (
            request.form.get("allow_products") == "on"
        )

        allow_services = (
            request.form.get("allow_services") == "on"
        )

        is_published = (
            request.form.get("is_published") == "on"
        )

        logo_file = request.files.get("logo")
        cover_file = request.files.get("cover_image")

        remove_logo = (
            request.form.get("remove_logo") == "on"
        )

        remove_cover = (
            request.form.get("remove_cover_image") == "on"
        )

        if not name:
            flash("Storefront name is required.", "danger")

            return render_template(
                "storefront/manage/storefront_settings.html",
                company=company,
                storefront=storefront,
            )

        if len(name) > 150:
            flash(
                "Storefront name cannot exceed 150 characters.",
                "danger"
            )

            return render_template(
                "storefront/manage/storefront_settings.html",
                company=company,
                storefront=storefront,
            )

        if not re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*",
            slug
        ):
            flash(
                "The storefront URL must contain only lowercase "
                "letters, numbers and single hyphens between words.",
                "danger"
            )

            return render_template(
                "storefront/manage/storefront_settings.html",
                company=company,
                storefront=storefront,
            )

        if len(slug) > 150:
            flash(
                "The storefront URL cannot exceed 150 characters.",
                "danger"
            )

            return render_template(
                "storefront/manage/storefront_settings.html",
                company=company,
                storefront=storefront,
            )

        existing_slug = Storefront.query.filter(
            Storefront.slug == slug,
            Storefront.company_id != company.id
        ).first()

        if existing_slug:
            flash(
                "This storefront URL is already being used "
                "by another company. Choose another URL.",
                "danger"
            )

            return render_template(
                "storefront/manage/storefront_settings.html",
                company=company,
                storefront=storefront,
            )

        from app.storage.storage import (
            validate_storefront_image,
            upload_storefront_image,
            delete_storefront_image,
        )

        uploaded_paths = []
        old_paths_to_delete = []

        try:
            logo_data = None
            cover_data = None

            if logo_file and logo_file.filename:
                logo_data = validate_storefront_image(
                    logo_file
                )

            if cover_file and cover_file.filename:
                cover_data = validate_storefront_image(
                    cover_file
                )

            if storefront is None:
                storefront = Storefront(
                    company_id=company.id
                )

                db.session.add(storefront)

            storefront.name = name
            storefront.slug = slug
            storefront.description = description or None

            storefront.allow_products = allow_products
            storefront.allow_services = allow_services
            storefront.is_published = is_published

            if logo_data:
                image_bytes, extension, content_type = logo_data

                new_logo_path = upload_storefront_image(
                    image_bytes=image_bytes,
                    company_id=company.id,
                    image_type="logo",
                    extension=extension,
                    content_type=content_type,
                )

                uploaded_paths.append(new_logo_path)

                if storefront.logo_path:
                    old_paths_to_delete.append(
                        storefront.logo_path
                    )

                storefront.logo_path = new_logo_path

            elif remove_logo and storefront.logo_path:
                old_paths_to_delete.append(
                    storefront.logo_path
                )

                storefront.logo_path = None

            if cover_data:
                image_bytes, extension, content_type = cover_data

                new_cover_path = upload_storefront_image(
                    image_bytes=image_bytes,
                    company_id=company.id,
                    image_type="cover",
                    extension=extension,
                    content_type=content_type,
                )

                uploaded_paths.append(new_cover_path)

                if storefront.cover_image_path:
                    old_paths_to_delete.append(
                        storefront.cover_image_path
                    )

                storefront.cover_image_path = new_cover_path

            elif remove_cover and storefront.cover_image_path:
                old_paths_to_delete.append(
                    storefront.cover_image_path
                )

                storefront.cover_image_path = None

            db.session.commit()

            for old_path in old_paths_to_delete:
                try:
                    delete_storefront_image(old_path)

                except Exception:
                    current_app.logger.exception(
                        "Unable to delete old storefront image: %s",
                        old_path
                    )

            flash(
                "Storefront settings saved successfully.",
                "success"
            )

            return redirect(
                url_for(
                    "storefront_admin.storefront_settings"
                )
            )

        except ValueError as exc:
            db.session.rollback()

            for path in uploaded_paths:
                try:
                    delete_storefront_image(path)

                except Exception:
                    current_app.logger.exception(
                        "Unable to clean up uploaded storefront image: %s",
                        path
                    )

            flash(str(exc), "danger")

        except Exception:
            db.session.rollback()

            for path in uploaded_paths:
                try:
                    delete_storefront_image(path)

                except Exception:
                    current_app.logger.exception(
                        "Unable to clean up uploaded storefront image: %s",
                        path
                    )

            current_app.logger.exception(
                "Unable to save storefront settings for company %s.",
                company.id
            )

            flash(
                "Unable to save storefront settings. "
                "Please check the application logs.",
                "danger"
            )

    from app.storage.storage import get_storefront_image_url

    logo_url = None
    cover_image_url = None

    if storefront:
        logo_url = get_storefront_image_url(
            storefront.logo_path
        )

        cover_image_url = get_storefront_image_url(
            storefront.cover_image_path
        )

    return render_template(
        "storefront/manage/storefront_settings.html",
        company=company,
        storefront=storefront,
        logo_url=logo_url,
        cover_image_url=cover_image_url,
    )


# ============================================================
# STOREFRONT PAYMENT SETTINGS
# ============================================================

@storefront_admin_bp.route(
    "/payment-settings",
    methods=["GET", "POST"]
)
@login_required
def payment_settings():

    company = require_storefront_permission(
        "manage_storefront_settings"
    )

    config = StorefrontPaymentConfig.query.filter_by(
        company_id=company.id
    ).first()

    def render_payment_settings():
        return render_template(
            "storefront/manage/payment_settings.html",
            company=company,
            config=config,
            has_secret=bool(
                config and config.secret_key_encrypted
            ),
            has_paypal_api_secret=bool(
                config and config.paypal_client_secret_encrypted
            ),
        )

    if request.method == "POST":

        # ----------------------------------------------------
        # PAYSTACK SETTINGS
        # ----------------------------------------------------

        public_key = (
            request.form.get("public_key") or ""
        ).strip()

        secret_key = (
            request.form.get("secret_key") or ""
        ).strip()

        currency = (
            request.form.get("currency") or "NGN"
        ).strip().upper()

        is_enabled = (
            request.form.get("is_enabled") == "on"
        )

        is_test_mode = (
            request.form.get("is_test_mode") == "on"
        )

        # ----------------------------------------------------
        # BANK TRANSFER SETTINGS
        # ----------------------------------------------------

        bank_transfer_enabled = (
            request.form.get("bank_transfer_enabled") == "on"
        )

        bank_name = (
            request.form.get("bank_name") or ""
        ).strip()

        bank_account_name = (
            request.form.get("bank_account_name") or ""
        ).strip()

        bank_account_number = (
            request.form.get("bank_account_number") or ""
        ).strip()

        bank_transfer_instructions = (
            request.form.get("bank_transfer_instructions") or ""
        ).strip()

        # ----------------------------------------------------
        # MANUAL PAYPAL SETTINGS
        # ----------------------------------------------------

        paypal_manual_enabled = (
            request.form.get("paypal_manual_enabled") == "on"
        )

        paypal_email = (
            request.form.get("paypal_email") or ""
        ).strip()

        paypal_manual_instructions = (
            request.form.get("paypal_manual_instructions") or ""
        ).strip()

        # ----------------------------------------------------
        # PAYPAL API SETTINGS
        # ----------------------------------------------------

        paypal_api_enabled = (
            request.form.get("paypal_api_enabled") == "on"
        )

        paypal_client_id = (
            request.form.get("paypal_client_id") or ""
        ).strip()

        paypal_client_secret = (
            request.form.get("paypal_client_secret") or ""
        ).strip()

        paypal_is_test_mode = (
            request.form.get("paypal_is_test_mode") == "on"
        )

        def validation_error(message):
            flash(message, "danger")
            return render_payment_settings()

        # ----------------------------------------------------
        # VALIDATE CURRENCY
        # ----------------------------------------------------

        if not re.fullmatch(r"[A-Z]{3}", currency):
            return validation_error(
                "Enter a valid three-letter currency code."
            )

        # ----------------------------------------------------
        # VALIDATE PAYSTACK CREDENTIALS
        # ----------------------------------------------------

        effective_public_key = (
            public_key
            if public_key
            else (
                config.public_key
                if config else None
            )
        )

        effective_secret_exists = bool(
            secret_key
            or (
                config
                and config.secret_key_encrypted
            )
        )

        if is_enabled:
            if not effective_public_key:
                return validation_error(
                    "Enter your Paystack public key before enabling Paystack."
                )

            if not effective_secret_exists:
                return validation_error(
                    "Enter your Paystack secret key before enabling Paystack."
                )

        expected_public_prefix = (
            "pk_test_" if is_test_mode else "pk_live_"
        )

        expected_secret_prefix = (
            "sk_test_" if is_test_mode else "sk_live_"
        )

        if (
            effective_public_key
            and not effective_public_key.startswith(
                expected_public_prefix
            )
        ):
            return validation_error(
                "Your Paystack public key does not match "
                "the selected payment mode."
            )

        if (
            secret_key
            and not secret_key.startswith(
                expected_secret_prefix
            )
        ):
            return validation_error(
                "Your Paystack secret key does not match "
                "the selected payment mode."
            )

        # ----------------------------------------------------
        # VALIDATE BANK TRANSFER
        # ----------------------------------------------------

        if bank_transfer_enabled:

            if not bank_name:
                return validation_error(
                    "Enter the bank name before enabling bank transfer."
                )

            if not bank_account_name:
                return validation_error(
                    "Enter the bank account name before enabling bank transfer."
                )

            if not bank_account_number:
                return validation_error(
                    "Enter the bank account number before enabling bank transfer."
                )

            if not re.fullmatch(
                r"[A-Za-z0-9\- ]{5,50}",
                bank_account_number
            ):
                return validation_error(
                    "Enter a valid bank account number."
                )

        # ----------------------------------------------------
        # VALIDATE MANUAL PAYPAL
        # ----------------------------------------------------

        if paypal_manual_enabled:

            if not paypal_email:
                return validation_error(
                    "Enter your PayPal receiving email before "
                    "enabling manual PayPal payments."
                )

            if not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+",
                paypal_email
            ):
                return validation_error(
                    "Enter a valid PayPal receiving email address."
                )

        elif paypal_email and not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            paypal_email
        ):
            return validation_error(
                "Enter a valid PayPal receiving email address."
            )

        # ----------------------------------------------------
        # VALIDATE PAYPAL API CREDENTIALS
        # ----------------------------------------------------

        effective_paypal_secret_exists = bool(
            paypal_client_secret
            or (
                config
                and config.paypal_client_secret_encrypted
            )
        )

        effective_paypal_client_id = (
            paypal_client_id
            if paypal_client_id
            else (
                config.paypal_client_id
                if config else None
            )
        )

        if paypal_api_enabled:

            if not effective_paypal_client_id:
                return validation_error(
                    "Enter your PayPal Client ID before enabling "
                    "automatic PayPal checkout."
                )

            if not effective_paypal_secret_exists:
                return validation_error(
                    "Enter your PayPal Client Secret before enabling "
                    "automatic PayPal checkout."
                )

        # ----------------------------------------------------
        # CREATE CONFIGURATION IF NECESSARY
        # ----------------------------------------------------

        try:

            if config is None:
                config = StorefrontPaymentConfig(
                    company_id=company.id,
                    provider="Paystack"
                )

                db.session.add(config)

            # ------------------------------------------------
            # SAVE PAYSTACK SETTINGS
            # ------------------------------------------------

            if public_key:
                config.public_key = public_key

            if secret_key:
                config.secret_key_encrypted = (
                    encrypt_storefront_secret(secret_key)
                )

            config.currency = currency
            config.is_enabled = is_enabled
            config.is_test_mode = is_test_mode

            # ------------------------------------------------
            # SAVE BANK TRANSFER SETTINGS
            # ------------------------------------------------

            config.bank_transfer_enabled = bank_transfer_enabled
            config.bank_name = bank_name or None
            config.bank_account_name = bank_account_name or None
            config.bank_account_number = bank_account_number or None

            config.bank_transfer_instructions = (
                bank_transfer_instructions or None
            )

            # ------------------------------------------------
            # SAVE MANUAL PAYPAL SETTINGS
            # ------------------------------------------------

            config.paypal_manual_enabled = paypal_manual_enabled
            config.paypal_email = paypal_email or None

            config.paypal_manual_instructions = (
                paypal_manual_instructions or None
            )

            # ------------------------------------------------
            # SAVE PAYPAL API SETTINGS
            # ------------------------------------------------

            if paypal_client_id:
                config.paypal_client_id = paypal_client_id

            if paypal_client_secret:
                config.paypal_client_secret_encrypted = (
                    encrypt_storefront_secret(
                        paypal_client_secret
                    )
                )

            config.paypal_api_enabled = paypal_api_enabled
            config.paypal_is_test_mode = paypal_is_test_mode

            db.session.commit()

            flash(
                "Storefront payment settings saved successfully.",
                "success"
            )

            return redirect(
                url_for(
                    "storefront_admin.payment_settings"
                )
            )

        except Exception:

            db.session.rollback()

            current_app.logger.exception(
                "Unable to save storefront payment settings "
                "for company %s.",
                company.id
            )

            flash(
                "Unable to save payment settings. "
                "Please check the application logs.",
                "danger"
            )

            config = StorefrontPaymentConfig.query.filter_by(
                company_id=company.id
            ).first()

    return render_payment_settings()


# ============================================================
# STOREFRONT MANAGEMENT HOME
# ============================================================

@storefront_admin_bp.route("/")
@login_required
def dashboard():

    company = require_storefront_permission(
        "view_storefront_orders"
    )

    storefront = get_company_storefront(company)

    orders_query = get_accessible_orders_query(company)

    total_orders = orders_query.count()

    pending_orders = orders_query.filter(
        OnlineOrder.order_status.in_([
            "Awaiting Confirmation",
            "Pending Confirmation",
        ])
    ).count()

    processing_orders = orders_query.filter(
        OnlineOrder.order_status.in_([
            "Confirmed",
            "Processing",
        ])
    ).count()

    dispatched_orders = orders_query.filter_by(
        order_status="Dispatched"
    ).count()

    recent_orders = (
        orders_query
        .order_by(OnlineOrder.created_at.desc())
        .limit(10)
        .all()
    )

    return render_template(
        "storefront/manage/dashboard.html",
        company=company,
        storefront=storefront,
        total_orders=total_orders,
        pending_orders=pending_orders,
        processing_orders=processing_orders,
        dispatched_orders=dispatched_orders,
        recent_orders=recent_orders,
    )


# ============================================================
# ORDER LIST
# ============================================================

@storefront_admin_bp.route("/orders")
@login_required
def orders():

    company = require_storefront_permission(
        "view_storefront_orders"
    )

    query = get_accessible_orders_query(company)

    status = (request.args.get("status") or "").strip()
    search = (request.args.get("search") or "").strip()

    if status:
        query = query.filter(
            OnlineOrder.order_status == status
        )

    if search:
        search_term = f"%{search}%"

        query = query.filter(
            or_(
                OnlineOrder.order_number.ilike(search_term),
                OnlineOrder.customer_name.ilike(search_term),
                OnlineOrder.customer_email.ilike(search_term),
                OnlineOrder.customer_phone.ilike(search_term),
            )
        )

    page = request.args.get("page", 1, type=int)

    pagination = (
        query
        .order_by(OnlineOrder.created_at.desc())
        .paginate(
            page=page,
            per_page=20,
            error_out=False
        )
    )

    return render_template(
        "storefront/manage/orders.html",
        company=company,
        orders=pagination.items,
        pagination=pagination,
        selected_status=status,
        search=search,
    )


# ============================================================
# ORDER DETAILS
# ============================================================

@storefront_admin_bp.route("/orders/<int:order_id>")
@login_required
def order_detail(order_id):

    company = require_storefront_permission(
        "view_storefront_orders"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    reservations = StorefrontStockReservation.query.filter_by(
        company_id=company.id,
        order_id=order.id
    ).all()

    history = (
        OnlineOrderStatusHistory.query
        .filter_by(order_id=order.id)
        .order_by(OnlineOrderStatusHistory.created_at.desc())
        .all()
    )

    payments = (
        StorefrontPayment.query
        .filter_by(
            company_id=company.id,
            order_id=order.id,
        )
        .order_by(StorefrontPayment.created_at.desc())
        .all()
    )

    return render_template(
        "storefront/manage/order_detail.html",
        company=company,
        order=order,
        reservations=reservations,
        history=history,
        payments=payments,

        # Use the company's configured currency.
        currency_code=get_currency_code(company.id),

        # Format amounts using the company's currency settings.
        format_currency=lambda amount: format_currency(
            amount,
            company=company.id
        )
    )

# ============================================================
# CONFIRM ORDER
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/confirm",
    methods=["POST"]
)
@login_required
def confirm_order(order_id):

    company = require_storefront_permission(
        "manage_storefront_orders"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    if order.order_status not in (
        "Awaiting Confirmation",
        "Pending Confirmation",
    ):
        flash(
            "This order cannot be confirmed in its current status.",
            "warning"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    old_status = order.order_status

    order.order_status = "Confirmed"

    add_order_history(
        order=order,
        status_type="Order",
        old_status=old_status,
        new_status="Confirmed",
        notes="Order confirmed by company staff."
    )

    db.session.commit()

    send_customer_order_push(
        order=order,
        title="Your Order Has Been Confirmed",
        message=(
            f"Good news! Your order {order.order_number} "
            "has been confirmed and is being prepared."
        ),
        category="success",
    )

    flash("Order confirmed successfully.", "success")

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order.id
        )
    )



# ============================================================
# DISPATCH STOREFRONT ORDER
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/dispatch",
    methods=["POST"],
)
@login_required
def dispatch_order(order_id):

    company = require_storefront_permission(
        "manage_storefront_orders"
    )

    require_order_branch_access(
        company,
        get_company_order(company, order_id)
    )

    order = (
        OnlineOrder.query
        .filter_by(
            id=order_id,
            company_id=company.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    try:

        if order.order_status not in ("Confirmed", "Processing"):
            raise ValueError(
                "Only confirmed or processing orders can be dispatched."
            )

        if order.dispatched_at is not None:
            raise ValueError(
                "This order has already been dispatched."
            )

        branch = Branch.query.filter_by(
            id=order.branch_id,
            company_id=company.id,
            is_active=True,
        ).first()

        if not branch:
            raise ValueError(
                "The order's branch is missing or inactive."
            )

        from app.sales.routes import record_inventory_transaction

        now = datetime.now(timezone.utc)

        order_items = (
            OnlineOrderItem.query
            .filter_by(order_id=order.id)
            .all()
        )

        if not order_items:
            raise ValueError(
                "This order has no items to dispatch."
            )

        expected_quantities = {}

        for item in order_items:

            if item.item_type == "product":

                if not item.product_id:
                    raise ValueError(
                        "An order product is missing its product reference."
                    )

                quantity = Decimal(str(item.quantity))

                if quantity <= Decimal("0"):
                    raise ValueError(
                        "An order contains an invalid product quantity."
                    )

                expected_quantities[item.product_id] = (
                    expected_quantities.get(
                        item.product_id,
                        Decimal("0"),
                    ) + quantity
                )

        reservations = (
            StorefrontStockReservation.query
            .filter_by(
                company_id=company.id,
                order_id=order.id,
                branch_id=order.branch_id,
                status="Active",
            )
            .with_for_update()
            .all()
        )

        for reservation in reservations:

            expiry = reservation.expires_at

            if expiry.tzinfo is None:
                expiry = expiry.replace(
                    tzinfo=timezone.utc
                )

            if expiry <= now:
                raise ValueError(
                    "One or more stock reservations have expired. "
                    "Review the stock reservation before dispatching."
                )

        reserved_quantities = {}

        for reservation in reservations:

            product_id = reservation.product_id
            quantity = Decimal(str(reservation.quantity))

            if quantity <= Decimal("0"):
                raise ValueError(
                    "An invalid stock reservation was found."
                )

            reserved_quantities[product_id] = (
                reserved_quantities.get(
                    product_id,
                    Decimal("0"),
                ) + quantity
            )

        if expected_quantities != reserved_quantities:
            raise ValueError(
                "The order's stock reservations do not match "
                "its product quantities. Review the reservations."
            )

        stock_records = {}

        for product_id, quantity in expected_quantities.items():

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
                raise ValueError(
                    f"Branch stock assignment for product "
                    f"ID {product_id} is missing."
                )

            physical_quantity = Decimal(
                str(stock.quantity or 0)
            )

            reserved_quantity = Decimal(
                str(stock.reserved_quantity or 0)
            )

            if physical_quantity < quantity:
                raise ValueError(
                    f"Insufficient physical stock for product "
                    f"ID {product_id}."
                )

            if reserved_quantity < quantity:
                raise ValueError(
                    f"Reserved stock for product "
                    f"ID {product_id} is insufficient."
                )

            stock_records[product_id] = stock

        # ----------------------------------------------------
        # DEDUCT PHYSICAL STOCK DURING DISPATCH
        # ----------------------------------------------------

        for product_id, quantity in expected_quantities.items():

            stock = stock_records[product_id]

            stock.quantity = (
                Decimal(str(stock.quantity or 0)) - quantity
            )

            stock.reserved_quantity = (
                Decimal(str(stock.reserved_quantity or 0))
                - quantity
            )

            record_inventory_transaction(
                company_id=company.id,
                branch_id=order.branch_id,
                product_id=product_id,
                transaction_type="Sale",
                quantity=-quantity,
                reference_type="OnlineOrder",
                reference_id=order.id,
                notes=(
                    f"Stock deducted when dispatching "
                    f"online order {order.order_number}."
                ),
                user_id=current_user.id,
            )

        # ----------------------------------------------------
        # CONSUME STOCK RESERVATIONS
        # ----------------------------------------------------

        for reservation in reservations:

            reservation.status = "Consumed"
            reservation.consumed_at = now

        # ----------------------------------------------------
        # CREATE OR RETRIEVE BIZTRACE SALE
        #
        # Uses the existing helper.
        # Goods and services are recorded as a Sale.
        # Delivery fees remain separate.
        # Successful goods payments are synchronized.
        # This helper must not deduct inventory.
        # ----------------------------------------------------

        sale = get_or_create_storefront_sale(
            order,
            company,
        )

        if not sale:
            raise ValueError(
                "The BizTrace sales record could not be created "
                "for this storefront order."
            )

        # ----------------------------------------------------
        # UPDATE ORDER AND DELIVERY STATUS
        # ----------------------------------------------------

        old_order_status = order.order_status
        old_delivery_status = order.delivery_status

        order.order_status = "Dispatched"
        order.delivery_status = "In Transit"
        order.dispatched_at = now

        add_order_history(
            order=order,
            status_type="Order",
            old_status=old_order_status,
            new_status="Dispatched",
            notes=(
                "Order dispatched. Reserved stock deducted, "
                "inventory transactions recorded, and BizTrace "
                "sales record created or retrieved."
            ),
        )

        add_order_history(
            order=order,
            status_type="Delivery",
            old_status=old_delivery_status,
            new_status="In Transit",
            notes="Order handed over for delivery.",
        )

        # ----------------------------------------------------
        # COMMIT EVERYTHING TOGETHER
        # ----------------------------------------------------

        db.session.commit()

        # ----------------------------------------------------
        # STOREFRONT SALE CREATED NOTIFICATION
        # ----------------------------------------------------

        try:
            notify_success(
                company_id=company.id,
                branch_id=order.branch_id,
                title="Storefront Sale Created",
                message=(
                    f"Order {order.order_number} has been dispatched "
                    f"and its BizTrace sales record "
                    f"({sale.invoice_number}) is available."
                ),
                notification_category="storefront_sale",
                reference_type="sale",
                reference_id=sale.id,
                link=url_for(
                    "sales.view_sale",
                    sale_id=sale.id,
                ),
            )

        except Exception:
            current_app.logger.exception(
                "Failed to create storefront sale notification "
                "for order %s and sale %s.",
                order.id,
                sale.id,
            )

        send_customer_order_push(
            order=order,
            title="Your Order Has Been Dispatched",
            message=(
                f"Your order {order.order_number} has been dispatched "
                "and is now on its way to you."
            ),
            category="storefront_order",
        )

        flash(
            f"Order {order.order_number} dispatched successfully. "
            f"The corresponding BizTrace sales record is available.",
            "success",
        )

    except ValueError as error:

        db.session.rollback()

        flash(str(error), "warning")

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Unable to dispatch storefront order %s.",
            order_id,
        )

        flash(
            "An unexpected error occurred while dispatching "
            "the order. Please check the application logs.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order_id,
        )
    )

# ============================================================
# MARK STOREFRONT ORDER AS DELIVERED
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/deliver",
    methods=["POST"],
)
@login_required
def deliver_order(order_id):

    company = require_storefront_permission(
        "manage_storefront_orders"
    )

    existing_order = get_company_order(
        company,
        order_id
    )

    require_order_branch_access(
        company,
        existing_order
    )

    order = (
        OnlineOrder.query
        .filter_by(
            id=order_id,
            company_id=company.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    try:

        # Only dispatched orders can be marked as delivered.
        if (
            order.order_status != "Dispatched"
            or order.delivery_status != "In Transit"
            or order.dispatched_at is None
        ):
            raise ValueError(
                "Only dispatched orders that are currently "
                "In Transit can be marked as delivered."
            )

        old_order_status = order.order_status
        old_delivery_status = order.delivery_status

        now = datetime.now(timezone.utc)

        # Update order and delivery statuses.
        order.order_status = "Delivered"
        order.delivery_status = "Delivered"
        order.delivered_at = now
        # Record order history.
        add_order_history(
            order=order,
            status_type="Order",
            old_status=old_order_status,
            new_status="Delivered",
            notes=(
                "Order successfully delivered to the customer "
                "and confirmed by staff."
            ),
        )

        add_order_history(
            order=order,
            status_type="Delivery",
            old_status=old_delivery_status,
            new_status="Delivered",
            notes=(
                "Delivery completed and confirmed by staff."
            ),
        )

        db.session.commit()

        send_customer_order_push(
            order=order,
            title="Your Order Has Been Delivered",
            message=(
                f"Your order {order.order_number} has been successfully "
                "delivered. Thank you for shopping with us!"
            ),
            category="success",
        )

        flash(
            f"Order {order.order_number} marked as delivered successfully.",
            "success",
        )

    except ValueError as error:

        db.session.rollback()

        flash(str(error), "warning")

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Unable to mark storefront order %s as delivered.",
            order_id,
        )

        flash(
            "An unexpected error occurred while confirming delivery. "
            "Please check the application logs.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order_id,
        )
    )



# ============================================================
# DELIVERY FEE QUOTATION
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/quote-delivery",
    methods=["POST"]
)
@login_required
def quote_delivery(order_id):

    company = require_storefront_permission(
        "manage_storefront_delivery"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    # --------------------------------------------------------
    # VALIDATE ORDER STATUS
    # --------------------------------------------------------

    if order.order_status in (
        "Cancelled",
        "Delivered",
        "Returned",
    ):
        flash(
            "A delivery quotation cannot be changed for this order.",
            "warning"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    # --------------------------------------------------------
    # VALIDATE DELIVERY FEE
    # --------------------------------------------------------

    try:
        delivery_fee = money(
            request.form.get("delivery_fee", "0")
        )

    except (TypeError, ValueError, ArithmeticError):
        flash(
            "Please enter a valid delivery fee.",
            "danger"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    if delivery_fee < Decimal("0.00"):
        flash(
            "Delivery fee cannot be negative.",
            "danger"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    # --------------------------------------------------------
    # CAPTURE PREVIOUS VALUES
    # --------------------------------------------------------

    old_status = order.delivery_fee_status

    old_fee = money(
        order.delivery_fee or 0
    )

    # --------------------------------------------------------
    # RECALCULATE ORDER TOTAL
    # --------------------------------------------------------

    subtotal = money(
        order.subtotal or 0
    )

    discount = money(
        order.discount or 0
    )

    vat_amount = money(
        order.vat_amount or 0
    )

    discounted_subtotal = money(
        max(
            subtotal - discount,
            Decimal("0.00")
        )
    )

    # Delivery fee is the only additional delivery charge.
    # Do not include order.tax separately.
    new_total = money(
        discounted_subtotal
        + vat_amount
        + delivery_fee
    )

    if new_total <= Decimal("0.00"):
        flash(
            "The calculated order total is invalid.",
            "danger"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    # --------------------------------------------------------
    # UPDATE ORDER FINANCIALS
    # --------------------------------------------------------

    order.delivery_fee = delivery_fee

    # Retain the field for backward compatibility.
    # It must not create another storefront charge.
    order.tax = Decimal("0.00")

    order.total = new_total

    # --------------------------------------------------------
    # UPDATE DELIVERY QUOTATION STATUS
    # --------------------------------------------------------

    order.delivery_fee_status = "Quoted"

    order.delivery_fee_quoted_at = datetime.now(
        timezone.utc
    )

    order.delivery_fee_accepted_at = None

    # --------------------------------------------------------
    # RECORD ORDER HISTORY
    # --------------------------------------------------------

    add_order_history(
        order=order,
        status_type="Delivery Fee",
        old_status=old_status,
        new_status="Quoted",
        notes=(
            f"Delivery fee quoted: "
            f"{delivery_fee} {order.currency}. "
            f"Previous delivery fee: "
            f"{old_fee} {order.currency}. "
            f"Updated order total: "
            f"{new_total} {order.currency}. "
            "Customer acceptance is required."
        )
    )

    # --------------------------------------------------------
    # COMMIT
    # --------------------------------------------------------

    try:
        db.session.commit()

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Failed to save delivery quotation for order %s.",
            order.id
        )

        flash(
            "The delivery quotation could not be saved. Please try again.",
            "danger"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    # --------------------------------------------------------
    # NOTIFY CUSTOMER
    # --------------------------------------------------------

    try:
        send_customer_order_push(
            order=order,
            title="Delivery Fee Available",
            message=(
                f"The delivery fee for order "
                f"{order.order_number} has been quoted at "
                f"{format_currency(delivery_fee, company=company.id)}. "
                "Please review your order and accept the delivery fee "
                "to continue."
            ),
            category="storefront_delivery",
        )

    except Exception:
        current_app.logger.exception(
            "Failed to send delivery quotation notification "
            "for order %s.",
            order.id
        )

    flash(
        "Delivery fee quotation saved. "
        "The customer must accept the quotation before payment.",
        "success"
    )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order.id
        )
    )


# ============================================================
# CANCEL ORDER
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/cancel",
    methods=["POST"]
)
@login_required
def cancel_order(order_id):

    company = require_storefront_permission(
        "manage_storefront_orders"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    if order.order_status in (
        "Cancelled",
        "Delivered",
        "Returned",
    ):
        flash(
            "This order cannot be cancelled in its current status.",
            "warning"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    if order.dispatched_at is not None:
        flash(
            "This order has already been dispatched. "
            "It requires staff intervention.",
            "warning"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    reason = (
        request.form.get("cancellation_reason") or ""
    ).strip()

    if not reason:
        flash(
            "Please provide a cancellation reason.",
            "warning"
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id
            )
        )

    old_status = order.order_status

    order.order_status = "Cancelled"
    order.cancellation_reason = reason

    reservations = StorefrontStockReservation.query.filter_by(
        company_id=company.id,
        order_id=order.id,
        status="Active"
    ).all()

    for reservation in reservations:

        stock = (
            BranchStock.query
            .filter_by(
                branch_id=reservation.branch_id,
                product_id=reservation.product_id
            )
            .with_for_update()
            .first()
        )

        if stock:
            current_reserved = to_decimal(
                stock.reserved_quantity
            )

            stock.reserved_quantity = max(
                current_reserved - to_decimal(reservation.quantity),
                Decimal("0")
            )

        reservation.status = "Released"
        reservation.released_at = datetime.now(timezone.utc)

    add_order_history(
        order=order,
        status_type="Order",
        old_status=old_status,
        new_status="Cancelled",
        notes=f"Cancellation reason: {reason}"
    )

    db.session.commit()

    send_customer_order_push(
        order=order,
        title="Your Order Has Been Cancelled",
        message=(
            f"Your order {order.order_number} has been cancelled. "
            f"Reason: {reason}"
        ),
        category="storefront_order",
    )

    flash(
        "Order cancelled and active stock reservations released.",
        "success"
    )

    return redirect(
        url_for("storefront_admin.orders")
    )


# ============================================================
# RECORD STOREFRONT PAYMENT
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/record-payment",
    methods=["POST"],
)
@login_required
def record_storefront_payment(order_id):

    company = require_storefront_permission(
        "record_storefront_payments"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    order = (
        OnlineOrder.query
        .filter_by(
            id=order_id,
            company_id=company.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    try:

        if order.order_status in (
            "Cancelled",
            "Returned",
        ):
            raise ValueError(
                "Payment cannot be recorded for a cancelled "
                "or returned order."
            )

        if not order.branch_id:
            raise ValueError(
                "This order does not have an assigned branch."
            )

        allowed_methods = {
            "Cash",
            "Bank Transfer",
            "Card",
            "POS",
            "Other",
            "PayPal",
        }

        payment_method = (
            request.form.get("payment_method") or ""
        ).strip()

        if payment_method not in allowed_methods:
            raise ValueError(
                "Select a valid payment method."
            )

        payment_notes = (
            request.form.get("payment_notes") or ""
        ).strip()

        if (
            payment_method == "Other"
            and not payment_notes
        ):
            raise ValueError(
                "Please describe the payment method."
            )

        try:
            payment_amount = money(
                request.form.get("amount", "0")
            )
        except Exception:
            raise ValueError(
                "Enter a valid payment amount."
            )

        if payment_amount <= Decimal("0.00"):
            raise ValueError(
                "Payment amount must be greater than zero."
            )

        outstanding_balance = get_order_outstanding_balance(
            order
        )

        if outstanding_balance <= Decimal("0.00"):
            raise ValueError(
                "This order has already been fully paid."
            )

        if payment_amount > outstanding_balance:
            raise ValueError(
                f"Payment exceeds the outstanding balance of "
                f"{outstanding_balance:,.2f}."
            )

        delivery_fee = money(order.delivery_fee or 0)

        if (
            delivery_fee > Decimal("0.00")
            and order.delivery_fee_status != "Accepted"
        ):
            raise ValueError(
                "The customer must accept the delivery fee "
                "quotation before payment can be recorded."
            )

        now = datetime.now(timezone.utc)

        reference = (
            f"MAN-{order.order_number}-"
            f"{uuid.uuid4().hex[:12].upper()}"
        )

        old_payment_status = order.payment_status

        storefront_payment = StorefrontPayment(
            company_id=company.id,
            order_id=order.id,
            provider="Manual",
            reference=reference,
            payment_purpose="order_balance",
            amount=payment_amount,
            currency=order.currency or "NGN",
            status="Success",
            payment_method=payment_method,
            recorded_by=current_user.id,
            gateway_response=payment_notes or None,
            paid_at=now,
            review_status="Not Required",
        )
        db.session.add(storefront_payment)
        db.session.flush()

        paid, balance, new_payment_status = (
            update_order_payment_totals(order)
        )

        sale = get_or_create_storefront_sale(
            order=order,
            company=company,
        )

        create_normal_payment_record(
            storefront_payment=storefront_payment,
            order=order,
            sale=sale,
        )

        add_order_history(
            order=order,
            status_type="Payment",
            old_status=old_payment_status,
            new_status=new_payment_status,
            notes=(
                f"{payment_method} payment recorded: "
                f"{payment_amount:,.2f} "
                f"{order.currency or 'NGN'}. "
                f"Reference: {reference}. "
                f"Outstanding balance: {balance:,.2f}."
            ),
        )

        db.session.commit()

        # ----------------------------------------------------
        # NOTIFY CUSTOMER OF SUCCESSFUL MANUAL PAYMENT
        # ----------------------------------------------------

        send_customer_order_push(
            order=order,
            title="Payment Received",
            message=(
                f"Your payment of "
                f"{format_currency(payment_amount, company=company.id)} "
                f"for order {order.order_number} has been received "
                "and recorded successfully."
            ),
            category="storefront_payment",
        )

        flash(
            f"Payment of {payment_amount:,.2f} recorded successfully. "
            f"Outstanding balance: {balance:,.2f}.",
            "success",
        )

    except ValueError as error:

        db.session.rollback()

        flash(str(error), "warning")

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Unable to record payment for storefront order %s.",
            order_id,
        )

        flash(
            "An unexpected error occurred while recording payment. "
            "Please check the application logs.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order_id,
        )
    )


# ============================================================
# VIEW CUSTOMER PAYMENT EVIDENCE
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/payments/<int:payment_id>/evidence",
    methods=["GET"],
)
@login_required
def storefront_payment_evidence(order_id, payment_id):

    company = require_storefront_permission(
        "record_storefront_payments"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    storefront_payment = StorefrontPayment.query.filter_by(
        id=payment_id,
        company_id=company.id,
        order_id=order.id,
    ).first()

    if not storefront_payment:
        abort(404)

    if not storefront_payment.evidence_storage_path:
        flash(
            "No payment evidence was uploaded for this payment.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id,
            )
        )

    try:

        from app.storage.storage import (
            get_payment_evidence_signed_url,
        )

        signed_url = get_payment_evidence_signed_url(
            storefront_payment.evidence_storage_path,
            expires_in=300,
        )

        if not signed_url:
            raise RuntimeError(
                "Unable to generate the payment evidence link."
            )

        return redirect(signed_url)

    except Exception:

        current_app.logger.exception(
            "Unable to open payment evidence for payment %s.",
            payment_id,
        )

        flash(
            "Unable to open the payment evidence. "
            "Please check the application logs.",
            "danger",
        )

        return redirect(
            url_for(
                "storefront_admin.order_detail",
                order_id=order.id,
            )
        )



# ============================================================
# VERIFY CUSTOMER PAYMENT
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/payments/<int:payment_id>/verify",
    methods=["POST"],
)
@login_required
def verify_storefront_payment(order_id, payment_id):

    company = require_storefront_permission(
        "record_storefront_payments"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    order = (
        OnlineOrder.query
        .filter_by(
            id=order_id,
            company_id=company.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    storefront_payment = (
        StorefrontPayment.query
        .filter_by(
            id=payment_id,
            company_id=company.id,
            order_id=order.id,
        )
        .with_for_update()
        .first()
    )

    if not storefront_payment:
        abort(404)

    try:
        # ----------------------------------------------------
        # VALIDATE PAYMENT
        # ----------------------------------------------------

        if storefront_payment.status == "Success":
            raise ValueError(
                "This payment has already been verified."
            )

        if storefront_payment.review_status != "Pending":
            raise ValueError(
                "This payment is not awaiting verification."
            )

        if storefront_payment.status != "Pending":
            raise ValueError(
                "Only pending payments can be verified."
            )

        if order.order_status in ("Cancelled", "Returned"):
            raise ValueError(
                "Payment cannot be verified for a cancelled "
                "or returned order."
            )

        if not order.branch_id:
            raise ValueError(
                "This order does not have an assigned branch."
            )

        # ----------------------------------------------------
        # GET PAYMENT ALLOCATIONS
        # ----------------------------------------------------

        payments_to_verify = get_manual_payment_pair(
            order,
            storefront_payment,
        )

        if not payments_to_verify:
            raise ValueError(
                "No valid payment allocation was found."
            )

        now = datetime.now(timezone.utc)

        verification_notes = (
            request.form.get("verification_notes") or ""
        ).strip()

        # ----------------------------------------------------
        # RECEIVING BANK DETAILS
        # ----------------------------------------------------

        receiving_bank_name = (
            request.form.get("bank_name") or ""
        ).strip()

        receiving_account_name = (
            request.form.get("account_name") or ""
        ).strip()

        receiving_account_number = (
            request.form.get("account_number") or ""
        ).strip()

        # ----------------------------------------------------
        # VALIDATE BANK DETAILS BEFORE CHANGING PAYMENT STATUS
        # ----------------------------------------------------

        is_bank_transfer = any(
            (payment.payment_method or "").strip().lower()
            in ("bank transfer", "bank_transfer")
            for payment in payments_to_verify
        )

        if is_bank_transfer and not receiving_bank_name:
            raise ValueError(
                "Enter the receiving bank name before "
                "verifying a bank transfer."
            )

        # ----------------------------------------------------
        # VALIDATE EVERY PAYMENT ALLOCATION
        # ----------------------------------------------------

        for payment in payments_to_verify:

            payment_amount = money(payment.amount or 0)

            if payment_amount <= Decimal("0.00"):
                raise ValueError(
                    "One of the submitted payment amounts is invalid."
                )

            payment_purpose = (
                payment.payment_purpose or "order_balance"
            )

            if payment_purpose == "order_balance":

                current_paid = (
                    db.session.query(
                        func.coalesce(
                            func.sum(StorefrontPayment.amount),
                            0,
                        )
                    )
                    .filter(
                        StorefrontPayment.company_id == company.id,
                        StorefrontPayment.order_id == order.id,
                        StorefrontPayment.payment_purpose
                        == "order_balance",
                        StorefrontPayment.status == "Success",
                    )
                    .scalar()
                )

                goods_total = max(
                    money(order.total or 0)
                    - money(order.delivery_fee or 0),
                    Decimal("0.00"),
                )

                outstanding = max(
                    goods_total - money(current_paid or 0),
                    Decimal("0.00"),
                )

            elif payment_purpose == "delivery_fee":

                delivery_fee = money(
                    order.delivery_fee or 0
                )

                if (
                    delivery_fee > Decimal("0.00")
                    and order.delivery_fee_status != "Accepted"
                ):
                    raise ValueError(
                        "The customer must accept the delivery fee "
                        "before the delivery-fee payment can be verified."
                    )

                current_paid = (
                    db.session.query(
                        func.coalesce(
                            func.sum(StorefrontPayment.amount),
                            0,
                        )
                    )
                    .filter(
                        StorefrontPayment.company_id == company.id,
                        StorefrontPayment.order_id == order.id,
                        StorefrontPayment.payment_purpose
                        == "delivery_fee",
                        StorefrontPayment.status == "Success",
                    )
                    .scalar()
                )

                outstanding = max(
                    delivery_fee - money(current_paid or 0),
                    Decimal("0.00"),
                )

            else:
                raise ValueError(
                    "This payment has an unsupported payment purpose."
                )

            if payment_amount > outstanding:
                raise ValueError(
                    "The submitted "
                    f"{payment_purpose.replace('_', ' ')} payment "
                    "exceeds the remaining balance. "
                    "Review the payment amount before verifying it."
                )

        # ----------------------------------------------------
        # REMEMBER OLD PAYMENT STATUS
        # ----------------------------------------------------

        old_payment_status = order.payment_status

        # ----------------------------------------------------
        # VERIFY ALL PAYMENT ALLOCATIONS
        # ----------------------------------------------------

        for payment in payments_to_verify:

            payment.status = "Success"
            payment.review_status = "Verified"
            payment.verified_by = current_user.id
            payment.verified_at = now
            payment.paid_at = now

            payment.verification_notes = (
                verification_notes or None
            )

            # ------------------------------------------------
            # SAVE RECEIVING BANK DETAILS ON EVERY BANK
            # TRANSFER ALLOCATION.
            #
            # This is important for combined Pay Now payments,
            # which may contain goods and delivery allocations.
            # ------------------------------------------------

            if (
                (payment.payment_method or "").strip().lower()
                in ("bank transfer", "bank_transfer")
            ):
                payment.bank_name = receiving_bank_name

                payment.account_name = (
                    receiving_account_name or None
                )

                payment.account_number = (
                    receiving_account_number or None
                )

        # ----------------------------------------------------
        # UPDATE NORMAL ORDER PAYMENT TOTALS
        #
        # This existing function continues to maintain the
        # OnlineOrder goods-payment accounting.
        # ----------------------------------------------------

        paid, balance, new_payment_status = (
            update_order_payment_totals(order)
        )

        # ----------------------------------------------------
        # CREATE OR UPDATE NORMAL SALE
        # ----------------------------------------------------

        sale = get_or_create_storefront_sale(
            order=order,
            company=company,
        )

        # ----------------------------------------------------
        # SYNCHRONIZE EVERY VERIFIED ALLOCATION
        #
        # Both order_balance and delivery_fee allocations
        # must be synchronized.
        #
        # create_normal_payment_record must support both
        # payment purposes for this to work.
        # ----------------------------------------------------

        for payment in payments_to_verify:

            create_normal_payment_record(
                storefront_payment=payment,
                order=order,
                sale=sale,
            )

        # ----------------------------------------------------
        # VERIFIED AMOUNT
        # ----------------------------------------------------

        verified_total = sum(
            (
                money(payment.amount or 0)
                for payment in payments_to_verify
            ),
            Decimal("0.00"),
        )

        verified_purposes = ", ".join(
            sorted({
                (
                    payment.payment_purpose or "order_balance"
                ).replace("_", " ")
                for payment in payments_to_verify
            })
        )

        # ----------------------------------------------------
        # ORDER HISTORY
        # ----------------------------------------------------

        add_order_history(
            order=order,
            status_type="Payment",
            old_status=old_payment_status,
            new_status=new_payment_status,
            notes=(
                f"{storefront_payment.provider} payment verified. "
                f"Verified allocation(s): {verified_purposes}. "
                f"Total submitted payment verified: "
                f"{verified_total:,.2f} "
                f"{order.currency or 'NGN'}. "
                f"Customer reference: "
                f"{storefront_payment.customer_reference or 'N/A'}. "
                f"Verified by staff user ID {current_user.id}. "
                f"Outstanding goods balance: {balance:,.2f}."
            ),
        )

        # ----------------------------------------------------
        # COMMIT ALL PAYMENT AND SALE CHANGES
        # ----------------------------------------------------

        db.session.commit()

        # ----------------------------------------------------
        # NOTIFY CUSTOMER OF VERIFIED PAYMENT ALLOCATIONS
        # ----------------------------------------------------

        verified_payment_purposes = {
            (
                payment.payment_purpose or "order_balance"
            )
            for payment in payments_to_verify
        }

        if "order_balance" in verified_payment_purposes:

            send_customer_order_push(
                order=order,
                title="Goods Payment Verified",
                message=(
                    f"Your goods payment for order "
                    f"{order.order_number} has been verified "
                    "successfully."
                ),
                category="storefront_payment",
            )

        if "delivery_fee" in verified_payment_purposes:

            send_customer_order_push(
                order=order,
                title="Delivery Fee Payment Verified",
                message=(
                    f"Your delivery fee payment for order "
                    f"{order.order_number} has been verified "
                    "successfully. Your delivery payment is confirmed."
                ),
                category="storefront_payment",
            )

        # ----------------------------------------------------
        # SUCCESS MESSAGE
        # ----------------------------------------------------

        flash(
            f"Payment verified successfully. "
            f"Total amount verified: {verified_total:,.2f}. "
            f"Outstanding goods balance: {balance:,.2f}.",
            "success",
        )

    except ValueError as error:

        db.session.rollback()

        flash(
            str(error),
            "warning",
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Unable to verify storefront payment %s for order %s.",
            payment_id,
            order_id,
        )

        flash(
            "An unexpected error occurred while verifying the payment. "
            "Please check the application logs.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order_id,
        )
    )


# ============================================================
# REJECT CUSTOMER PAYMENT
# ============================================================

@storefront_admin_bp.route(
    "/orders/<int:order_id>/payments/<int:payment_id>/reject",
    methods=["POST"],
)
@login_required
def reject_storefront_payment(order_id, payment_id):

    company = require_storefront_permission(
        "record_storefront_payments"
    )

    order = get_company_order(company, order_id)

    require_order_branch_access(company, order)

    order = (
        OnlineOrder.query
        .filter_by(
            id=order_id,
            company_id=company.id,
        )
        .with_for_update()
        .first()
    )

    if not order:
        abort(404)

    storefront_payment = (
        StorefrontPayment.query
        .filter_by(
            id=payment_id,
            company_id=company.id,
            order_id=order.id,
        )
        .with_for_update()
        .first()
    )

    if not storefront_payment:
        abort(404)

    try:
        if storefront_payment.status == "Success":
            raise ValueError(
                "A verified payment cannot be rejected."
            )

        if storefront_payment.review_status != "Pending":
            raise ValueError(
                "This payment is not awaiting verification."
            )

        rejection_reason = (
            request.form.get("verification_notes") or ""
        ).strip()

        if not rejection_reason:
            raise ValueError(
                "Enter a reason for rejecting this payment."
            )

        payments_to_reject = get_manual_payment_pair(
            order,
            storefront_payment,
        )

        old_review_status = storefront_payment.review_status
        now = datetime.now(timezone.utc)

        rejected_total = Decimal("0.00")

        for payment in payments_to_reject:
            rejected_total += money(payment.amount or 0)

            payment.status = "Failed"
            payment.review_status = "Rejected"
            payment.verified_by = current_user.id
            payment.verified_at = now
            payment.verification_notes = rejection_reason

        add_order_history(
            order=order,
            status_type="Payment Review",
            old_status=old_review_status,
            new_status="Rejected",
            notes=(
                "Customer-submitted payment evidence rejected. "
                f"Total rejected submission: {rejected_total:,.2f} "
                f"{order.currency or 'NGN'}. "
                f"Customer reference: "
                f"{storefront_payment.customer_reference or 'N/A'}. "
                f"Reason: {rejection_reason}. "
                f"Rejected by staff user ID {current_user.id}."
            ),
        )

        db.session.commit()

        # ----------------------------------------------------
        # NOTIFY CUSTOMER OF REJECTED PAYMENT EVIDENCE
        # ----------------------------------------------------

        send_customer_order_push(
            order=order,
            title="Payment Evidence Rejected",
            message=(
                f"Your payment submission for order "
                f"{order.order_number} could not be verified. "
                f"Reason: {rejection_reason}. "
                "Please review the reason and contact the store "
                "if you need assistance."
            ),
            category="storefront_payment",
        )

        flash(
            "Payment evidence rejected. "
            f"Total rejected submission: {rejected_total:,.2f}. "
            "No amount was credited to the order.",
            "success",
        )
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "warning")

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Unable to reject storefront payment %s for order %s.",
            payment_id,
            order_id,
        )

        flash(
            "An unexpected error occurred while rejecting the payment. "
            "Please check the application logs.",
            "danger",
        )

    return redirect(
        url_for(
            "storefront_admin.order_detail",
            order_id=order_id,
        )
    )

# ============================================================
# STOREFRONT CATALOGUE MANAGEMENT
# ============================================================

@storefront_admin_bp.route(
    "/catalogue",
    methods=["GET", "POST"]
)
@login_required
def catalogue():

    company = require_storefront_permission(
        "manage_storefront_orders"
    )

    item_type = (
        request.values.get("type") or "products"
    ).strip().lower()

    if item_type not in ("products", "services"):
        item_type = "products"

    # ========================================================
    # POST ACTIONS
    # ========================================================

    if request.method == "POST":

        action = (
            request.form.get("action") or ""
        ).strip().lower()

        # ====================================================
        # UPDATE INDIVIDUAL PRODUCT STOREFRONT DISCOUNT
        # ====================================================

        if action == "update_discount":

            if item_type != "products":
                flash(
                    "Discounts can only be applied to products.",
                    "warning"
                )

                return redirect(
                    url_for(
                        "storefront_admin.catalogue",
                        type="products"
                    )
                )

            try:
                product_id = int(
                    request.form.get(
                        "product_id",
                        ""
                    )
                )

                raw_discount = (
                    request.form.get(
                        "discount_percentage",
                        "0"
                    ) or "0"
                ).strip()

                discount_percentage = Decimal(
                    raw_discount
                )

                if not discount_percentage.is_finite():
                    raise ValueError

                if not (
                    Decimal("0")
                    <= discount_percentage
                    <= Decimal("100")
                ):
                    raise ValueError

            except (
                TypeError,
                ValueError,
                InvalidOperation
            ):

                flash(
                    "Enter a valid discount percentage between 0 and 100.",
                    "danger"
                )

                return redirect(
                    url_for(
                        "storefront_admin.catalogue",
                        type="products"
                    )
                )

            product = Product.query.filter(
                Product.id == product_id,
                Product.company_id == company.id,
                Product.classification.in_([
                    "standard",
                    "finished_good"
                ])
            ).first()

            if not product:

                flash(
                    "Product not found.",
                    "danger"
                )

            else:

                product.storefront_discount_percentage = (
                    discount_percentage
                )

                db.session.commit()

                flash(
                    f"Storefront discount updated for {product.name}.",
                    "success"
                )

            return redirect(
                url_for(
                    "storefront_admin.catalogue",
                    type="products"
                )
            )

        # ====================================================
        # BULK PUBLISH / HIDE
        # ====================================================

        if action not in ("publish", "hide"):

            flash(
                "Invalid catalogue action.",
                "danger"
            )

            return redirect(
                url_for(
                    "storefront_admin.catalogue",
                    type=item_type
                )
            )

        selected_ids = request.form.getlist(
            "selected_items"
        )

        if not selected_ids:

            flash(
                "Select at least one item.",
                "warning"
            )

            return redirect(
                url_for(
                    "storefront_admin.catalogue",
                    type=item_type
                )
            )

        try:

            selected_ids = list({
                int(item_id)
                for item_id in selected_ids
            })

        except (TypeError, ValueError):

            flash(
                "Invalid catalogue item selection.",
                "danger"
            )

            return redirect(
                url_for(
                    "storefront_admin.catalogue",
                    type=item_type
                )
            )

        visibility = action == "publish"

        # ====================================================
        # PRODUCTS
        # ====================================================

        if item_type == "products":

            items = Product.query.filter(
                Product.company_id == company.id,
                Product.id.in_(selected_ids),
                Product.classification.in_([
                    "standard",
                    "finished_good"
                ])
            ).all()

            for item in items:

                item.show_in_storefront = visibility

        # ====================================================
        # SERVICES
        # ====================================================

        else:

            items = Service.query.filter(
                Service.company_id == company.id,
                Service.id.in_(selected_ids)
            ).all()

            for item in items:

                item.show_in_storefront = visibility

        # ====================================================
        # SAVE BULK ACTION
        # ====================================================

        if not items:

            flash(
                "No matching catalogue items were found.",
                "warning"
            )

        else:

            db.session.commit()

            action_text = (
                "published" if visibility else "hidden"
            )

            flash(
                f"{len(items)} {item_type[:-1]} item(s) "
                f"{action_text} in the storefront.",
                "success"
            )

        return redirect(
            url_for(
                "storefront_admin.catalogue",
                type=item_type
            )
        )

    # ========================================================
    # GET: SEARCH AND FILTERS
    # ========================================================

    search = (
        request.args.get("search") or ""
    ).strip()

    raw_category_id = request.args.get(
        "category_id",
        ""
    )

    category_id = None

    if raw_category_id == "uncategorized":

        category_id = "uncategorized"

    elif raw_category_id:

        try:
            category_id = int(raw_category_id)

        except (TypeError, ValueError):
            category_id = None

    # ========================================================
    # CATEGORIES
    # ========================================================

    categories = Category.query.filter_by(
        company_id=company.id
    ).order_by(
        Category.name.asc()
    ).all()

    products = []
    services = []

    # ========================================================
    # PRODUCT CATALOGUE
    # ========================================================

    if item_type == "products":

        query = Product.query.filter(
            Product.company_id == company.id,
            Product.classification.in_([
                "standard",
                "finished_good"
            ])
        )

        if search:

            search_term = f"%{search}%"

            query = query.filter(
                or_(
                    Product.name.ilike(search_term),
                    Product.sku.ilike(search_term),
                    Product.barcode.ilike(search_term),
                    Product.description.ilike(search_term)
                )
            )

        if category_id == "uncategorized":

            query = query.filter(
                Product.category_id.is_(None)
            )

        elif category_id:

            query = query.filter(
                Product.category_id == category_id
            )

        products = query.outerjoin(
            Category,
            Product.category_id == Category.id
        ).order_by(
            Category.name.asc(),
            Product.name.asc()
        ).all()

    # ========================================================
    # SERVICE CATALOGUE
    # ========================================================

    else:

        query = Service.query.filter(
            Service.company_id == company.id
        )

        if search:

            search_term = f"%{search}%"

            query = query.filter(
                or_(
                    Service.name.ilike(search_term),
                    Service.service_code.ilike(search_term),
                    Service.description.ilike(search_term)
                )
            )

        services = query.order_by(
            Service.name.asc()
        ).all()

    # ========================================================
    # CATALOGUE COUNTS
    # ========================================================

    total_products = Product.query.filter(
        Product.company_id == company.id,
        Product.classification.in_([
            "standard",
            "finished_good"
        ])
    ).count()

    published_products = Product.query.filter(
        Product.company_id == company.id,
        Product.classification.in_([
            "standard",
            "finished_good"
        ]),
        Product.show_in_storefront.is_(True)
    ).count()

    total_services = Service.query.filter_by(
        company_id=company.id
    ).count()

    published_services = Service.query.filter_by(
        company_id=company.id,
        show_in_storefront=True
    ).count()

    # ========================================================
    # RENDER
    # ========================================================

    return render_template(
        "storefront/manage/catalogue.html",
        company=company,
        item_type=item_type,
        products=products,
        services=services,
        categories=categories,
        selected_category_id=category_id,
        search=search,
        total_products=total_products,
        published_products=published_products,
        total_services=total_services,
        published_services=published_services,
    )
