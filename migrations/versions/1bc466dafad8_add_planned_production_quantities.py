
"""Add planned production quantities

Revision ID: 1bc466dafad8
Revises: 79dea4185021
Create Date: 2026-11-25 09:00:23.930467
"""

from alembic import op
import sqlalchemy as sa


revision = "1bc466dafad8"
down_revision = "79dea4185021"
branch_labels = None
depends_on = None


def upgrade():

    # -----------------------------------------------------
    # 1. Add columns temporarily as nullable
    # -----------------------------------------------------

    with op.batch_alter_table(
        "production_batch_items",
        schema=None
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "planned_quantity",
                sa.Numeric(14, 3),
                nullable=True
            )
        )

    with op.batch_alter_table(
        "production_batches",
        schema=None
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "planned_output_quantity",
                sa.Numeric(14, 3),
                nullable=True
            )
        )

    # -----------------------------------------------------
    # 2. Backfill existing records
    # -----------------------------------------------------

    # Existing actual output becomes the historical planned
    # output because no separate planned value was recorded.

    op.execute(
        sa.text("""
            UPDATE production_batches
            SET planned_output_quantity = output_quantity
            WHERE planned_output_quantity IS NULL
        """)
    )

    # Existing actual material consumption becomes the
    # historical planned quantity for existing records.

    op.execute(
        sa.text("""
            UPDATE production_batch_items
            SET planned_quantity = quantity_consumed
            WHERE planned_quantity IS NULL
        """)
    )

    # -----------------------------------------------------
    # 3. Enforce NOT NULL after backfilling
    # -----------------------------------------------------

    with op.batch_alter_table(
        "production_batch_items",
        schema=None
    ) as batch_op:

        batch_op.alter_column(
            "planned_quantity",
            existing_type=sa.Numeric(14, 3),
            nullable=False
        )

    with op.batch_alter_table(
        "production_batches",
        schema=None
    ) as batch_op:

        batch_op.alter_column(
            "planned_output_quantity",
            existing_type=sa.Numeric(14, 3),
            nullable=False
        )


def downgrade():

    with op.batch_alter_table(
        "production_batch_items",
        schema=None
    ) as batch_op:

        batch_op.drop_column("planned_quantity")

    with op.batch_alter_table(
        "production_batches",
        schema=None
    ) as batch_op:

        batch_op.drop_column("planned_output_quantity")
