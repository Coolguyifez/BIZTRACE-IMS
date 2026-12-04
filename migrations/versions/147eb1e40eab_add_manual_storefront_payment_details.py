
"""Add manual storefront payment details

Revision ID: 147eb1e40eab
Revises: e4a69d694d30
Create Date: 2026-11-25 20:09:20.025789
"""

from alembic import op
import sqlalchemy as sa


revision = '147eb1e40eab'
down_revision = 'e4a69d694d30'
branch_labels = None
depends_on = None


def upgrade():

    with op.batch_alter_table(
        'storefront_payments',
        schema=None
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                'payment_method',
                sa.String(length=30),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                'recorded_by',
                sa.Integer(),
                nullable=True
            )
        )

        batch_op.create_index(
            'ix_storefront_payments_payment_method',
            ['payment_method'],
            unique=False
        )

        batch_op.create_foreign_key(
            'fk_storefront_payments_recorded_by_users',
            'users',
            ['recorded_by'],
            ['id']
        )


def downgrade():

    with op.batch_alter_table(
        'storefront_payments',
        schema=None
    ) as batch_op:

        batch_op.drop_constraint(
            'fk_storefront_payments_recorded_by_users',
            type_='foreignkey'
        )

        batch_op.drop_index(
            'ix_storefront_payments_payment_method'
        )

        batch_op.drop_column('recorded_by')

        batch_op.drop_column('payment_method')
