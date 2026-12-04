
from functools import wraps
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, date, time, timezone
from secrets import token_hex
from collections import defaultdict

from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    g,
    abort,
    request,
    session,
    current_app,
)

from flask_login import login_required, current_user

from app.extensions import db

from app.models import (
    Product,
    BranchStock,
    ProductRecipe,
    RecipeItem,
    ProductionBatch,
    ProductionBatchItem,
    InventoryTransaction,
)

from app.production import production_bp
from app.company_admin.decorators import company_permission_required


# =========================================================
# CONSTANTS
# =========================================================

ZERO = Decimal("0")
MONEY_PLACES = Decimal("0.01")
COST_PLACES = Decimal("0.0001")
QUANTITY_PLACES = Decimal("0.001")


# =========================================================
# DECIMAL HELPERS
# =========================================================

def decimal_value(value, default=ZERO):
    try:
        result = Decimal(str(value))

        if not result.is_finite():
            return default

        return result

    except (
        InvalidOperation,
        TypeError,
        ValueError,
        AttributeError,
    ):
        return default


def money_value(value):
    return decimal_value(value).quantize(
        MONEY_PLACES,
        rounding=ROUND_HALF_UP,
    )


def cost_value(value):
    return decimal_value(value).quantize(
        COST_PLACES,
        rounding=ROUND_HALF_UP,
    )


def quantity_value(value):
    return decimal_value(value).quantize(
        QUANTITY_PLACES,
        rounding=ROUND_HALF_UP,
    )


def parse_positive_decimal(value):
    try:
        number = Decimal(str(value).strip())

        if not number.is_finite() or number <= ZERO:
            return None

        return number

    except (
        InvalidOperation,
        TypeError,
        ValueError,
        AttributeError,
    ):
        return None


# =========================================================
# PRODUCTION MODULE ACCESS CONTROL
# =========================================================

def production_module_required(permission):

    def decorator(view_function):

        @wraps(view_function)
        @login_required
        @company_permission_required(permission)
        def wrapped(*args, **kwargs):

            company = g.current_company

            if not company:
                abort(403)

            if not company.production_enabled:
                flash(
                    "Production & Recipes is not enabled for this company.",
                    "warning",
                )
                abort(403)

            return view_function(*args, **kwargs)

        return wrapped

    return decorator


# =========================================================
# COMPANY AND BRANCH HELPERS
# =========================================================

def get_production_company():

    company = g.current_company

    if not company:
        abort(403)

    return company


def get_production_branch():

    """
    Production operations must be performed inside
    a selected, active branch.

    Company-wide view is read-only for production operations.
    """

    company = get_production_company()

    if session.get("active_view") == "company":
        flash(
            "Switch to a specific branch before accessing "
            "Production & Recipes.",
            "warning",
        )
        return None

    branch = g.current_branch

    if not branch:
        flash(
            "Select a branch before accessing Production.",
            "warning",
        )
        return None

    if branch.company_id != company.id:
        abort(403)

    if not branch.is_active:
        flash(
            "The selected branch is inactive.",
            "warning",
        )
        return None

    return branch


def get_branch_product_stock(branch_id, product_id):

    return BranchStock.query.filter_by(
        branch_id=branch_id,
        product_id=product_id,
    ).first()


def get_branch_unit_cost(stock, product=None):

    """
    Use the branch-specific purchase cost.

    Product purchase price is only a fallback when the
    branch has no recorded purchase price.
    """

    if stock and stock.branch_purchase_price is not None:
        return decimal_value(stock.branch_purchase_price)

    if product:
        return decimal_value(product.purchase_price)

    return ZERO


def generate_batch_number(company_id):

    for _ in range(10):

        number = (
            f"PRD-{datetime.now(timezone.utc):%Y%m%d}-"
            f"{token_hex(4).upper()}"
        )

        exists = ProductionBatch.query.filter_by(
            company_id=company_id,
            batch_number=number,
        ).first()

        if not exists:
            return number

    raise RuntimeError(
        "Unable to generate a unique production batch number."
    )


