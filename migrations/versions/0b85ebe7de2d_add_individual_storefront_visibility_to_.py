
"""Add individual storefront visibility to products and services

Revision ID: 0b85ebe7de2d
Revises: 0a8bf2dc8a10
Create Date: 2026-11-27 03:17:27.476035
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0b85ebe7de2d"
down_revision = "0a8bf2dc8a10"
branch_labels = None
depends_on = None


def upgrade():

    # =====================================================
    # PRODUCTS
    # Existing products remain visible.
    # New products default to hidden.
    # =====================================================

    with op.batch_alter_table("products", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "show_in_storefront",
                sa.Boolean(),
                server_default=sa.true(),
                nullable=False
            )
        )

    with op.batch_alter_table("products", schema=None) as batch_op:
        batch_op.alter_column(
            "show_in_storefront",
            existing_type=sa.Boolean(),
            server_default=sa.false(),
            existing_nullable=False
        )

    # =====================================================
    # SERVICES
    # Existing services remain visible.
    # New services default to hidden.
    # =====================================================

    with op.batch_alter_table("services", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "show_in_storefront",
                sa.Boolean(),
                server_default=sa.true(),
                nullable=False
            )
        )

    with op.batch_alter_table("services", schema=None) as batch_op:
        batch_op.alter_column(
            "show_in_storefront",
            existing_type=sa.Boolean(),
            server_default=sa.false(),
            existing_nullable=False
        )


def downgrade():

    with op.batch_alter_table("services", schema=None) as batch_op:
        batch_op.drop_column("show_in_storefront")

    with op.batch_alter_table("products", schema=None) as batch_op:
        batch_op.drop_column("show_in_storefront")
