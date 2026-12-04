
"""Create missing company memberships for existing users.

Revision ID: ed74ca9fb3a1
Revises: 017ad00d1f35
Create Date: 2026-12-01 22:47:19.618669
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "ed74ca9fb3a1"
down_revision = "017ad00d1f35"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()

    connection.execute(
        sa.text("""
            INSERT INTO company_memberships (
                company_id,
                user_id,
                is_owner,
                status,
                joined_at,
                created_at
            )
            SELECT
                u.company_id,
                u.id,
                FALSE,
                'active',
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            FROM users AS u
            WHERE u.company_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM company_memberships AS cm
                  WHERE cm.company_id = u.company_id
                    AND cm.user_id = u.id
              )
        """)
    )


def downgrade():
    # Intentionally preserve the memberships created by this migration.
    # Removing them could delete valid company memberships.
    pass
