
"""Add discount to online order items

Revision ID: 2e174eb4cf77
Revises: de0ea197908a
Create Date: 2026-12-11 22:36:55.058274

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '2e174eb4cf77'
down_revision = 'de0ea197908a'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table(
        'online_order_items',
        schema=None
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                'discount',
                sa.Numeric(precision=14, scale=2),
                nullable=False,
                server_default=sa.text("0")
            )
        )


def downgrade():
    with op.batch_alter_table(
        'online_order_items',
        schema=None
    ) as batch_op:

        batch_op.drop_column('discount')