def parse_production_date(value):

    if not value:
        return datetime.now(timezone.utc)

    try:
        parsed_date = date.fromisoformat(value)

        return datetime.combine(
            parsed_date,
            time.min,
            tzinfo=timezone.utc,
        )

    except (TypeError, ValueError):
        return None


def get_batch_or_404(batch_id, company_id, branch_id):

    batch = ProductionBatch.query.filter_by(
        id=batch_id,
        company_id=company_id,
        branch_id=branch_id,
    ).first()

    if not batch:
        abort(404)

    return batch


# =========================================================
# PRODUCT HELPERS
# =========================================================

def get_finished_products(company_id, branch_id):

    return (
        Product.query
        .join(
            BranchStock,
            BranchStock.product_id == Product.id,
        )
        .filter(
            Product.company_id == company_id,
            Product.classification == "finished_good",
            Product.is_active.is_(True),
            BranchStock.branch_id == branch_id,
        )
        .order_by(Product.name.asc())
        .all()
    )


def get_raw_materials(company_id, branch_id):

    return (
        Product.query
        .join(
            BranchStock,
            BranchStock.product_id == Product.id,
        )
        .filter(
            Product.company_id == company_id,
            Product.classification == "raw_material",
            Product.is_active.is_(True),
            BranchStock.branch_id == branch_id,
        )
        .order_by(Product.name.asc())
        .all()
    )


# =========================================================
# RECIPE HELPERS
# =========================================================

def calculate_recipe_cost(recipe_items, branch_id):

    total_cost = ZERO

    for item in recipe_items:

        stock = get_branch_product_stock(
            branch_id,
            item.material_product_id,
        )

        if not stock:
            continue

        unit_cost = get_branch_unit_cost(
            stock,
            item.material_product,
        )

        total_cost += (
            decimal_value(item.quantity) * unit_cost
        )

    return money_value(total_cost)


def get_recipe_or_404(recipe_id, company_id, branch_id):

    recipe = ProductRecipe.query.filter_by(
        id=recipe_id,
        company_id=company_id,
        branch_id=branch_id,
    ).first()

    if not recipe:
        abort(404)

    return recipe


def validate_recipe_items(
    company_id,
    branch_id,
    material_ids,
    quantities,
    finished_product=None,
):

    errors = []
    validated_items = []
    seen_materials = set()

    if not material_ids:
        errors.append("Add at least one raw material.")

    if len(material_ids) != len(quantities):
        errors.append("Invalid ingredient information.")

    for material_id_raw, quantity_raw in zip(
        material_ids,
        quantities,
    ):

        try:
            material_id = int(material_id_raw)

        except (TypeError, ValueError):
            errors.append("Invalid raw material selected.")
            continue

        quantity = parse_positive_decimal(quantity_raw)

        if not quantity:
            errors.append(
                "Every ingredient must have a valid "
                "quantity greater than zero."
            )
            continue

        if material_id in seen_materials:
            errors.append(
                "The same raw material cannot be added twice."
            )
            continue

        seen_materials.add(material_id)

        material = Product.query.filter_by(
            id=material_id,
            company_id=company_id,
            classification="raw_material",
            is_active=True,
        ).first()

        if not material:
            errors.append(
                "One of the selected raw materials is invalid."
            )
            continue

        if finished_product and material.id == finished_product.id:
            errors.append(
                "A finished product cannot be its own ingredient."
            )
            continue

        stock = get_branch_product_stock(
            branch_id,
            material.id,
        )

        if not stock:
            errors.append(
                f"{material.name} is not assigned "
                "to the selected branch."
            )
            continue

        validated_items.append((material, quantity))

    return validated_items, errors


def get_recipe_form_context(company, branch, recipe=None):

    return {
        "company": company,
        "branch": branch,
        "recipe": recipe,
        "finished_products": get_finished_products(
            company.id,
            branch.id,
        ),
        "raw_materials": get_raw_materials(
            company.id,
            branch.id,
        ),
    }


# =========================================================
# PRODUCTION BATCH HELPERS
# =========================================================

