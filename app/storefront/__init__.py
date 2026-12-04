
from flask import Blueprint

storefront_bp = Blueprint(
    "storefront",
    __name__,
    template_folder="templates",
)

storefront_admin_bp = Blueprint(
    "storefront_admin",
    __name__,
    url_prefix="/storefront/manage",
    template_folder="templates",
)

storefront_payment_bp = Blueprint(
    "storefront_payment",
    __name__,
    url_prefix="/storefront/payment",
)

from . import routes
from . import admin
from . import payments
from . import cart
from . import checkout
from . import customer

from .payments import storefront_payment_bp
