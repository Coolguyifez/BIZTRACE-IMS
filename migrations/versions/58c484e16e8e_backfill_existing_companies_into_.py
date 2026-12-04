
"""Backfill existing companies into default branches

Revision ID: 58c484e16e8e
Revises: 6ae5e6e92714
Create Date: 2026-11-23
"""

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "58c484e16e8e"
down_revision = "6ae5e6e92714"
branch_labels = None
depends_on = None


def upgrade():

    connection = op.get_bind()

    now = datetime.now(timezone.utc)

    # ---------------------------------------------------------
    # REFLECT EXISTING TABLES
    # ---------------------------------------------------------

    metadata = sa.MetaData()

    companies = sa.Table(
        "companies",
        metadata,
        autoload_with=connection
    )

    users = sa.Table(
        "users",
        metadata,
        autoload_with=connection
    )

    branches = sa.Table(
        "branches",
        metadata,
        autoload_with=connection
    )

    company_memberships = sa.Table(
        "company_memberships",
        metadata,
        autoload_with=connection
    )

    branch_memberships = sa.Table(
        "branch_memberships",
        metadata,
        autoload_with=connection
    )

    products = sa.Table(
        "products",
        metadata,
        autoload_with=connection
    )

    branch_stocks = sa.Table(
        "branch_stocks",
        metadata,
        autoload_with=connection
    )

    # ---------------------------------------------------------
    # 1. CREATE A DEFAULT BRANCH FOR EACH COMPANY
    # ---------------------------------------------------------

    company_rows = connection.execute(
        sa.select(companies)
    ).mappings().all()

    default_branches = {}

    for company in company_rows:

        company_id = company["id"]

        existing_branches = connection.execute(
            sa.select(branches)
            .where(branches.c.company_id == company_id)
            .order_by(branches.c.id.asc())
        ).mappings().all()

        default_branch = next(
            (
                branch
                for branch in existing_branches
                if branch["is_default"]
            ),
            None
        )

        # If branches exist but none is marked as default,
        # use the oldest existing branch.
        if default_branch is None and existing_branches:

            default_branch = existing_branches[0]

            connection.execute(
                branches.update()
                .where(branches.c.id == default_branch["id"])
                .values(is_default=True)
            )

        # Create the Main Branch if the company has no branches.
        if default_branch is None:

            result = connection.execute(
                branches.insert().values(
                    company_id=company_id,
                    name="Main Branch",
                    branch_code="MAIN",
                    email=company["email"],
                    phone=company["phone"],
                    address=company["address"],
                    city=None,
                    state=None,
                    country=None,
                    is_default=True,
                    is_active=True,
                    created_at=company["created_at"] or now
                )
            )

            branch_id = result.inserted_primary_key[0]

            default_branch = connection.execute(
                sa.select(branches)
                .where(branches.c.id == branch_id)
            ).mappings().one()

        default_branches[company_id] = default_branch["id"]

    # ---------------------------------------------------------
    # 2. CREATE COMPANY MEMBERSHIPS FOR EXISTING USERS
    # ---------------------------------------------------------

    user_rows = connection.execute(
        sa.select(users)
        .where(users.c.company_id.is_not(None))
    ).mappings().all()

    for user in user_rows:

        company_id = user["company_id"]
        user_id = user["id"]

        # Skip users whose company does not exist in the
        # reflected company records.
        if company_id not in default_branches:
            continue

        existing_membership = connection.execute(
            sa.select(company_memberships.c.id)
            .where(
                company_memberships.c.company_id == company_id,
                company_memberships.c.user_id == user_id
            )
        ).first()

        if existing_membership:
            continue

        membership_status = (
            "active" if user["is_active"] else "suspended"
        )

        connection.execute(
            company_memberships.insert().values(
                company_id=company_id,
                user_id=user_id,
                is_owner=False,
                status=membership_status,
                joined_at=user["created_at"] or now,
                created_at=now
            )
        )

    # ---------------------------------------------------------
    # 3. ASSIGN EXISTING COMPANY USERS TO THEIR DEFAULT BRANCH
    # ---------------------------------------------------------

    for user in user_rows:

        company_id = user["company_id"]
        user_id = user["id"]

        if company_id not in default_branches:
            continue

        branch_id = default_branches[company_id]

        existing_branch_membership = connection.execute(
            sa.select(branch_memberships.c.id)
            .where(
                branch_memberships.c.branch_id == branch_id,
                branch_memberships.c.user_id == user_id
            )
        ).first()

        if existing_branch_membership:
            continue

        membership_status = (
            "active" if user["is_active"] else "suspended"
        )

        connection.execute(
            branch_memberships.insert().values(
                branch_id=branch_id,
                user_id=user_id,
                status=membership_status,
                assigned_at=user["created_at"] or now
            )
        )

    # ---------------------------------------------------------
    # 4. BACKFILL EXISTING PRODUCT STOCK INTO DEFAULT BRANCHES
    # ---------------------------------------------------------

    product_rows = connection.execute(
        sa.select(products)
    ).mappings().all()

    for product in product_rows:

        company_id = product["company_id"]
        product_id = product["id"]

        if company_id not in default_branches:
            continue

        branch_id = default_branches[company_id]

        existing_stock = connection.execute(
            sa.select(branch_stocks.c.id)
            .where(
                branch_stocks.c.branch_id == branch_id,
                branch_stocks.c.product_id == product_id
            )
        ).first()

        if existing_stock:
            continue

        connection.execute(
            branch_stocks.insert().values(
                branch_id=branch_id,
                product_id=product_id,
                quantity=product["quantity"] or 0,
                reserved_quantity=(
                    product["reserved_quantity"] or 0
                ),
                minimum_stock=product["minimum_stock"] or 0,
                updated_at=now
            )
        )


def downgrade():

    # Intentionally preserve backfilled data.
    # Removing these records could destroy branch,
    # membership, or stock data created after migration.

    pass