def calculate_required_materials(recipe, output_quantity):

    """
    Scale recipe ingredient quantities according to
    the planned production output.
    """

    recipe_output = decimal_value(recipe.output_quantity)

    if recipe_output <= ZERO:
        raise ValueError("Recipe output quantity is invalid.")

    multiplier = (
        decimal_value(output_quantity) / recipe_output
    )

    required_materials = []

    for recipe_item in recipe.items:

        required_quantity = quantity_value(
            decimal_value(recipe_item.quantity) * multiplier
        )

        if required_quantity <= ZERO:
            raise ValueError(
                f"The calculated quantity for "
                f"{recipe_item.material_product.name} is too small."
            )

        required_materials.append({
            "product": recipe_item.material_product,
            "quantity": required_quantity,
        })

    return required_materials


def calculate_batch_cost(batch, branch_id):

    """
    Confirmed batches use saved historical cost snapshots.

    Draft batches use current branch purchase costs to
    provide an estimate.
    """

    if batch.status == "confirmed":
        return money_value(batch.total_material_cost)

    total_cost = ZERO

    for item in batch.items:

        stock = get_branch_product_stock(
            branch_id,
            item.material_product_id,
        )

        product = item.material_product

        unit_cost = get_branch_unit_cost(
            stock,
            product,
        )

        total_cost += (
            decimal_value(item.quantity_consumed) * unit_cost
        )

    return money_value(total_cost)


def validate_batch_material_quantities(batch):

    errors = []

    if not batch.items:
        errors.append("This batch has no raw materials.")

    for item in batch.items:

        quantity = decimal_value(item.quantity_consumed)

        if quantity <= ZERO:
            errors.append(
                f"Enter a valid consumption quantity for "
                f"{item.material_name}."
            )

    return errors


def aggregate_batch_materials(batch):

    """
    Aggregate material quantities.

    This prevents duplicate material lines from bypassing
    available-stock validation.
    """

    aggregated = defaultdict(lambda: ZERO)

    for item in batch.items:

        aggregated[item.material_product_id] += (
            decimal_value(item.quantity_consumed)
        )

    return aggregated


# =========================================================
# PRODUCTION DASHBOARD
# =========================================================

@production_bp.route("/")
@production_module_required("view_production")
def production():

    company = get_production_company()

    branch = g.current_branch

    if branch and branch.company_id != company.id:
        abort(403)

    return render_template(
        "production/production_view.html",
        company=company,
        branch=branch,
    )


# =========================================================
# RECIPE LIST
# =========================================================

@production_bp.route("/recipes")
@production_module_required("view_production")
def recipes():

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    recipe_list = (
        ProductRecipe.query
        .filter_by(
            company_id=company.id,
            branch_id=branch.id,
        )
        .order_by(ProductRecipe.created_at.desc())
        .all()
    )

    recipe_costs = {
        recipe.id: calculate_recipe_cost(
            recipe.items,
            branch.id,
        )
        for recipe in recipe_list
    }

    return render_template(
        "production/recipes.html",
        company=company,
        branch=branch,
        recipes=recipe_list,
        recipe_costs=recipe_costs,
    )


# =========================================================
# CREATE RECIPE
# =========================================================

