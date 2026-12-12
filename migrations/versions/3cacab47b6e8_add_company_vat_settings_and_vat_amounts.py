
"""Add company VAT settings and VAT amounts

Revision ID: 3cacab47b6e8
Revises: 2cdfa05b6015
Create Date: 2026-12-11 19:59:23.423248
"""

from alembic import op
import sqlalchemy as sa


revision = "3cacab47b6e8"
down_revision = "2cdfa05b6015"
branch_labels = None
depends_on = None


def upgrade():

    # =========================================================
    # COMPANY SETTINGS
    # =========================================================

    with op.batch_alter_table(
        "company_settings"
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "vat_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false()
            )
        )

        batch_op.add_column(
            sa.Column(
                "vat_percentage",
                sa.Numeric(5, 2),
                nullable=False,
                server_default=sa.text("0")
            )
        )

    # =========================================================
    # ONLINE ORDERS
    # =========================================================

    with op.batch_alter_table(
        "online_orders"
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "vat_amount",
                sa.Numeric(14, 2),
                nullable=False,
                server_default=sa.text("0")
            )
        )

    # =========================================================
    # SALES
    # =========================================================

    with op.batch_alter_table(
        "sales"
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "vat_amount",
                sa.Numeric(14, 2),
                nullable=False,
                server_default=sa.text("0")
            )
        )


def downgrade():

    # =========================================================
    # SALES
    # =========================================================

    with op.batch_alter_table(
        "sales"
    ) as batch_op:

        batch_op.drop_column("vat_amount")

    # =========================================================
    # ONLINE ORDERS
    # =========================================================

    with op.batch_alter_table(
        "online_orders"
    ) as batch_op:

        batch_op.drop_column("vat_amount")

    # =========================================================
    # COMPANY SETTINGS
    # =========================================================

    with op.batch_alter_table(
        "company_settings"
    ) as batch_op:

        batch_op.drop_column("vat_percentage")
        batch_op.drop_column("vat_enabled")
