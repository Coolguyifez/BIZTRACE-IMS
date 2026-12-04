from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    request,
    g,
    session,
)

from flask_login import login_required, current_user

from app.company_admin.decorators import company_permission_required
from app.extensions import db

from app.models import (
    Category,
    Product,
    ProductImage,
    BranchStock,
    InventoryTransaction,
    Customer,
    Supplier,
    ProductRecipe,
    RecipeItem,
    ProductionBatch,
    ProductionBatchItem
)

from app.products.forms import (
    CategoryForm,
    ProductForm,
    AssignProductToBranchForm,
    CustomerForm,
    SupplierForm
)


products_bp = Blueprint(
    "products",
    __name__,
    url_prefix="/products"
)

from app.storage.storage import (
    validate_storefront_image,
    upload_storefront_image,
    get_storefront_image_url,
    delete_storefront_image,
)


# =========================================================
# HELPER FUNCTIONS
# =========================================================

def clean_text(value):
    """Safely clean optional text fields."""
    if value is None:
        return None

    value = str(value).strip()

    return value or None


def clean_required_text(value):
    """Safely clean required text fields."""
    return str(value or "").strip()


def company_id():
    """Return the currently selected company ID."""
    return g.current_company.id

def is_product_company_wide_view(company):
    """Check whether the user is authorized to view company-wide products."""

    return (
        session.get("active_view") == "company"
        and current_user.has_permission(
            "view_company",
            company=company
        )
    )

def valid_product_classification(value):
    """Validate supported product classifications."""
    return value in {
        "standard",
        "raw_material",
        "finished_good",
        "service"
    }


def product_has_production_history(product):
    """
    Prevent changing classification when a product
    is already referenced by recipes or production batches.
    """

    return any([
        ProductRecipe.query.filter_by(
            finished_product_id=product.id
        ).first(),

        RecipeItem.query.filter_by(
            material_product_id=product.id
        ).first(),

        ProductionBatch.query.filter_by(
            finished_product_id=product.id
        ).first(),

        ProductionBatchItem.query.filter_by(
            material_product_id=product.id
        ).first()
    ])


# =========================================================
# CATEGORIES
# =========================================================

@products_bp.route("/categories")
@login_required
@company_permission_required("view_categories")
def categories():

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    query = Category.query.filter_by(
        company_id=company_id()
    )

    if search:
        query = query.filter(
            Category.name.ilike(f"%{search}%")
        )

    categories = query.order_by(
        Category.name.asc()
    ).all()

    return render_template(
        "products/categories.html",
        categories=categories,
        search=search
    )


@products_bp.route(
    "/categories/new",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_categories")
def new_category():

    form = CategoryForm()

    if form.validate_on_submit():

        name = clean_required_text(form.name.data)

        existing = Category.query.filter_by(
            company_id=company_id(),
            name=name
        ).first()

        if existing:
            flash(
                "A category with this name already exists.",
                "warning"
            )

            return render_template(
                "products/category_form.html",
                form=form,
                title="New Category"
            )

        category = Category(
            company_id=company_id(),
            name=name,
            description=clean_text(form.description.data)
        )

        try:
            db.session.add(category)
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to create the category. Please try again.",
                "danger"
            )

            return render_template(
                "products/category_form.html",
                form=form,
                title="New Category"
            )

        flash(
            "Category created successfully.",
            "success"
        )

        return redirect(
            url_for("products.categories")
        )

    return render_template(
        "products/category_form.html",
        form=form,
        title="New Category"
    )


@products_bp.route(
    "/categories/<int:category_id>/edit",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_categories")
def edit_category(category_id):

    category = Category.query.filter_by(
        id=category_id,
        company_id=company_id()
    ).first_or_404()

    form = CategoryForm(obj=category)

    if form.validate_on_submit():

        name = clean_required_text(form.name.data)

        duplicate = Category.query.filter(
            Category.company_id == company_id(),
            Category.name == name,
            Category.id != category.id
        ).first()

        if duplicate:
            flash(
                "Another category already uses this name.",
                "warning"
            )

            return render_template(
                "products/category_form.html",
                form=form,
                title="Edit Category"
            )

        category.name = name
        category.description = clean_text(
            form.description.data
        )

        try:
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to update the category. Please try again.",
                "danger"
            )

            return render_template(
                "products/category_form.html",
                form=form,
                title="Edit Category"
            )

        flash(
            "Category updated successfully.",
            "success"
        )

        return redirect(
            url_for("products.categories")
        )

    return render_template(
        "products/category_form.html",
        form=form,
        title="Edit Category"
    )


