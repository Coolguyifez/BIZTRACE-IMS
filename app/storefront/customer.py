
from datetime import datetime, timezone

from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    abort,
)

from app.extensions import db
from app.models import OnlineOrder, OnlineOrderStatusHistory
from app.storage.storage import get_storefront_image_url

from . import storefront_bp


# ============================================================
# CUSTOMER ORDER HELPERS
# ============================================================

def get_customer_order(token):
    order = OnlineOrder.query.filter_by(
        customer_access_token=token
    ).first()

    if (
        not order
        or not order.company
        or not order.company.is_active
    ):
        abort(404)

    return order


# ============================================================
# STOREFRONT BRANDING
# ============================================================

def get_customer_order_storefront(order):
    """
    Retrieve the storefront associated with the order's company.
    """

    return order.company.storefront


def get_customer_order_logo_url(storefront):
    """
    Generate the public storefront logo URL.
    """

    if not storefront or not storefront.logo_path:
        return None

    return get_storefront_image_url(
        storefront.logo_path
    )


# ============================================================
# CUSTOMER ORDER DETAILS
# ============================================================

@storefront_bp.route("/order/<token>")
def customer_order(token):

    order = get_customer_order(token)

    # --------------------------------------------------------
    # STOREFRONT BRANDING
    # --------------------------------------------------------

    storefront = get_customer_order_storefront(order)

    logo_url = get_customer_order_logo_url(
        storefront
    )

    return render_template(
        "storefront/customer_order.html",
        order=order,
        storefront=storefront,
        logo_url=logo_url,
    )


# ============================================================
# ACCEPT DELIVERY QUOTATION
# ============================================================

@storefront_bp.route(
    "/order/<token>/accept-delivery",
    methods=["POST"]
)
def accept_delivery_quote(token):

    order = get_customer_order(token)

    # --------------------------------------------------------
    # PREVENT ACCEPTANCE AFTER ORDER COMPLETION
    # --------------------------------------------------------

    if order.order_status in (
        "Cancelled",
        "Delivered",
        "Returned",
    ) or order.dispatched_at is not None:

        flash(
            "This order can no longer accept a delivery quotation.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=token
            )
        )

    # --------------------------------------------------------
    # REQUIRE A PENDING DELIVERY QUOTATION
    # --------------------------------------------------------

    if order.delivery_fee_status != "Quoted":

        flash(
            "There is no pending delivery quotation to accept.",
            "warning",
        )

        return redirect(
            url_for(
                "storefront.customer_order",
                token=token
            )
        )

    # --------------------------------------------------------
    # ACCEPT DELIVERY FEE
    # --------------------------------------------------------

    old_status = order.delivery_fee_status

    order.delivery_fee_status = "Accepted"

    order.delivery_fee_accepted_at = datetime.now(
        timezone.utc
    )

    # --------------------------------------------------------
    # RECORD STATUS HISTORY
    # --------------------------------------------------------

    history = OnlineOrderStatusHistory(
        order_id=order.id,
        status_type="Delivery Fee",
        old_status=old_status,
        new_status="Accepted",
        notes="Customer accepted the delivery fee quotation.",
        updated_by=None,
    )

    db.session.add(history)

    db.session.commit()

    flash(
        "Delivery quotation accepted. Your order total is now confirmed.",
        "success",
    )

    return redirect(
        url_for(
            "storefront.customer_order",
            token=token
        )
    )
