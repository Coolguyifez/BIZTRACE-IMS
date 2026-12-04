
"""Add payment option to online orders

Revision ID: d665a6deb5ed
Revises: ae77435b326a
Create Date: 2026-11-27 09:25:16.372322
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd665a6deb5ed'
down_revision = 'ae77435b326a'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('online_orders', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'payment_option',
                sa.String(length=40),
                nullable=False,
                server_default='pay_on_delivery'
            )
        )


def downgrade():
    with op.batch_alter_table('online_orders', schema=None) as batch_op:
        batch_op.drop_column('payment_option')
