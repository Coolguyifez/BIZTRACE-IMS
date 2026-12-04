from app.models import ProductImage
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
    get_storefront_branches,
    get_storefront_branch,
    get_storefront_products,
    get_storefront_services,
    get_storefront_product,
    get_product_available_quantity,
    get_product_branch_price,
)


# ============================================================
# PUBLIC STOREFRONT HOME
# ============================================================

@storefront_bp.route("/store/<slug>")
def home(slug):
    storefront = get_storefront_by_slug(slug)

    branches = get_storefront_branches(storefront)

    selected_branch_id = session.get(
        f"storefront_branch_{storefront.id}"
    )

    branch = None

    if selected_branch_id:
        branch = get_storefront_branch(
            storefront,
            selected_branch_id
        )

    # Automatically select the default branch when available.
    if not branch and branches:
        branch = next(
            (item for item in branches if item.is_default),
            branches[0]
        )

        session[f"storefront_branch_{storefront.id}"] = branch.id

    products = []
    services = []

    if branch:
        products = get_storefront_products(
            storefront,
            branch
        )

        services = get_storefront_services(storefront)

    # --------------------------------------------------------
    # GROUP PRODUCTS BY CATEGORY
    # --------------------------------------------------------

    grouped_products = {}

    for product, stock in products:

        category = product.category

        if category:
            group_key = category.id
            group_name = category.name
        else:
            group_key = None
            group_name = "Uncategorized"

        if group_key not in grouped_products:
            grouped_products[group_key] = {
                "name": group_name,
                "products": []
            }

        grouped_products[group_key]["products"].append(
            (product, stock)
        )

    # Display named categories alphabetically.
    # Uncategorized products appear last.
    product_categories = sorted(
        grouped_products.values(),
        key=lambda group: (
            group["name"] == "Uncategorized",
            group["name"].lower()
        )
    )

    # --------------------------------------------------------
    # STOREFRONT BRANDING AND PRODUCT IMAGES
    # --------------------------------------------------------

    from app.storage.storage import get_storefront_image_url

    logo_url = get_storefront_image_url(
        storefront.logo_path
    )

    cover_image_url = get_storefront_image_url(
        storefront.cover_image_path
    )

    # Generate public URLs for all product images.
    for product, stock in products:
        for image in product.storefront_images:
            image.display_url = get_storefront_image_url(
                image.image_path
            )

    return render_template(
        "storefront/home.html",
        storefront=storefront,
        company=storefront.company,
        branches=branches,
        selected_branch=branch,
        products=products,
        product_categories=product_categories,
        services=services,
        logo_url=logo_url,
        cover_image_url=cover_image_url,
        get_product_available_quantity=get_product_available_quantity,
        get_product_branch_price=get_product_branch_price,
    )

# ============================================================
# SELECT BRANCH
# ============================================================

@storefront_bp.route(
    "/store/<slug>/select-branch",
    methods=["POST"]
)
def select_branch(slug):
    storefront = get_storefront_by_slug(slug)

    branch_id = request.form.get("branch_id", type=int)

    if not branch_id:
        flash("Please select a branch.", "warning")
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    branch = get_storefront_branch(
        storefront,
        branch_id
    )

    session[f"storefront_branch_{storefront.id}"] = branch.id

    # A cart must never contain products from multiple branches.
    cart_key = f"storefront_cart_{storefront.id}"
    cart = session.get(cart_key, {})

    if cart and cart.get("branch_id") != branch.id:
        session.pop(cart_key, None)
        flash(
            "Your cart was cleared because you changed branches. "
            "Please add your items again.",
            "info"
        )

    flash(
        f"You are now shopping at {branch.name}.",
        "success"
    )

    return redirect(
        url_for("storefront.home", slug=slug)
    )




# ============================================================
# PRODUCT DETAILS
# ============================================================

@storefront_bp.route(
    "/store/<slug>/product/<int:product_id>"
)
def product_detail(slug, product_id):
    storefront = get_storefront_by_slug(slug)

    branch_id = session.get(
        f"storefront_branch_{storefront.id}"
    )

    if not branch_id:
        flash(
            "Please select a branch before viewing products.",
            "warning"
        )
        return redirect(
            url_for("storefront.home", slug=slug)
        )

    branch = get_storefront_branch(
        storefront,
        branch_id
    )

    product, stock = get_storefront_product(
        storefront,
        branch,
        product_id
    )

    available_quantity = get_product_available_quantity(
        stock
    )

    selling_price = get_product_branch_price(
        stock,
        product
    )

    # --------------------------------------------------------
    # STOREFRONT BRANDING
    # --------------------------------------------------------

    from app.storage.storage import get_storefront_image_url

    logo_url = None

    if storefront.logo_path:
        logo_url = get_storefront_image_url(
            storefront.logo_path
        )

    # --------------------------------------------------------
    # PRODUCT IMAGES
    # --------------------------------------------------------

    product_images = ProductImage.query.filter_by(
        company_id=storefront.company_id,
        product_id=product.id
    ).order_by(
        ProductImage.display_order.asc(),
        ProductImage.id.asc()
    ).all()

    # Generate public URLs for the product images.
    for image in product_images:
        image.display_url = get_storefront_image_url(
            image.image_path
        )

    # Put the primary image first when one is configured.
    product_images.sort(
        key=lambda image: (
            not image.is_primary,
            image.display_order,
            image.id
        )
    )

    # --------------------------------------------------------
    # RENDER PRODUCT DETAILS
    # --------------------------------------------------------

    return render_template(
        "storefront/product_detail.html",

        storefront=storefront,
        company=storefront.company,
        branch=branch,

        logo_url=logo_url,

        product=product,
        stock=stock,
        available_quantity=available_quantity,
        selling_price=selling_price,

        product_images=product_images,
    )


# ============================================================
# PUBLIC STOREFRONT NOT FOUND
# ============================================================

@storefront_bp.app_errorhandler(404)
def storefront_not_found(error):
    return render_template(
        "storefront/404.html"
    ), 404