@production_bp.route(
    "/recipes/new",
    methods=["GET", "POST"],
)
@production_module_required("manage_production")
def create_recipe():

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    if request.method == "POST":

        recipe_name = request.form.get(
            "name",
            "",
        ).strip()

        finished_product_id = request.form.get(
            "finished_product_id",
            type=int,
        )

        output_quantity = parse_positive_decimal(
            request.form.get("output_quantity")
        )

        instructions = request.form.get(
            "instructions",
            "",
        ).strip()

        material_ids = request.form.getlist(
            "material_product_id[]"
        )

        quantities = request.form.getlist(
            "material_quantity[]"
        )

        errors = []

        if not recipe_name:
            errors.append("Recipe name is required.")

        if not finished_product_id:
            errors.append("Select a finished product.")

        if not output_quantity:
            errors.append("Enter a valid output quantity.")

        finished_product = None

        if finished_product_id:

            finished_product = Product.query.filter_by(
                id=finished_product_id,
                company_id=company.id,
                classification="finished_good",
                is_active=True,
            ).first()

            if not finished_product:
                errors.append(
                    "The selected finished product is invalid."
                )

            elif not get_branch_product_stock(
                branch.id,
                finished_product.id,
            ):
                errors.append(
                    "The finished product must be assigned "
                    "to the selected branch."
                )

        validated_items, item_errors = validate_recipe_items(
            company_id=company.id,
            branch_id=branch.id,
            material_ids=material_ids,
            quantities=quantities,
            finished_product=finished_product,
        )

        errors.extend(item_errors)

        if not errors:

            existing_recipe = ProductRecipe.query.filter_by(
                company_id=company.id,
                branch_id=branch.id,
                finished_product_id=finished_product.id,
            ).first()

            if existing_recipe:
                errors.append(
                    "A recipe already exists for this finished "
                    "product in the selected branch. Edit that recipe."
                )

        if errors:

            for error in errors:
                flash(error, "danger")

        else:

            try:

                recipe = ProductRecipe(
                    company_id=company.id,
                    branch_id=branch.id,
                    finished_product_id=finished_product.id,
                    name=recipe_name,
                    output_quantity=output_quantity,
                    instructions=instructions or None,
                    created_by=current_user.id,
                )

                db.session.add(recipe)

                for material, quantity in validated_items:

                    recipe.items.append(
                        RecipeItem(
                            material_product_id=material.id,
                            quantity=quantity,
                        )
                    )

                db.session.commit()

                flash(
                    "Recipe created successfully.",
                    "success",
                )

                return redirect(
                    url_for("production.recipes")
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "Error creating production recipe."
                )

                flash(
                    "Unable to save the recipe. Please try again.",
                    "danger",
                )

    return render_template(
        "production/recipe_form.html",
        **get_recipe_form_context(company, branch),
    )



# =========================================================
# EDIT RECIPE
# =========================================================

@production_bp.route(
    "/recipes/<int:recipe_id>/edit",
    methods=["GET", "POST"],
)
@production_module_required("manage_production")
def edit_recipe(recipe_id):

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    recipe = get_recipe_or_404(
        recipe_id,
        company.id,
        branch.id,
    )

    if request.method == "POST":

        recipe_name = request.form.get(
            "name",
            "",
        ).strip()

        finished_product_id = request.form.get(
            "finished_product_id",
            type=int,
        )

        output_quantity = parse_positive_decimal(
            request.form.get("output_quantity")
        )

        instructions = request.form.get(
            "instructions",
            "",
        ).strip()

        material_ids = request.form.getlist(
            "material_product_id[]"
        )

        quantities = request.form.getlist(
            "material_quantity[]"
        )

        errors = []

        if not recipe_name:
            errors.append("Recipe name is required.")

        if not finished_product_id:
            errors.append("Select a finished product.")

        if not output_quantity:
            errors.append("Enter a valid output quantity.")

        finished_product = None

        if finished_product_id:

            finished_product = Product.query.filter_by(
                id=finished_product_id,
                company_id=company.id,
                classification="finished_good",
                is_active=True,
            ).first()

            if not finished_product:
                errors.append(
                    "The selected finished product is invalid."
                )

            elif not get_branch_product_stock(
                branch.id,
                finished_product.id,
            ):
                errors.append(
                    "The finished product must be assigned "
                    "to the selected branch."
                )

            duplicate_recipe = ProductRecipe.query.filter(
                ProductRecipe.company_id == company.id,
                ProductRecipe.branch_id == branch.id,
                ProductRecipe.finished_product_id == finished_product_id,
                ProductRecipe.id != recipe.id,
            ).first()

            if duplicate_recipe:
                errors.append(
                    "Another recipe already exists for this "
                    "finished product in this branch."
                )

        validated_items, item_errors = validate_recipe_items(
            company_id=company.id,
            branch_id=branch.id,
            material_ids=material_ids,
            quantities=quantities,
            finished_product=finished_product,
        )

        errors.extend(item_errors)

        if errors:

            for error in errors:
                flash(error, "danger")

        else:

            try:

                # Update recipe details.
                recipe.name = recipe_name
                recipe.finished_product_id = finished_product.id
                recipe.output_quantity = output_quantity
                recipe.instructions = instructions or None

                # Index existing recipe items by material ID.
                existing_items = {
                    item.material_product_id: item
                    for item in recipe.items
                }

                submitted_material_ids = set()

                # Update existing ingredients or add new ones.
                for material, quantity in validated_items:

                    submitted_material_ids.add(material.id)

                    existing_item = existing_items.get(
                        material.id
                    )

                    if existing_item:

                        # Update instead of inserting a duplicate.
                        existing_item.quantity = quantity

                    else:

                        recipe.items.append(
                            RecipeItem(
                                material_product_id=material.id,
                                quantity=quantity,
                            )
                        )

                # Remove ingredients that were deleted from the form.
                for material_id, existing_item in existing_items.items():

                    if material_id not in submitted_material_ids:
                        recipe.items.remove(existing_item)

                db.session.commit()

                flash(
                    "Recipe updated successfully.",
                    "success",
                )

                return redirect(
                    url_for("production.recipes")
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "Error updating production recipe."
                )

                flash(
                    "Unable to update the recipe. Please try again.",
                    "danger",
                )

    return render_template(
        "production/recipe_form.html",
        **get_recipe_form_context(
            company,
            branch,
            recipe,
        ),
    )


