
"""Add storefront manual payment evidence and verification

Revision ID: ae77435b326a
Revises: 83b8be73ad1d
Create Date: 2026-11-27 06:00:42.447703

"""

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision = "ae77435b326a"
down_revision = "83b8be73ad1d"
branch_labels = None
depends_on = None


def upgrade():

    with op.batch_alter_table(
        "storefront_payments",
        schema=None
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "customer_reference",
                sa.String(length=150),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                "evidence_storage_path",
                sa.Text(),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                "evidence_submitted_at",
                sa.DateTime(timezone=True),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                "review_status",
                sa.String(length=30),
                nullable=False,
                server_default=sa.text("'Not Required'")
            )
        )

        batch_op.add_column(
            sa.Column(
                "verified_by",
                sa.Integer(),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                "verified_at",
                sa.DateTime(timezone=True),
                nullable=True
            )
        )

        batch_op.add_column(
            sa.Column(
                "verification_notes",
                sa.Text(),
                nullable=True
            )
        )

        batch_op.create_index(
            "ix_storefront_payments_customer_reference",
            ["customer_reference"],
            unique=False
        )

        batch_op.create_foreign_key(
            "fk_storefront_payments_verified_by_users",
            "users",
            ["verified_by"],
            ["id"]
        )


def downgrade():

    with op.batch_alter_table(
        "storefront_payments",
        schema=None
    ) as batch_op:

        batch_op.drop_constraint(
            "fk_storefront_payments_verified_by_users",
            type_="foreignkey"
        )

        batch_op.drop_index(
            "ix_storefront_payments_customer_reference"
        )

        batch_op.drop_column("verification_notes")
        batch_op.drop_column("verified_at")
        batch_op.drop_column("verified_by")
        batch_op.drop_column("review_status")
        batch_op.drop_column("evidence_submitted_at")
        batch_op.drop_column("evidence_storage_path")
        batch_op.drop_column("customer_reference")
