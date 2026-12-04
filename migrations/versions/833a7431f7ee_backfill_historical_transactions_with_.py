
"""Backfill historical transactions with default branches

Revision ID: 833a7431f7ee
Revises: 58c484e16e8e
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "833a7431f7ee"
down_revision = "58c484e16e8e"
branch_labels = None
depends_on = None


def upgrade():

    connection = op.get_bind()

    metadata = sa.MetaData()

    # ---------------------------------------------------------
    # REFLECT TABLES
    # ---------------------------------------------------------

    companies = sa.Table(
        "companies",
        metadata,
        autoload_with=connection
    )

    branches = sa.Table(
        "branches",
        metadata,
        autoload_with=connection
    )

    sales = sa.Table(
        "sales",
        metadata,
        autoload_with=connection
    )

    purchases = sa.Table(
        "purchases",
        metadata,
        autoload_with=connection
    )

    expenses = sa.Table(
        "expenses",
        metadata,
        autoload_with=connection
    )

    cash_deposits = sa.Table(
        "cash_deposits",
        metadata,
        autoload_with=connection
    )

    inventory_transactions = sa.Table(
        "inventory_transactions",
        metadata,
        autoload_with=connection
    )

    payments = sa.Table(
        "payments",
        metadata,
        autoload_with=connection
    )

    # ---------------------------------------------------------
    # 1. GET DEFAULT BRANCH FOR EACH COMPANY
    # ---------------------------------------------------------

    company_rows = connection.execute(
        sa.select(companies.c.id)
    ).all()

    default_branches = {}

    for company_row in company_rows:

        company_id = company_row.id

        default_branch = connection.execute(
            sa.select(branches.c.id)
            .where(
                branches.c.company_id == company_id,
                branches.c.is_default.is_(True)
            )
            .order_by(branches.c.id.asc())
            .limit(1)
        ).first()

        if default_branch is None:
            raise RuntimeError(
                f"No default branch found for company {company_id}. "
                "Resolve this before applying the transaction backfill."
            )

        default_branches[company_id] = default_branch.id

    # ---------------------------------------------------------
    # 2. BACKFILL SALES
    # ---------------------------------------------------------

    for company_id, branch_id in default_branches.items():

        connection.execute(
            sales.update()
            .where(
                sales.c.company_id == company_id,
                sales.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )

    # ---------------------------------------------------------
    # 3. BACKFILL PURCHASES
    # ---------------------------------------------------------

    for company_id, branch_id in default_branches.items():

        connection.execute(
            purchases.update()
            .where(
                purchases.c.company_id == company_id,
                purchases.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )

    # ---------------------------------------------------------
    # 4. BACKFILL EXPENSES
    # ---------------------------------------------------------

    for company_id, branch_id in default_branches.items():

        connection.execute(
            expenses.update()
            .where(
                expenses.c.company_id == company_id,
                expenses.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )

    # ---------------------------------------------------------
    # 5. BACKFILL CASH DEPOSITS
    # ---------------------------------------------------------

    for company_id, branch_id in default_branches.items():

        connection.execute(
            cash_deposits.update()
            .where(
                cash_deposits.c.company_id == company_id,
                cash_deposits.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )

    # ---------------------------------------------------------
    # 6. BACKFILL INVENTORY TRANSACTIONS
    # ---------------------------------------------------------

    for company_id, branch_id in default_branches.items():

        connection.execute(
            inventory_transactions.update()
            .where(
                inventory_transactions.c.company_id == company_id,
                inventory_transactions.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )

    # ---------------------------------------------------------
    # 7. BACKFILL PAYMENTS
    #
    # Prefer the branch belonging to the linked sale or purchase.
    # Only use the company's default branch when neither linked
    # transaction provides a branch.
    # ---------------------------------------------------------

    payment_rows = connection.execute(
        sa.select(
            payments.c.id,
            payments.c.company_id,
            payments.c.sale_id,
            payments.c.purchase_id
        )
        .where(payments.c.branch_id.is_(None))
    ).mappings().all()

    for payment in payment_rows:

        payment_id = payment["id"]
        company_id = payment["company_id"]
        sale_id = payment["sale_id"]
        purchase_id = payment["purchase_id"]

        branch_id = None

        # First preference: linked sale branch.
        if sale_id is not None:

            sale_branch = connection.execute(
                sa.select(
                    sales.c.company_id,
                    sales.c.branch_id
                )
                .where(sales.c.id == sale_id)
            ).mappings().first()

            if sale_branch is not None:

                if sale_branch["company_id"] != company_id:
                    raise RuntimeError(
                        f"Payment {payment_id} references a sale "
                        "belonging to another company."
                    )

                branch_id = sale_branch["branch_id"]

        # Second preference: linked purchase branch.
        if branch_id is None and purchase_id is not None:

            purchase_branch = connection.execute(
                sa.select(
                    purchases.c.company_id,
                    purchases.c.branch_id
                )
                .where(purchases.c.id == purchase_id)
            ).mappings().first()

            if purchase_branch is not None:

                if purchase_branch["company_id"] != company_id:
                    raise RuntimeError(
                        f"Payment {payment_id} references a purchase "
                        "belonging to another company."
                    )

                branch_id = purchase_branch["branch_id"]

        # Final fallback: company's default branch.
        if branch_id is None:

            branch_id = default_branches.get(company_id)

        if branch_id is None:
            raise RuntimeError(
                f"No valid branch found for payment {payment_id}."
            )

        connection.execute(
            payments.update()
            .where(
                payments.c.id == payment_id,
                payments.c.branch_id.is_(None)
            )
            .values(branch_id=branch_id)
        )


def downgrade():

    # Preserve historical branch assignments.
    # Removing them could destroy information created or
    # updated after this migration.

    pass