# =========================================================
# PRODUCTION BATCH LIST
# =========================================================

@production_bp.route("/batches")
@production_module_required("view_production")
def batches():

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    batch_list = (
        ProductionBatch.query
        .filter_by(
            company_id=company.id,
            branch_id=branch.id,
        )
        .order_by(ProductionBatch.created_at.desc())
        .all()
    )

    return render_template(
        "production/batches.html",
        company=company,
        branch=branch,
        batches=batch_list,
    )


# =========================================================
# CREATE PRODUCTION BATCH
# =========================================================

@production_bp.route(
    "/batches/new",
    methods=["GET", "POST"],
)
@production_module_required("manage_production")
def create_batch():

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    recipes = (
        ProductRecipe.query
        .filter_by(
            company_id=company.id,
            branch_id=branch.id,
            is_active=True,
        )
        .order_by(ProductRecipe.name.asc())
        .all()
    )

    if request.method == "POST":

        recipe_id = request.form.get(
            "recipe_id",
            type=int,
        )

        planned_output_quantity = parse_positive_decimal(
            request.form.get("output_quantity")
        )

        production_date = parse_production_date(
            request.form.get("production_date")
        )

        notes = request.form.get(
            "notes",
            "",
        ).strip()

        errors = []

        if not recipe_id:
            errors.append("Select a production recipe.")

        if not planned_output_quantity:
            errors.append(
                "Enter a valid planned production output quantity."
            )

        if not production_date:
            errors.append("Enter a valid production date.")

        recipe = None

        if recipe_id:

            recipe = ProductRecipe.query.filter_by(
                id=recipe_id,
                company_id=company.id,
                branch_id=branch.id,
                is_active=True,
            ).first()

            if not recipe:
                errors.append("The selected recipe is invalid.")

        if recipe and not recipe.items:
            errors.append("The selected recipe has no ingredients.")

        if errors:

            for error in errors:
                flash(error, "danger")

        else:

            try:

                required_materials = calculate_required_materials(
                    recipe,
                    planned_output_quantity,
                )

                batch = ProductionBatch(
                    company_id=company.id,
                    branch_id=branch.id,
                    recipe_id=recipe.id,
                    finished_product_id=recipe.finished_product_id,
                    batch_number=generate_batch_number(company.id),
                    production_date=production_date,

                    # Planned target output is saved independently.
                    planned_output_quantity=planned_output_quantity,

                    # Initially actual output equals the planned target.
                    output_quantity=planned_output_quantity,

                    total_material_cost=ZERO,
                    unit_production_cost=ZERO,
                    status="draft",
                    notes=notes or None,
                    created_by=current_user.id,
                )

                db.session.add(batch)
                db.session.flush()

                for required in required_materials:

                    material = required["product"]
                    planned_quantity = required["quantity"]

                    stock = get_branch_product_stock(
                        branch.id,
                        material.id,
                    )

                    unit_cost = get_branch_unit_cost(
                        stock,
                        material,
                    )

                    batch.items.append(
                        ProductionBatchItem(
                            material_product_id=material.id,

                            # Preserve original recipe requirement.
                            planned_quantity=planned_quantity,

                            # Initially actual consumption matches plan.
                            quantity_consumed=planned_quantity,

                            material_name=material.name,
                            material_unit=material.unit,
                            unit_cost=cost_value(unit_cost),
                            total_cost=money_value(
                                planned_quantity * unit_cost
                            ),
                        )
                    )

                db.session.commit()

                flash(
                    f"Production batch {batch.batch_number} "
                    "created as a draft.",
                    "success",
                )

                return redirect(
                    url_for(
                        "production.view_batch",
                        batch_id=batch.id,
                    )
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "Error creating production batch."
                )

                flash(
                    "Unable to create the production batch.",
                    "danger",
                )

    return render_template(
        "production/batch_form.html",
        company=company,
        branch=branch,
        recipes=recipes,
        batch=None,
    )


