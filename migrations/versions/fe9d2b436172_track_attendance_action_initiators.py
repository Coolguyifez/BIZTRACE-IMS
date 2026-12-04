
"""Track attendance action initiators

Revision ID: fe9d2b436172
Revises: e4faa82105a0
Create Date: 2026-12-03 23:55:13.989364

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "fe9d2b436172"
down_revision = "e4faa82105a0"
branch_labels = None
depends_on = None


def upgrade():

    with op.batch_alter_table(
        "attendance_events",
        schema=None,
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "initiated_by",
                sa.Integer(),
                nullable=True,
            )
        )

        batch_op.create_index(
            "ix_attendance_events_initiated_by",
            ["initiated_by"],
            unique=False,
        )

        batch_op.create_foreign_key(
            "fk_attendance_events_initiated_by_users",
            "users",
            ["initiated_by"],
            ["id"],
        )


def downgrade():

    with op.batch_alter_table(
        "attendance_events",
        schema=None,
    ) as batch_op:

        batch_op.drop_constraint(
            "fk_attendance_events_initiated_by_users",
            type_="foreignkey",
        )

        batch_op.drop_index(
            "ix_attendance_events_initiated_by"
        )

        batch_op.drop_column("initiated_by")