@products_bp.route(
    "/categories/<int:category_id>/delete",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_categories")
def delete_category(category_id):

    category = Category.query.filter_by(
        id=category_id,
        company_id=company_id()
    ).first_or_404()

    if category.products:
        flash(
            "This category cannot be deleted because products are assigned to it.",
            "danger"
        )

        return redirect(
            url_for("products.categories")
        )

    try:
        db.session.delete(category)
        db.session.commit()

    except Exception:
        db.session.rollback()

        flash(
            "Unable to delete the category. Please try again.",
            "danger"
        )

        return redirect(
            url_for("products.categories")
        )

    flash(
        "Category deleted successfully.",
        "success"
    )

    return redirect(
        url_for("products.categories")
    )


# =========================================================
# PRODUCTS
# =========================================================


@products_bp.route("/")
@login_required
@company_permission_required("view_products")
def products():

    company = g.current_company

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    category_id = request.args.get(
        "category",
        type=int
    )

    company_wide_view = is_product_company_wide_view(company)

    query = Product.query.filter_by(
        company_id=company.id
    )

    # -------------------------------------------------
    # BRANCH VIEW
    # -------------------------------------------------

    if not company_wide_view:

        if not g.current_branch:

            # Never expose all company products simply because
            # a branch has not been selected.
            query = query.filter(Product.id == None)

        else:

            query = query.join(
                BranchStock,
                BranchStock.product_id == Product.id
            ).filter(
                BranchStock.branch_id == g.current_branch.id
            )

    # -------------------------------------------------
    # SEARCH
    # -------------------------------------------------

    if search:

        search_filter = db.or_(
            Product.name.ilike(f"%{search}%"),
            Product.sku.ilike(f"%{search}%"),
            Product.barcode.ilike(f"%{search}%")
        )

        if not company_wide_view and g.current_branch:

            search_filter = db.or_(
                search_filter,
                BranchStock.branch_sku.ilike(f"%{search}%"),
                BranchStock.branch_barcode.ilike(f"%{search}%")
            )

        elif company_wide_view:

            matching_stock = BranchStock.query.filter(
                BranchStock.product_id == Product.id,
                db.or_(
                    BranchStock.branch_sku.ilike(f"%{search}%"),
                    BranchStock.branch_barcode.ilike(f"%{search}%")
                )
            ).exists()

            search_filter = db.or_(
                search_filter,
                matching_stock
            )

        query = query.filter(search_filter)

    # -------------------------------------------------
    # CATEGORY FILTER
    # -------------------------------------------------

    if category_id:

        query = query.filter(
            Product.category_id == category_id
        )

    # -------------------------------------------------
    # FETCH PRODUCTS
    # -------------------------------------------------

    products = query.order_by(
        Product.name.asc()
    ).all()

    # -------------------------------------------------
    # PREPARE DISPLAY VALUES
    # -------------------------------------------------

    if not company_wide_view and g.current_branch:

        stocks = {
            stock.product_id: stock
            for stock in BranchStock.query.filter_by(
                branch_id=g.current_branch.id
            ).all()
        }

        for product in products:

            stock = stocks.get(product.id)

            product.display_sku = (
                stock.branch_sku
                if stock and stock.branch_sku
                else product.sku
            )

            product.display_barcode = (
                stock.branch_barcode
                if stock and stock.branch_barcode
                else product.barcode
            )

            product.display_purchase_price = (
                stock.branch_purchase_price
                if stock and stock.branch_purchase_price is not None
                else product.purchase_price
            )

            product.display_selling_price = (
                stock.branch_selling_price
                if stock and stock.branch_selling_price is not None
                else product.selling_price
            )

            product.display_quantity = (
                stock.quantity if stock else 0
            )

            product.display_minimum_stock = (
                stock.minimum_stock if stock else 0
            )

            product.display_branch_name = (
                g.current_branch.name
            )

    else:

        # -------------------------------------------------
        # COMPANY-WIDE STOCK AGGREGATION
        # -------------------------------------------------

        stock_records = BranchStock.query.join(
            Product,
            Product.id == BranchStock.product_id
        ).filter(
            Product.company_id == company.id
        ).all()

        stock_totals = {}

        for stock in stock_records:

            product_id = stock.product_id

            if product_id not in stock_totals:

                stock_totals[product_id] = {
                    "quantity": 0,
                    "minimum_stock": 0,
                    "branch_ids": set()
                }

            stock_totals[product_id]["quantity"] += (
                stock.quantity or 0
            )

            stock_totals[product_id]["minimum_stock"] += (
                stock.minimum_stock or 0
            )

            stock_totals[product_id]["branch_ids"].add(
                stock.branch_id
            )

        for product in products:

            totals = stock_totals.get(
                product.id,
                {
                    "quantity": 0,
                    "minimum_stock": 0,
                    "branch_ids": set()
                }
            )

            # Company-level product identifiers and default prices.
            product.display_sku = product.sku
            product.display_barcode = product.barcode

            product.display_purchase_price = product.purchase_price
            product.display_selling_price = product.selling_price

            # Aggregate stock from all company branches.
            product.display_quantity = totals["quantity"]

            product.display_minimum_stock = (
                totals["minimum_stock"]
            )

            # Products are company-wide records, not branch-owned.
            # Display the actual branches where each product has stock records.

            branch_names = [
                stock.branch.name
                for stock in stock_records
                if stock.product_id == product.id
                   and stock.branch
            ]

            product.display_branch_name = (
                ", ".join(sorted(set(branch_names)))
                if branch_names
                else "No branch stock"
            )

    # -------------------------------------------------
    # STOCK STATUS
    # -------------------------------------------------

    for product in products:

        product.display_is_low_stock = (
            product.display_quantity <= product.display_minimum_stock
        )

    # -------------------------------------------------
    # CATEGORIES
    # -------------------------------------------------

    categories = Category.query.filter_by(
        company_id=company.id
    ).order_by(
        Category.name.asc()
    ).all()

    # -------------------------------------------------
    # RENDER
    # -------------------------------------------------

    return render_template(
        "products/products.html",
        products=products,
        categories=categories,
        search=search,
        selected_category=category_id,
        company_wide_view=company_wide_view
    )


# =========================================================
# CREATE PRODUCT
# =========================================================

@products_bp.route(
    "/new",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_products")
def new_product():

    if not g.current_branch:

        flash(
            "Select a branch before creating a product.",
            "warning"
        )

        return redirect(
            url_for("products.products")
        )

    form = ProductForm()

    categories = Category.query.filter_by(
        company_id=company_id()
    ).order_by(
        Category.name.asc()
    ).all()

    form.category_id.choices = [
        (0, "No Category")
    ] + [
        (category.id, category.name)
        for category in categories
    ]

    if form.validate_on_submit():

        sku = clean_required_text(form.sku.data)
        barcode = clean_text(form.barcode.data)

        classification = (
            form.classification.data or "standard"
        )

        if not valid_product_classification(classification):

            flash(
                "Invalid product classification selected.",
                "danger"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="New Product"
            )

        existing_sku = BranchStock.query.filter_by(
            branch_id=g.current_branch.id,
            branch_sku=sku
        ).first()

        if existing_sku:

            flash(
                "A product with this SKU already exists in this branch.",
                "warning"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="New Product"
            )

        if barcode:

            existing_barcode = BranchStock.query.filter_by(
                branch_id=g.current_branch.id,
                branch_barcode=barcode
            ).first()

            if existing_barcode:

                flash(
                    "Another product already uses this barcode in this branch.",
                    "warning"
                )

                return render_template(
                    "products/product_form.html",
                    form=form,
                    title="New Product"
                )

        category_id = (
            form.category_id.data
            if form.category_id.data != 0
            else None
        )

        if category_id:

            category = Category.query.filter_by(
                id=category_id,
                company_id=company_id()
            ).first()

            if not category:

                flash(
                    "Invalid category selected.",
                    "danger"
                )

                return render_template(
                    "products/product_form.html",
                    form=form,
                    title="New Product"
                )

        opening_stock = form.quantity.data or 0

        if opening_stock < 0:

            flash(
                "Opening stock cannot be negative.",
                "warning"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="New Product"
            )

        product = Product(
            company_id=company_id(),
            category_id=category_id,

            classification=classification,

            name=clean_required_text(
                form.name.data
            ),

            sku=sku,
            barcode=barcode,

            description=clean_text(
                form.description.data
            ),

            unit=clean_required_text(
                form.unit.data
            ),

            purchase_price=form.purchase_price.data or 0,
            selling_price=form.selling_price.data or 0,

            quantity=0,
            reserved_quantity=0,
            minimum_stock=0,

            is_active=True
        )

        try:

            db.session.add(product)
            db.session.flush()

            branch_stock = BranchStock(
                branch_id=g.current_branch.id,
                product_id=product.id,

                branch_sku=sku,
                branch_barcode=barcode,

                branch_purchase_price=(
                    form.purchase_price.data or 0
                ),

                branch_selling_price=(
                    form.selling_price.data or 0
                ),

                quantity=opening_stock,
                reserved_quantity=0,

                minimum_stock=(
                    form.minimum_stock.data or 0
                )
            )

            db.session.add(branch_stock)

            if opening_stock > 0:

                transaction = InventoryTransaction(
                    company_id=company_id(),
                    branch_id=g.current_branch.id,
                    product_id=product.id,

                    transaction_type="Opening Stock",
                    quantity=opening_stock,

                    reference_type="Product",
                    reference_id=product.id,

                    notes="Opening stock when product was created.",

                    created_by=current_user.id
                )

                db.session.add(transaction)

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "Unable to create the product. Please try again.",
                "danger"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="New Product"
            )

        flash(
            "Product created and assigned to this branch successfully.",
            "success"
        )

        return redirect(
            url_for("products.products")
        )

    return render_template(
        "products/product_form.html",
        form=form,
        title="New Product"
    )


# =========================================================
# ASSIGN EXISTING PRODUCT TO BRANCH
# =========================================================

@products_bp.route(
    "/assign-existing",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_products")
def assign_existing_product():

    if not g.current_branch:

        flash(
            "Select a branch before assigning an existing product.",
            "warning"
        )

        return redirect(
            url_for("products.products")
        )

    form = AssignProductToBranchForm()

    company_products = Product.query.filter_by(
        company_id=company_id(),
        is_active=True
    ).order_by(
        Product.name.asc()
    ).all()

    assigned_product_ids = {
        row[0]
        for row in db.session.query(
            BranchStock.product_id
        ).filter_by(
            branch_id=g.current_branch.id
        ).all()
    }

    available_products = [
        product
        for product in company_products
        if product.id not in assigned_product_ids
    ]

    form.product_id.choices = [
        (0, "Select a product")
    ] + [
        (product.id, product.name)
        for product in available_products
    ]

    if form.validate_on_submit():

        product = Product.query.filter_by(
            id=form.product_id.data,
            company_id=company_id(),
            is_active=True
        ).first()

        if not product:

            flash(
                "Please select a valid company product.",
                "danger"
            )

            return redirect(
                url_for("products.assign_existing_product")
            )

        existing_assignment = BranchStock.query.filter_by(
            branch_id=g.current_branch.id,
            product_id=product.id
        ).first()

        if existing_assignment:

            flash(
                "This product is already assigned to this branch.",
                "warning"
            )

            return redirect(
                url_for("products.products")
            )

        sku = clean_required_text(form.sku.data)
        barcode = clean_text(form.barcode.data)

        duplicate_sku = BranchStock.query.filter_by(
            branch_id=g.current_branch.id,
            branch_sku=sku
        ).first()

        if duplicate_sku:

            flash(
                "Another product already uses this SKU in this branch.",
                "warning"
            )

            return render_template(
                "products/assign_product.html",
                form=form,
                title="Assign Existing Product",
                available_products=available_products
            )

        if barcode:

            duplicate_barcode = BranchStock.query.filter_by(
                branch_id=g.current_branch.id,
                branch_barcode=barcode
            ).first()

            if duplicate_barcode:

                flash(
                    "Another product already uses this barcode in this branch.",
                    "warning"
                )

                return render_template(
                    "products/assign_product.html",
                    form=form,
                    title="Assign Existing Product",
                    available_products=available_products
                )

        opening_stock = form.quantity.data or 0

        if opening_stock < 0:

            flash(
                "Opening stock cannot be negative.",
                "warning"
            )

            return render_template(
                "products/assign_product.html",
                form=form,
                title="Assign Existing Product",
                available_products=available_products
            )

        try:

            branch_stock = BranchStock(
                branch_id=g.current_branch.id,
                product_id=product.id,

                branch_sku=sku,
                branch_barcode=barcode,

                branch_purchase_price=(
                    form.purchase_price.data or 0
                ),

                branch_selling_price=(
                    form.selling_price.data or 0
                ),

                quantity=opening_stock,
                reserved_quantity=0,

                minimum_stock=(
                    form.minimum_stock.data or 0
                )
            )

            db.session.add(branch_stock)
            db.session.flush()

            if opening_stock > 0:

                transaction = InventoryTransaction(
                    company_id=company_id(),
                    branch_id=g.current_branch.id,
                    product_id=product.id,

                    transaction_type="Opening Stock",
                    quantity=opening_stock,

                    reference_type="Product Assignment",
                    reference_id=branch_stock.id,

                    notes=(
                        "Opening stock when existing product "
                        "was assigned to this branch."
                    ),

                    created_by=current_user.id
                )

                db.session.add(transaction)

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "Unable to assign this product. Please try again.",
                "danger"
            )

            return render_template(
                "products/assign_product.html",
                form=form,
                title="Assign Existing Product",
                available_products=available_products
            )

        flash(
            f"{product.name} assigned to {g.current_branch.name} successfully.",
            "success"
        )

        return redirect(
            url_for("products.products")
        )

    return render_template(
        "products/assign_product.html",
        form=form,
        title="Assign Existing Product",
        available_products=available_products
    )


# =========================================================
# EDIT PRODUCT
# =========================================================

@products_bp.route(
    "/<int:product_id>/edit",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_products")
def edit_product(product_id):

    product = Product.query.filter_by(
        id=product_id,
        company_id=company_id()
    ).first_or_404()

    if not g.current_branch:

        flash(
            "Select a branch before editing a product.",
            "warning"
        )

        return redirect(
            url_for("products.products")
        )

    branch_stock = BranchStock.query.filter_by(
        branch_id=g.current_branch.id,
        product_id=product.id
    ).first_or_404()

    form = ProductForm()

    categories = Category.query.filter_by(
        company_id=company_id()
    ).order_by(
        Category.name.asc()
    ).all()

    form.category_id.choices = [
        (0, "No Category")
    ] + [
        (category.id, category.name)
        for category in categories
    ]

    # -----------------------------------------------------
    # GET: LOAD SHARED AND BRANCH-SPECIFIC VALUES
    # -----------------------------------------------------

    if request.method == "GET":

        form.name.data = product.name

        form.classification.data = (
            product.classification or "standard"
        )

        form.category_id.data = (
            product.category_id
            if product.category_id
            else 0
        )

        form.sku.data = (
            branch_stock.branch_sku
            or product.sku
        )

        form.barcode.data = (
            branch_stock.branch_barcode
            or product.barcode
        )

        form.description.data = product.description
        form.unit.data = product.unit

        form.purchase_price.data = (
            branch_stock.branch_purchase_price
            if branch_stock.branch_purchase_price is not None
            else product.purchase_price
        )

        form.selling_price.data = (
            branch_stock.branch_selling_price
            if branch_stock.branch_selling_price is not None
            else product.selling_price
        )

        form.quantity.data = branch_stock.quantity
        form.minimum_stock.data = branch_stock.minimum_stock

    # -----------------------------------------------------
    # POST: VALIDATE AND SAVE CHANGES
    # -----------------------------------------------------

    if form.validate_on_submit():

        sku = clean_required_text(form.sku.data)
        barcode = clean_text(form.barcode.data)

        new_classification = (
            form.classification.data or "standard"
        )

        if not valid_product_classification(new_classification):

            flash(
                "Invalid product classification selected.",
                "danger"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="Edit Product"
            )

        # -------------------------------------------------
        # CHECK CLASSIFICATION CHANGE
        # -------------------------------------------------

        current_classification = (
            product.classification or "standard"
        )

        if new_classification != current_classification:

            if product_has_production_history(product):

                flash(
                    "This product cannot be reclassified because it is already referenced by a recipe or production record.",
                    "warning"
                )

                return render_template(
                    "products/product_form.html",
                    form=form,
                    title="Edit Product"
                )

        # -------------------------------------------------
        # CHECK SKU UNIQUENESS
        # -------------------------------------------------

        duplicate_sku = BranchStock.query.filter(
            BranchStock.branch_id == g.current_branch.id,
            BranchStock.branch_sku == sku,
            BranchStock.product_id != product.id
        ).first()

        if duplicate_sku:

            flash(
                "Another product already uses this SKU in this branch.",
                "warning"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="Edit Product"
            )

        # -------------------------------------------------
        # CHECK BARCODE UNIQUENESS
        # -------------------------------------------------

        if barcode:

            duplicate_barcode = BranchStock.query.filter(
                BranchStock.branch_id == g.current_branch.id,
                BranchStock.branch_barcode == barcode,
                BranchStock.product_id != product.id
            ).first()

            if duplicate_barcode:

                flash(
                    "Another product already uses this barcode in this branch.",
                    "warning"
                )

                return render_template(
                    "products/product_form.html",
                    form=form,
                    title="Edit Product"
                )

        # -------------------------------------------------
        # VALIDATE CATEGORY OWNERSHIP
        # -------------------------------------------------

        category_id = form.category_id.data

        if category_id and category_id != 0:

            category = Category.query.filter_by(
                id=category_id,
                company_id=company_id()
            ).first()

            if not category:

                flash(
                    "Invalid category selected.",
                    "danger"
                )

                return render_template(
                    "products/product_form.html",
                    form=form,
                    title="Edit Product"
                )

        # -------------------------------------------------
        # UPDATE SHARED COMPANY PRODUCT INFORMATION
        # -------------------------------------------------

        product.category_id = (
            category_id
            if category_id != 0
            else None
        )

        product.classification = new_classification

        product.name = clean_required_text(
            form.name.data
        )

        product.description = clean_text(
            form.description.data
        )

        product.unit = clean_required_text(
            form.unit.data
        )

        # -------------------------------------------------
        # UPDATE SELECTED BRANCH INFORMATION ONLY
        # -------------------------------------------------

        branch_stock.branch_sku = sku
        branch_stock.branch_barcode = barcode

        branch_stock.branch_purchase_price = (
            form.purchase_price.data or 0
        )

        branch_stock.branch_selling_price = (
            form.selling_price.data or 0
        )

        branch_stock.minimum_stock = (
            form.minimum_stock.data or 0
        )

        # Do not update branch_stock.quantity here.
        # Stock must be changed through inventory operations.

        try:

            db.session.commit()

        except Exception:

            db.session.rollback()

            flash(
                "Unable to update the product. Please try again.",
                "danger"
            )

            return render_template(
                "products/product_form.html",
                form=form,
                title="Edit Product"
            )

        flash(
            "Product updated successfully for this branch.",
            "success"
        )

        return redirect(
            url_for("products.products")
        )

    return render_template(
        "products/product_form.html",
        form=form,
        title="Edit Product"
    )


# =========================================================
# DELETE PRODUCT
# =========================================================

@products_bp.route(
    "/<int:product_id>/delete",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_products")
def delete_product(product_id):

    product = Product.query.filter_by(
        id=product_id,
        company_id=company_id()
    ).first_or_404()

    if product.inventory_transactions:

        flash(
            "This product cannot be deleted because it has inventory history.",
            "danger"
        )

        return redirect(
            url_for("products.products")
        )

    try:

        db.session.delete(product)
        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "Unable to delete the product. Please try again.",
            "danger"
        )

        return redirect(
            url_for("products.products")
        )

    flash(
        "Product deleted successfully.",
        "success"
    )

    return redirect(
        url_for("products.products")
    )

# =========================================================
# PRODUCT IMAGE MANAGEMENT
# =========================================================

MAX_PRODUCT_IMAGES_PER_UPLOAD = 10


def get_company_product_or_404(product_id):
    """Retrieve a product belonging to the active company."""

    return Product.query.filter_by(
        id=product_id,
        company_id=company_id()
    ).first_or_404()


def get_company_product_image_or_404(product, image_id):
    """Retrieve an image belonging to the specified company product."""

    return ProductImage.query.filter_by(
        id=image_id,
        product_id=product.id,
        company_id=company_id()
    ).first_or_404()


def get_product_image_storage_prefix(product):
    """Return the permitted Supabase directory for this product."""

    return (
        f"companies/company_{company_id()}/"
        f"products/product_{product.id}/"
    )


def product_image_path_belongs_to_product(product, image_path):
    """Prevent deleting or replacing another company's storage objects."""

    return (
        isinstance(image_path, str)
        and image_path.startswith(
            get_product_image_storage_prefix(product)
        )
        and ".." not in image_path
        and not image_path.startswith("/")
    )


def attach_product_image_urls(product_images):
    """Attach public URLs for displaying product images."""

    for image in product_images:
        image.display_url = get_storefront_image_url(
            image.image_path
        )


@products_bp.route(
    "/<int:product_id>/images",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_products")
def manage_product_images(product_id):

    product = get_company_product_or_404(product_id)

    if request.method == "POST":

        uploaded_files = [
            file
            for file in request.files.getlist("images")
            if file and file.filename
        ]

        if not uploaded_files:

            flash(
                "Please select at least one image to upload.",
                "warning"
            )

            return redirect(
                url_for(
                    "products.manage_product_images",
                    product_id=product.id
                )
            )

        if len(uploaded_files) > MAX_PRODUCT_IMAGES_PER_UPLOAD:

            flash(
                f"You can upload a maximum of "
                f"{MAX_PRODUCT_IMAGES_PER_UPLOAD} images at once.",
                "warning"
            )

            return redirect(
                url_for(
                    "products.manage_product_images",
                    product_id=product.id
                )
            )

        # Validate all selected images before uploading any.
        validated_images = []

        try:

            for file in uploaded_files:

                image_bytes, extension, content_type = (
                    validate_storefront_image(file)
                )

                validated_images.append({
                    "image_bytes": image_bytes,
                    "extension": extension,
                    "content_type": content_type
                })

        except ValueError as error:

            flash(str(error), "danger")

            return redirect(
                url_for(
                    "products.manage_product_images",
                    product_id=product.id
                )
            )

        existing_images = ProductImage.query.filter_by(
            company_id=company_id(),
            product_id=product.id
        ).order_by(
            ProductImage.display_order.asc()
        ).all()

        next_order = max(
            [image.display_order or 0 for image in existing_images],
            default=-1
        ) + 1

        make_first_primary = not any(
            image.is_primary for image in existing_images
        )

        uploaded_paths = []

        try:

            for index, image_data in enumerate(validated_images):

                object_path = upload_storefront_image(
                    image_bytes=image_data["image_bytes"],
                    company_id=company_id(),
                    image_type="product",
                    extension=image_data["extension"],
                    content_type=image_data["content_type"],
                    product_id=product.id
                )

                uploaded_paths.append(object_path)

                product_image = ProductImage(
                    company_id=company_id(),
                    product_id=product.id,
                    image_path=object_path,
                    alt_text=clean_text(
                        request.form.get("alt_text")
                    ),
                    is_primary=(
                        make_first_primary and index == 0
                    ),
                    display_order=next_order + index
                )

                db.session.add(product_image)

            db.session.commit()

        except Exception:

            db.session.rollback()

            # Remove newly uploaded files if database saving fails.
            for object_path in uploaded_paths:

                try:
                    delete_storefront_image(object_path)

                except Exception:
                    pass

            flash(
                "Unable to upload product images. Please try again.",
                "danger"
            )

            return redirect(
                url_for(
                    "products.manage_product_images",
                    product_id=product.id
                )
            )

        flash(
            "Product images uploaded successfully.",
            "success"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    product_images = ProductImage.query.filter_by(
        company_id=company_id(),
        product_id=product.id
    ).order_by(
        ProductImage.display_order.asc(),
        ProductImage.id.asc()
    ).all()

    attach_product_image_urls(product_images)

    return render_template(
        "products/product_images.html",
        product=product,
        product_images=product_images
    )


# =========================================================
# SET PRIMARY PRODUCT IMAGE
# =========================================================

@products_bp.route(
    "/<int:product_id>/images/<int:image_id>/primary",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_products")
def set_primary_product_image(product_id, image_id):

    product = get_company_product_or_404(product_id)

    image = get_company_product_image_or_404(
        product,
        image_id
    )

    images = ProductImage.query.filter_by(
        company_id=company_id(),
        product_id=product.id
    ).all()

    try:

        for product_image in images:

            product_image.is_primary = (
                product_image.id == image.id
            )

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "Unable to change the primary product image.",
            "danger"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    flash(
        "Primary product image updated successfully.",
        "success"
    )

    return redirect(
        url_for(
            "products.manage_product_images",
            product_id=product.id
        )
    )


# =========================================================
# REPLACE PRODUCT IMAGE
# =========================================================

@products_bp.route(
    "/<int:product_id>/images/<int:image_id>/replace",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_products")
def replace_product_image(product_id, image_id):

    product = get_company_product_or_404(product_id)

    image = get_company_product_image_or_404(
        product,
        image_id
    )

    replacement_file = request.files.get("image")

    if not replacement_file or not replacement_file.filename:

        flash(
            "Please select a replacement image.",
            "warning"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    old_object_path = image.image_path

    if not product_image_path_belongs_to_product(
        product,
        old_object_path
    ):

        flash(
            "The existing image has an invalid storage path. "
            "Please contact support.",
            "danger"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    try:

        image_bytes, extension, content_type = (
            validate_storefront_image(replacement_file)
        )

    except ValueError as error:

        flash(str(error), "danger")

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    new_object_path = None

    try:

        new_object_path = upload_storefront_image(
            image_bytes=image_bytes,
            company_id=company_id(),
            image_type="product",
            extension=extension,
            content_type=content_type,
            product_id=product.id
        )

        image.image_path = new_object_path

        if "alt_text" in request.form:
            image.alt_text = clean_text(
                request.form.get("alt_text")
            )

        db.session.commit()

    except Exception:

        db.session.rollback()

        if new_object_path:

            try:
                delete_storefront_image(new_object_path)

            except Exception:
                pass

        flash(
            "Unable to replace the product image. Please try again.",
            "danger"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    # Delete the old image only after the database update succeeds.
    try:

        delete_storefront_image(old_object_path)

    except Exception:

        # The new image is already saved. Keep the old object
        # rather than undoing a successful replacement.
        pass

    flash(
        "Product image replaced successfully.",
        "success"
    )

    return redirect(
        url_for(
            "products.manage_product_images",
            product_id=product.id
        )
    )


# =========================================================
# DELETE PRODUCT IMAGE
# =========================================================

@products_bp.route(
    "/<int:product_id>/images/<int:image_id>/delete",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_products")
def delete_product_image(product_id, image_id):

    product = get_company_product_or_404(product_id)

    image = get_company_product_image_or_404(
        product,
        image_id
    )

    object_path = image.image_path

    if not product_image_path_belongs_to_product(
        product,
        object_path
    ):

        flash(
            "The image has an invalid storage path. "
            "Please contact support.",
            "danger"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    was_primary = image.is_primary

    try:

        db.session.delete(image)
        db.session.flush()

        if was_primary:

            next_image = ProductImage.query.filter_by(
                company_id=company_id(),
                product_id=product.id
            ).order_by(
                ProductImage.display_order.asc(),
                ProductImage.id.asc()
            ).first()

            if next_image:
                next_image.is_primary = True

        db.session.commit()

    except Exception:

        db.session.rollback()

        flash(
            "Unable to delete the product image. Please try again.",
            "danger"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    # Remove the Supabase object after the database deletion succeeds.
    try:

        delete_storefront_image(object_path)

    except Exception:

        flash(
            "The image record was deleted, but its storage file "
            "could not be removed. Please contact support.",
            "warning"
        )

        return redirect(
            url_for(
                "products.manage_product_images",
                product_id=product.id
            )
        )

    flash(
        "Product image deleted successfully.",
        "success"
    )

    return redirect(
        url_for(
            "products.manage_product_images",
            product_id=product.id
        )
    )

# =========================================================
# CUSTOMERS
# =========================================================

@products_bp.route("/customers")
@login_required
@company_permission_required("view_customers")
def customers():

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    query = Customer.query.filter_by(
        company_id=company_id()
    )

    if search:
        query = query.filter(
            db.or_(
                Customer.name.ilike(f"%{search}%"),
                Customer.email.ilike(f"%{search}%"),
                Customer.phone.ilike(f"%{search}%")
            )
        )

    customers = query.order_by(
        Customer.name.asc()
    ).all()

    return render_template(
        "products/customers.html",
        customers=customers,
        search=search
    )


@products_bp.route(
    "/customers/new",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_customers")
def new_customer():

    form = CustomerForm()

    if form.validate_on_submit():

        customer = Customer(
            company_id=company_id(),

            name=clean_required_text(
                form.name.data
            ),

            email=(
                form.email.data.lower().strip()
                if form.email.data
                else None
            ),

            phone=clean_text(
                form.phone.data
            ),

            address=clean_text(
                form.address.data
            ),

            opening_balance=(
                form.opening_balance.data or 0
            ),

            credit_limit=(
                form.credit_limit.data or 0
            ),

            notes=clean_text(
                form.notes.data
            )
        )

        try:
            db.session.add(customer)
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to create the customer. Please try again.",
                "danger"
            )

            return render_template(
                "products/customer_form.html",
                form=form,
                title="New Customer"
            )

        flash(
            "Customer created successfully.",
            "success"
        )

        return redirect(
            url_for("products.customers")
        )

    return render_template(
        "products/customer_form.html",
        form=form,
        title="New Customer"
    )


@products_bp.route(
    "/customers/<int:customer_id>/edit",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_customers")
def edit_customer(customer_id):

    customer = Customer.query.filter_by(
        id=customer_id,
        company_id=company_id()
    ).first_or_404()

    form = CustomerForm(obj=customer)

    if form.validate_on_submit():

        customer.name = clean_required_text(
            form.name.data
        )

        customer.email = (
            form.email.data.lower().strip()
            if form.email.data
            else None
        )

        customer.phone = clean_text(
            form.phone.data
        )

        customer.address = clean_text(
            form.address.data
        )

        customer.opening_balance = (
            form.opening_balance.data or 0
        )

        customer.credit_limit = (
            form.credit_limit.data or 0
        )

        customer.notes = clean_text(
            form.notes.data
        )

        try:
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to update the customer. Please try again.",
                "danger"
            )

            return render_template(
                "products/customer_form.html",
                form=form,
                title="Edit Customer"
            )

        flash(
            "Customer updated successfully.",
            "success"
        )

        return redirect(
            url_for("products.customers")
        )

    return render_template(
        "products/customer_form.html",
        form=form,
        title="Edit Customer"
    )


@products_bp.route(
    "/customers/<int:customer_id>/delete",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_customers")
def delete_customer(customer_id):

    customer = Customer.query.filter_by(
        id=customer_id,
        company_id=company_id()
    ).first_or_404()

    try:
        db.session.delete(customer)
        db.session.commit()

    except Exception:
        db.session.rollback()

        flash(
            "Unable to delete the customer. Please try again.",
            "danger"
        )

        return redirect(
            url_for("products.customers")
        )

    flash(
        "Customer deleted successfully.",
        "success"
    )

    return redirect(
        url_for("products.customers")
    )


# =========================================================
# SUPPLIERS
# =========================================================

@products_bp.route("/suppliers")
@login_required
@company_permission_required("view_suppliers")
def suppliers():

    search = request.args.get(
        "search",
        "",
        type=str
    ).strip()

    query = Supplier.query.filter_by(
        company_id=company_id()
    )

    if search:
        query = query.filter(
            db.or_(
                Supplier.name.ilike(f"%{search}%"),
                Supplier.email.ilike(f"%{search}%"),
                Supplier.phone.ilike(f"%{search}%")
            )
        )

    suppliers = query.order_by(
        Supplier.name.asc()
    ).all()

    return render_template(
        "products/suppliers.html",
        suppliers=suppliers,
        search=search
    )


@products_bp.route(
    "/suppliers/new",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_suppliers")
def new_supplier():

    form = SupplierForm()

    if form.validate_on_submit():

        supplier = Supplier(
            company_id=company_id(),

            name=clean_required_text(
                form.name.data
            ),

            email=(
                form.email.data.lower().strip()
                if form.email.data
                else None
            ),

            phone=clean_text(
                form.phone.data
            ),

            address=clean_text(
                form.address.data
            ),

            opening_balance=(
                form.opening_balance.data or 0
            ),

            notes=clean_text(
                form.notes.data
            )
        )

        try:
            db.session.add(supplier)
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to create the supplier. Please try again.",
                "danger"
            )

            return render_template(
                "products/supplier_form.html",
                form=form,
                title="New Supplier"
            )

        flash(
            "Supplier created successfully.",
            "success"
        )

        return redirect(
            url_for("products.suppliers")
        )

    return render_template(
        "products/supplier_form.html",
        form=form,
        title="New Supplier"
    )


@products_bp.route(
    "/suppliers/<int:supplier_id>/edit",
    methods=["GET", "POST"]
)
@login_required
@company_permission_required("manage_suppliers")
def edit_supplier(supplier_id):

    supplier = Supplier.query.filter_by(
        id=supplier_id,
        company_id=company_id()
    ).first_or_404()

    form = SupplierForm(obj=supplier)

    if form.validate_on_submit():

        supplier.name = clean_required_text(
            form.name.data
        )

        supplier.email = (
            form.email.data.lower().strip()
            if form.email.data
            else None
        )

        supplier.phone = clean_text(
            form.phone.data
        )

        supplier.address = clean_text(
            form.address.data
        )

        supplier.opening_balance = (
            form.opening_balance.data or 0
        )

        supplier.notes = clean_text(
            form.notes.data
        )

        try:
            db.session.commit()

        except Exception:
            db.session.rollback()

            flash(
                "Unable to update the supplier. Please try again.",
                "danger"
            )

            return render_template(
                "products/supplier_form.html",
                form=form,
                title="Edit Supplier"
            )

        flash(
            "Supplier updated successfully.",
            "success"
        )

        return redirect(
            url_for("products.suppliers")
        )

    return render_template(
        "products/supplier_form.html",
        form=form,
        title="Edit Supplier"
    )


@products_bp.route(
    "/suppliers/<int:supplier_id>/delete",
    methods=["POST"]
)
@login_required
@company_permission_required("manage_suppliers")
def delete_supplier(supplier_id):

    supplier = Supplier.query.filter_by(
        id=supplier_id,
        company_id=company_id()
    ).first_or_404()

    try:
        db.session.delete(supplier)
        db.session.commit()

    except Exception:
        db.session.rollback()

        flash(
            "Unable to delete the supplier. Please try again.",
            "danger"
        )

        return redirect(
            url_for("products.suppliers")
        )

    flash(
        "Supplier deleted successfully.",
        "success"
    )

    return redirect(
        url_for("products.suppliers")
    )