# =========================================================
# VIEW PRODUCTION BATCH
# =========================================================

@production_bp.route("/batches/<int:batch_id>")
@production_module_required("view_production")
def view_batch(batch_id):

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    batch = get_batch_or_404(
        batch_id,
        company.id,
        branch.id,
    )

    estimated_cost = calculate_batch_cost(
        batch,
        branch.id,
    )

    return render_template(
        "production/batch_detail.html",
        company=company,
        branch=branch,
        batch=batch,
        estimated_cost=estimated_cost,
    )


# =========================================================
# EDIT DRAFT PRODUCTION BATCH
# =========================================================

@production_bp.route(
    "/batches/<int:batch_id>/edit",
    methods=["GET", "POST"],
)
@production_module_required("manage_production")
def edit_batch(batch_id):

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    batch = get_batch_or_404(
        batch_id,
        company.id,
        branch.id,
    )

    if batch.status != "draft":

        flash(
            "Only draft production batches can be edited.",
            "warning",
        )

        return redirect(
            url_for(
                "production.view_batch",
                batch_id=batch.id,
            )
        )

    if request.method == "POST":

        quantities = request.form.getlist(
            "material_quantity[]"
        )

        output_quantity = parse_positive_decimal(
            request.form.get("output_quantity")
        )

        notes = request.form.get(
            "notes",
            "",
        ).strip()

        errors = []

        if not output_quantity:
            errors.append(
                "Enter a valid actual production output quantity."
            )

        if len(quantities) != len(batch.items):
            errors.append(
                "Invalid material information submitted."
            )

        validated_quantities = []

        for raw_quantity in quantities:

            quantity = parse_positive_decimal(raw_quantity)

            if not quantity:
                errors.append(
                    "All actual material quantities must be "
                    "greater than zero."
                )
                continue

            validated_quantities.append(quantity)

        if errors:

            for error in errors:
                flash(error, "danger")

        else:

            try:

                # Actual output can differ from the original target.
                batch.output_quantity = output_quantity
                batch.notes = notes or None

                # Only actual consumption is updated.
                # planned_quantity remains unchanged.
                for item, quantity in zip(
                    batch.items,
                    validated_quantities,
                ):
                    item.quantity_consumed = quantity

                db.session.commit()

                flash(
                    "Draft production batch updated successfully.",
                    "success",
                )

                return redirect(
                    url_for(
                        "production.view_batch",
                        batch_id=batch.id,
                    )
                )

            except Exception:

                db.session.rollback()

                current_app.logger.exception(
                    "Error updating production batch."
                )

                flash(
                    "Unable to update the production batch.",
                    "danger",
                )

    estimated_cost = calculate_batch_cost(
        batch,
        branch.id,
    )

    return render_template(
        "production/batch_form.html",
        company=company,
        branch=branch,
        recipes=[],
        batch=batch,
        estimated_cost=estimated_cost,
    )


# =========================================================
# CONFIRM PRODUCTION BATCH
# =========================================================

