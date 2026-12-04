
"""Add attendance scheduling and absence tracking

Revision ID: e45051cadfda
Revises: fe9d2b436172
Create Date: 2026-12-04 12:12:21.777870
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e45051cadfda"
down_revision = "fe9d2b436172"
branch_labels = None
depends_on = None


def upgrade():

    # --------------------------------------------------------
    # ATTENDANCE EVENTS
    # --------------------------------------------------------
    with op.batch_alter_table("attendance_events") as batch_op:
        batch_op.add_column(
            sa.Column("notes", sa.Text(), nullable=True)
        )

    # --------------------------------------------------------
    # ATTENDANCE RECORDS
    # --------------------------------------------------------
    with op.batch_alter_table("attendance_records") as batch_op:
        batch_op.add_column(
            sa.Column("arrival_status", sa.String(length=20), nullable=True)
        )

        batch_op.add_column(
            sa.Column("absence_reason", sa.Text(), nullable=True)
        )

        batch_op.add_column(
            sa.Column("absence_marked_by", sa.Integer(), nullable=True)
        )

        batch_op.add_column(
            sa.Column(
                "absence_marked_at",
                sa.DateTime(timezone=True),
                nullable=True
            )
        )

        batch_op.create_foreign_key(
            "fk_attendance_records_absence_marked_by_users",
            "users",
            ["absence_marked_by"],
            ["id"]
        )

    # Preserve existing punctuality information.
    op.execute(
        sa.text("""
            UPDATE attendance_records
            SET arrival_status = status
            WHERE status IN ('present', 'late')
              AND arrival_status IS NULL
        """)
    )

    # --------------------------------------------------------
    # ATTENDANCE SHIFTS
    # --------------------------------------------------------
    # Add as nullable first so existing rows remain valid.
    with op.batch_alter_table("attendance_shifts") as batch_op:
        batch_op.add_column(
            sa.Column("working_days", sa.JSON(), nullable=True)
        )

    # Existing shifts receive an empty working-days list.
    op.execute(
        sa.text("""
            UPDATE attendance_shifts
            SET working_days = '[]'
            WHERE working_days IS NULL
        """)
    )

    # Enforce NOT NULL after backfilling existing records.
    with op.batch_alter_table("attendance_shifts") as batch_op:
        batch_op.alter_column(
            "working_days",
            existing_type=sa.JSON(),
            nullable=False
        )

    # --------------------------------------------------------
    # STAFF SHIFT ASSIGNMENTS
    # --------------------------------------------------------
    with op.batch_alter_table("staff_shift_assignments") as batch_op:
        batch_op.add_column(
            sa.Column("branch_id", sa.Integer(), nullable=True)
        )

        batch_op.create_index(
            "ix_staff_shift_assignments_branch_id",
            ["branch_id"],
            unique=False
        )

        batch_op.create_foreign_key(
            "fk_staff_shift_assignments_branch_id_branches",
            "branches",
            ["branch_id"],
            ["id"]
        )


def downgrade():

    # --------------------------------------------------------
    # STAFF SHIFT ASSIGNMENTS
    # --------------------------------------------------------
    with op.batch_alter_table("staff_shift_assignments") as batch_op:
        batch_op.drop_constraint(
            "fk_staff_shift_assignments_branch_id_branches",
            type_="foreignkey"
        )

        batch_op.drop_index(
            "ix_staff_shift_assignments_branch_id"
        )

        batch_op.drop_column("branch_id")

    # --------------------------------------------------------
    # ATTENDANCE SHIFTS
    # --------------------------------------------------------
    with op.batch_alter_table("attendance_shifts") as batch_op:
        batch_op.drop_column("working_days")

    # --------------------------------------------------------
    # ATTENDANCE RECORDS
    # --------------------------------------------------------
    with op.batch_alter_table("attendance_records") as batch_op:
        batch_op.drop_constraint(
            "fk_attendance_records_absence_marked_by_users",
            type_="foreignkey"
        )

        batch_op.drop_column("absence_marked_at")
        batch_op.drop_column("absence_marked_by")
        batch_op.drop_column("absence_reason")
        batch_op.drop_column("arrival_status")

    # --------------------------------------------------------
    # ATTENDANCE EVENTS
    # --------------------------------------------------------
    with op.batch_alter_table("attendance_events") as batch_op:
        batch_op.drop_column("notes")
