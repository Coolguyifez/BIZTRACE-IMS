"""Add multi-company and branch support

Revision ID: 6ae5e6e92714
Revises: 94549938d909
Create Date: 2026-11-23 19:08:23.569251
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# =========================================================
# REVISION IDENTIFIERS
# =========================================================

revision = "6ae5e6e92714"
down_revision = "94549938d909"
branch_labels = None
depends_on = None


# =========================================================
# HELPER FUNCTIONS
# =========================================================

def table_exists(table_name):
    inspector = inspect(op.get_bind())
    return inspector.has_table(table_name)


def column_exists(table_name, column_name):
    if not table_exists(table_name):
        return False

    inspector = inspect(op.get_bind())

    return column_name in {
        column["name"]
        for column in inspector.get_columns(table_name)
    }


def index_exists(table_name, index_name):
    if not table_exists(table_name):
        return False

    inspector = inspect(op.get_bind())

    return index_name in {
        index["name"]
        for index in inspector.get_indexes(table_name)
    }


def foreign_key_exists(table_name, constraint_name):
    if not table_exists(table_name):
        return False

    inspector = inspect(op.get_bind())

    return any(
        fk.get("name") == constraint_name
        for fk in inspector.get_foreign_keys(table_name)
    )


def create_index_if_missing(table_name, index_name, columns):
    if table_exists(table_name) and not index_exists(
        table_name,
        index_name
    ):
        op.create_index(
            index_name,
            table_name,
            columns,
            unique=False
        )


def add_branch_column(table_name):
    """
    Safely add branch_id to an existing table.

    The named foreign key is important for SQLite batch migrations.
    """

    fk_name = f"fk_{table_name}_branch_id_branches"
    needs_column = not column_exists(table_name, "branch_id")
    needs_fk = not foreign_key_exists(table_name, fk_name)

    if needs_column or needs_fk:

        with op.batch_alter_table(
            table_name,
            schema=None
        ) as batch_op:

            if needs_column:
                batch_op.add_column(
                    sa.Column(
                        "branch_id",
                        sa.Integer(),
                        nullable=True
                    )
                )

            if needs_fk:
                batch_op.create_foreign_key(
                    fk_name,
                    "branches",
                    ["branch_id"],
                    ["id"]
                )

    create_index_if_missing(
        table_name,
        f"ix_{table_name}_branch_id",
        ["branch_id"]
    )


# =========================================================
# UPGRADE
# =========================================================

def upgrade():

    # -----------------------------------------------------
    # BRANCHES
    # -----------------------------------------------------

    if not table_exists("branches"):

        op.create_table(
            "branches",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),

            sa.Column(
                "name",
                sa.String(length=150),
                nullable=False
            ),

            sa.Column(
                "branch_code",
                sa.String(length=50),
                nullable=False
            ),

            sa.Column(
                "email",
                sa.String(length=150),
                nullable=True
            ),

            sa.Column(
                "phone",
                sa.String(length=50),
                nullable=True
            ),

            sa.Column(
                "address",
                sa.String(length=250),
                nullable=True
            ),

            sa.Column(
                "city",
                sa.String(length=100),
                nullable=True
            ),

            sa.Column(
                "state",
                sa.String(length=100),
                nullable=True
            ),

            sa.Column(
                "country",
                sa.String(length=100),
                nullable=True
            ),

            sa.Column(
                "is_default",
                sa.Boolean(),
                nullable=False
            ),

            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False
            ),

            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.ForeignKeyConstraint(
                ["company_id"],
                ["companies.id"],
                name="fk_branches_company_id_companies"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "company_id",
                "branch_code",
                name="uq_branch_company_code"
            ),

            sa.UniqueConstraint(
                "company_id",
                "name",
                name="uq_branch_company_name"
            )
        )

    create_index_if_missing(
        "branches",
        "ix_branches_company_id",
        ["company_id"]
    )

    # -----------------------------------------------------
    # BRANCH MEMBERSHIPS
    # -----------------------------------------------------

    if not table_exists("branch_memberships"):

        op.create_table(
            "branch_memberships",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("branch_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),

            sa.Column(
                "status",
                sa.String(length=20),
                nullable=False
            ),

            sa.Column(
                "assigned_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.Column(
                "assigned_by",
                sa.Integer(),
                nullable=True
            ),

            sa.ForeignKeyConstraint(
                ["assigned_by"],
                ["users.id"],
                name="fk_branch_memberships_assigned_by_users"
            ),

            sa.ForeignKeyConstraint(
                ["branch_id"],
                ["branches.id"],
                name="fk_branch_memberships_branch_id_branches"
            ),

            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name="fk_branch_memberships_user_id_users"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "branch_id",
                "user_id",
                name="uq_branch_membership"
            )
        )

    create_index_if_missing(
        "branch_memberships",
        "ix_branch_memberships_branch_id",
        ["branch_id"]
    )

    create_index_if_missing(
        "branch_memberships",
        "ix_branch_memberships_user_id",
        ["user_id"]
    )

    # -----------------------------------------------------
    # COMPANY MEMBERSHIPS
    # -----------------------------------------------------

    if not table_exists("company_memberships"):

        op.create_table(
            "company_memberships",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),

            sa.Column(
                "is_owner",
                sa.Boolean(),
                nullable=False
            ),

            sa.Column(
                "status",
                sa.String(length=20),
                nullable=False
            ),

            sa.Column(
                "joined_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.ForeignKeyConstraint(
                ["company_id"],
                ["companies.id"],
                name="fk_company_memberships_company_id_companies"
            ),

            sa.ForeignKeyConstraint(
                ["user_id"],
                ["users.id"],
                name="fk_company_memberships_user_id_users"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "company_id",
                "user_id",
                name="uq_company_membership_user"
            )
        )

    create_index_if_missing(
        "company_memberships",
        "ix_company_memberships_company_id",
        ["company_id"]
    )

    create_index_if_missing(
        "company_memberships",
        "ix_company_memberships_status",
        ["status"]
    )

    create_index_if_missing(
        "company_memberships",
        "ix_company_memberships_user_id",
        ["user_id"]
    )

    # -----------------------------------------------------
    # STOCK TRANSFERS
    # -----------------------------------------------------

    if not table_exists("stock_transfers"):

        op.create_table(
            "stock_transfers",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("company_id", sa.Integer(), nullable=False),

            sa.Column(
                "transfer_number",
                sa.String(length=80),
                nullable=False
            ),

            sa.Column(
                "source_branch_id",
                sa.Integer(),
                nullable=False
            ),

            sa.Column(
                "destination_branch_id",
                sa.Integer(),
                nullable=False
            ),

            sa.Column(
                "status",
                sa.String(length=30),
                nullable=False
            ),

            sa.Column("notes", sa.Text(), nullable=True),

            sa.Column("created_by", sa.Integer(), nullable=True),
            sa.Column("approved_by", sa.Integer(), nullable=True),
            sa.Column("received_by", sa.Integer(), nullable=True),

            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.Column(
                "approved_at",
                sa.DateTime(timezone=True),
                nullable=True
            ),

            sa.Column(
                "received_at",
                sa.DateTime(timezone=True),
                nullable=True
            ),

            sa.ForeignKeyConstraint(
                ["approved_by"],
                ["users.id"],
                name="fk_stock_transfers_approved_by_users"
            ),

            sa.ForeignKeyConstraint(
                ["company_id"],
                ["companies.id"],
                name="fk_stock_transfers_company_id_companies"
            ),

            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_stock_transfers_created_by_users"
            ),

            sa.ForeignKeyConstraint(
                ["destination_branch_id"],
                ["branches.id"],
                name="fk_stock_transfers_destination_branch_branches"
            ),

            sa.ForeignKeyConstraint(
                ["received_by"],
                ["users.id"],
                name="fk_stock_transfers_received_by_users"
            ),

            sa.ForeignKeyConstraint(
                ["source_branch_id"],
                ["branches.id"],
                name="fk_stock_transfers_source_branch_branches"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "company_id",
                "transfer_number",
                name="uq_stock_transfer_company_number"
            )
        )

    create_index_if_missing(
        "stock_transfers",
        "ix_stock_transfers_company_id",
        ["company_id"]
    )

    create_index_if_missing(
        "stock_transfers",
        "ix_stock_transfers_destination_branch_id",
        ["destination_branch_id"]
    )

    create_index_if_missing(
        "stock_transfers",
        "ix_stock_transfers_source_branch_id",
        ["source_branch_id"]
    )

    create_index_if_missing(
        "stock_transfers",
        "ix_stock_transfers_status",
        ["status"]
    )

    # -----------------------------------------------------
    # BRANCH STOCKS
    # -----------------------------------------------------

    if not table_exists("branch_stocks"):

        op.create_table(
            "branch_stocks",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("branch_id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),

            sa.Column(
                "quantity",
                sa.Numeric(precision=14, scale=3),
                nullable=False
            ),

            sa.Column(
                "reserved_quantity",
                sa.Numeric(precision=14, scale=3),
                nullable=False
            ),

            sa.Column(
                "minimum_stock",
                sa.Numeric(precision=14, scale=3),
                nullable=False
            ),

            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False
            ),

            sa.ForeignKeyConstraint(
                ["branch_id"],
                ["branches.id"],
                name="fk_branch_stocks_branch_id_branches"
            ),

            sa.ForeignKeyConstraint(
                ["product_id"],
                ["products.id"],
                name="fk_branch_stocks_product_id_products"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "branch_id",
                "product_id",
                name="uq_branch_stock_product"
            )
        )

    create_index_if_missing(
        "branch_stocks",
        "ix_branch_stocks_branch_id",
        ["branch_id"]
    )

    create_index_if_missing(
        "branch_stocks",
        "ix_branch_stocks_product_id",
        ["product_id"]
    )

    # -----------------------------------------------------
    # STOCK TRANSFER ITEMS
    # -----------------------------------------------------

    if not table_exists("stock_transfer_items"):

        op.create_table(
            "stock_transfer_items",

            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("transfer_id", sa.Integer(), nullable=False),
            sa.Column("product_id", sa.Integer(), nullable=False),

            sa.Column(
                "quantity",
                sa.Numeric(precision=14, scale=3),
                nullable=False
            ),

            sa.Column(
                "received_quantity",
                sa.Numeric(precision=14, scale=3),
                nullable=False
            ),

            sa.Column("notes", sa.Text(), nullable=True),

            sa.ForeignKeyConstraint(
                ["product_id"],
                ["products.id"],
                name="fk_stock_transfer_items_product_id_products"
            ),

            sa.ForeignKeyConstraint(
                ["transfer_id"],
                ["stock_transfers.id"],
                name="fk_stock_transfer_items_transfer_id_transfers"
            ),

            sa.PrimaryKeyConstraint("id"),

            sa.UniqueConstraint(
                "transfer_id",
                "product_id",
                name="uq_stock_transfer_product"
            )
        )

    create_index_if_missing(
        "stock_transfer_items",
        "ix_stock_transfer_items_product_id",
        ["product_id"]
    )

    create_index_if_missing(
        "stock_transfer_items",
        "ix_stock_transfer_items_transfer_id",
        ["transfer_id"]
    )

    # -----------------------------------------------------
    # ADD BRANCH_ID TO EXISTING BUSINESS TABLES
    # -----------------------------------------------------

    for table_name in [
        "cash_deposits",
        "expenses",
        "inventory_transactions",
        "notifications",
        "payments",
        "purchases",
        "sales",
    ]:

        add_branch_column(table_name)


# =========================================================
# DOWNGRADE
# =========================================================

def downgrade():

    # -----------------------------------------------------
    # REMOVE BRANCH_ID FROM EXISTING TABLES
    # -----------------------------------------------------

    existing_tables = [
        "sales",
        "purchases",
        "payments",
        "notifications",
        "inventory_transactions",
        "expenses",
        "cash_deposits",
    ]

    for table_name in existing_tables:

        if not table_exists(table_name):
            continue

        fk_name = f"fk_{table_name}_branch_id_branches"
        index_name = f"ix_{table_name}_branch_id"

        has_column = column_exists(
            table_name,
            "branch_id"
        )

        has_fk = foreign_key_exists(
            table_name,
            fk_name
        )

        if has_column:

            with op.batch_alter_table(
                table_name,
                schema=None
            ) as batch_op:

                if has_fk:
                    batch_op.drop_constraint(
                        fk_name,
                        type_="foreignkey"
                    )

                batch_op.drop_column("branch_id")

        if index_exists(table_name, index_name):
            op.drop_index(
                index_name,
                table_name=table_name
            )

    # -----------------------------------------------------
    # DROP NEW TABLES
    # -----------------------------------------------------

    for table_name in [
        "stock_transfer_items",
        "branch_stocks",
        "stock_transfers",
        "company_memberships",
        "branch_memberships",
        "branches",
    ]:

        if table_exists(table_name):
            op.drop_table(table_name)