@production_bp.route(
    "/batches/<int:batch_id>/confirm",
    methods=["POST"],
)
@production_module_required("manage_production")
def confirm_batch(batch_id):

    company = get_production_company()
    branch = get_production_branch()

    if not branch:
        return redirect(
            url_for("production.production")
        )

    try:

        # ----------------------------------------------------
        # LOCK THE BATCH
        # ----------------------------------------------------

        batch = (
            ProductionBatch.query
            .filter_by(
                id=batch_id,
                company_id=company.id,
                branch_id=branch.id,
            )
            .with_for_update()
            .first()
        )

        if not batch:
            abort(404)

        if batch.status != "draft":

            flash(
                "This production batch has already been processed "
                "or is no longer a draft.",
                "warning",
            )

            return redirect(
                url_for(
                    "production.view_batch",
                    batch_id=batch.id,
                )
            )

        if not batch.items:

            flash(
                "This production batch has no material items.",
                "danger",
            )

            return redirect(
                url_for(
                    "production.view_batch",
                    batch_id=batch.id,
                )
            )

        quantity_errors = validate_batch_material_quantities(batch)

        if quantity_errors:

            for error in quantity_errors:
                flash(error, "danger")

            return redirect(
                url_for(
                    "production.view_batch",
                    batch_id=batch.id,
                )
            )

        # ----------------------------------------------------
        # AGGREGATE MATERIAL REQUIREMENTS
        # ----------------------------------------------------

        aggregated_materials = aggregate_batch_materials(batch)

        product_ids = set(aggregated_materials.keys())
        product_ids.add(batch.finished_product_id)

        # Lock stock rows in a consistent order.
        locked_stocks = (
            BranchStock.query
            .filter(
                BranchStock.branch_id == branch.id,
                BranchStock.product_id.in_(product_ids),
            )
            .order_by(BranchStock.product_id.asc())
            .with_for_update()
            .all()
        )

        stock_by_product = {
            stock.product_id: stock
            for stock in locked_stocks
        }

        # ----------------------------------------------------
        # VALIDATE FINISHED PRODUCT
        # ----------------------------------------------------

        finished_stock = stock_by_product.get(
            batch.finished_product_id
        )

        if not finished_stock:
            raise ValueError(
                "The finished product is not assigned "
                "to this branch."
            )

        finished_product = Product.query.filter_by(
            id=batch.finished_product_id,
            company_id=company.id,
            classification="finished_good",
            is_active=True,
        ).first()

        if not finished_product:
            raise ValueError(
                "The finished product is no longer valid."
            )

        # ----------------------------------------------------
        # VALIDATE ACTUAL MATERIAL CONSUMPTION
        # ----------------------------------------------------

        material_updates = []
        total_material_cost = ZERO

        for product_id, consumed_quantity in aggregated_materials.items():

            material = Product.query.filter_by(
                id=product_id,
                company_id=company.id,
                classification="raw_material",
                is_active=True,
            ).first()

            if not material:
                raise ValueError(
                    "One of the batch materials is no longer "
                    "an active raw material."
                )

            stock = stock_by_product.get(product_id)

            if not stock:
                raise ValueError(
                    f"{material.name} is not assigned "
                    "to this branch."
                )

            physical_quantity = decimal_value(stock.quantity)
            reserved_quantity = decimal_value(stock.reserved_quantity)

            available_quantity = max(
                physical_quantity - reserved_quantity,
                ZERO,
            )

            if consumed_quantity > available_quantity:

                raise ValueError(
                    f"Insufficient available stock for {material.name}. "
                    f"Available: {available_quantity:,.3f} "
                    f"{material.unit}; "
                    f"Required: {consumed_quantity:,.3f} "
                    f"{material.unit}."
                )

            unit_cost = get_branch_unit_cost(
                stock,
                material,
            )

            if unit_cost < ZERO:
                raise ValueError(
                    f"Invalid purchase cost for {material.name}."
                )

            material_updates.append({
                "product": material,
                "stock": stock,
                "quantity": consumed_quantity,
                "unit_cost": unit_cost,
            })

        # ----------------------------------------------------
        # SAVE INDIVIDUAL MATERIAL COST SNAPSHOTS
        # ----------------------------------------------------

        for item in batch.items:

            stock = stock_by_product.get(
                item.material_product_id
            )

            material = item.material_product

            if not stock or not material:
                raise ValueError(
                    f"Unable to retrieve material information "
                    f"for {item.material_name}."
                )

            unit_cost = get_branch_unit_cost(
                stock,
                material,
            )

            item.material_name = material.name
            item.material_unit = material.unit
            item.unit_cost = cost_value(unit_cost)

            item.total_cost = money_value(
                decimal_value(item.quantity_consumed) * unit_cost
            )

            total_material_cost += decimal_value(item.total_cost)

        total_material_cost = money_value(total_material_cost)

        # ----------------------------------------------------
        # VALIDATE FINISHED OUTPUT
        # ----------------------------------------------------

        output_quantity = decimal_value(batch.output_quantity)

        if output_quantity <= ZERO:
            raise ValueError(
                "Production output quantity must be greater than zero."
            )

        unit_production_cost = cost_value(
            total_material_cost / output_quantity
        )

        # ----------------------------------------------------
        # DEDUCT RAW MATERIAL STOCK
        # ----------------------------------------------------

        for update in material_updates:

            material = update["product"]
            stock = update["stock"]
            consumed = update["quantity"]

            stock.quantity = (
                decimal_value(stock.quantity) - consumed
            )

            db.session.add(
                InventoryTransaction(
                    company_id=company.id,
                    branch_id=branch.id,
                    product_id=material.id,
                    transaction_type="Production Consumption",
                    quantity=-consumed,
                    reference_type="ProductionBatch",
                    reference_id=batch.id,
                    notes=(
                        f"Raw material consumed for "
                        f"production batch {batch.batch_number}"
                    ),
                    created_by=current_user.id,
                )
            )

        # ----------------------------------------------------
        # ADD FINISHED GOODS
        # ----------------------------------------------------

        old_finished_quantity = decimal_value(
            finished_stock.quantity
        )

        old_finished_cost = get_branch_unit_cost(
            finished_stock,
            finished_product,
        )

        if old_finished_quantity < ZERO:
            raise ValueError(
                "Finished product stock cannot be negative."
            )

        if old_finished_cost < ZERO:
            raise ValueError(
                "Finished product stock cost cannot be negative."
            )

        new_finished_quantity = (
            old_finished_quantity + output_quantity
        )

        if new_finished_quantity <= ZERO:
            raise ValueError(
                "Invalid finished product stock quantity."
            )

        existing_inventory_value = (
            old_finished_quantity * old_finished_cost
        )

        production_inventory_value = total_material_cost

        new_average_cost = (
            existing_inventory_value + production_inventory_value
        ) / new_finished_quantity

        finished_stock.quantity = new_finished_quantity

        finished_stock.branch_purchase_price = cost_value(
            new_average_cost
        )

        db.session.add(
            InventoryTransaction(
                company_id=company.id,
                branch_id=branch.id,
                product_id=finished_product.id,
                transaction_type="Production Output",
                quantity=output_quantity,
                reference_type="ProductionBatch",
                reference_id=batch.id,
                notes=(
                    f"Finished goods produced from "
                    f"batch {batch.batch_number}"
                ),
                created_by=current_user.id,
            )
        )

        # ----------------------------------------------------
        # SAVE FINAL BATCH COST AND STATUS
        # ----------------------------------------------------

        batch.total_material_cost = total_material_cost
        batch.unit_production_cost = unit_production_cost

        batch.status = "confirmed"
        batch.confirmed_by = current_user.id
        batch.confirmed_at = datetime.now(timezone.utc)

        db.session.commit()

        flash(
            f"Production batch {batch.batch_number} "
            "confirmed successfully. Inventory has been updated.",
            "success",
        )

        return redirect(
            url_for(
                "production.view_batch",
                batch_id=batch.id,
            )
        )

    except ValueError as error:

        db.session.rollback()

        flash(str(error), "warning")

        return redirect(
            url_for(
                "production.view_batch",
                batch_id=batch_id,
            )
        )

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Error confirming production batch."
        )

        flash(
            "An unexpected error occurred while confirming production. "
            "No inventory changes were saved.",
            "danger",
        )

        return redirect(
            url_for(
                "production.view_batch",
                batch_id=batch_id,
            )
        )
