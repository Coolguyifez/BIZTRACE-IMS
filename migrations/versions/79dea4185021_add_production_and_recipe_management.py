
"""Add production and recipe management

Revision ID: 79dea4185021
Revises: 44865a8c06fd
Create Date: 2026-11-24 16:01:29.053635
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '79dea4185021'
down_revision = '44865a8c06fd'
branch_labels = None
depends_on = None


def upgrade():
    # Unit conversions
    op.create_table(
        'unit_conversions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('from_unit', sa.String(length=30), nullable=False),
        sa.Column('to_unit', sa.String(length=30), nullable=False),
        sa.Column('conversion_factor', sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            'conversion_factor > 0',
            name='ck_unit_conversion_positive'
        ),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'company_id',
            'from_unit',
            'to_unit',
            name='uq_company_unit_conversion'
        )
    )

    with op.batch_alter_table('unit_conversions', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_unit_conversions_company_id'),
            ['company_id'],
            unique=False
        )

    # Product recipes
    op.create_table(
        'product_recipes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('branch_id', sa.Integer(), nullable=False),
        sa.Column('finished_product_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('output_quantity', sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column('instructions', sa.Text(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            'output_quantity > 0',
            name='ck_recipe_output_positive'
        ),
        sa.ForeignKeyConstraint(['branch_id'], ['branches.id']),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.ForeignKeyConstraint(['finished_product_id'], ['products.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'branch_id',
            'finished_product_id',
            name='uq_branch_finished_product_recipe'
        )
    )

    with op.batch_alter_table('product_recipes', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_product_recipes_branch_id'),
            ['branch_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_product_recipes_company_id'),
            ['company_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_product_recipes_finished_product_id'),
            ['finished_product_id'],
            unique=False
        )

    # Production batches
    op.create_table(
        'production_batches',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('branch_id', sa.Integer(), nullable=False),
        sa.Column('recipe_id', sa.Integer(), nullable=True),
        sa.Column('finished_product_id', sa.Integer(), nullable=False),
        sa.Column('batch_number', sa.String(length=80), nullable=False),
        sa.Column('production_date', sa.DateTime(), nullable=False),
        sa.Column('output_quantity', sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column('total_material_cost', sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column('unit_production_cost', sa.Numeric(precision=16, scale=4), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('confirmed_by', sa.Integer(), nullable=True),
        sa.Column('confirmed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            'output_quantity > 0',
            name='ck_production_output_positive'
        ),
        sa.CheckConstraint(
            'total_material_cost >= 0',
            name='ck_production_cost_nonnegative'
        ),
        sa.ForeignKeyConstraint(['branch_id'], ['branches.id']),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id']),
        sa.ForeignKeyConstraint(['confirmed_by'], ['users.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.ForeignKeyConstraint(['finished_product_id'], ['products.id']),
        sa.ForeignKeyConstraint(['recipe_id'], ['product_recipes.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'company_id',
            'batch_number',
            name='uq_company_production_batch_number'
        )
    )

    with op.batch_alter_table('production_batches', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_production_batches_branch_id'),
            ['branch_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_production_batches_company_id'),
            ['company_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_production_batches_finished_product_id'),
            ['finished_product_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_production_batches_recipe_id'),
            ['recipe_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_production_batches_status'),
            ['status'],
            unique=False
        )

    # Recipe items
    op.create_table(
        'recipe_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('recipe_id', sa.Integer(), nullable=False),
        sa.Column('material_product_id', sa.Integer(), nullable=False),
        sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column('notes', sa.String(length=250), nullable=True),
        sa.CheckConstraint(
            'quantity > 0',
            name='ck_recipe_item_quantity_positive'
        ),
        sa.ForeignKeyConstraint(['material_product_id'], ['products.id']),
        sa.ForeignKeyConstraint(['recipe_id'], ['product_recipes.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'recipe_id',
            'material_product_id',
            name='uq_recipe_material'
        )
    )

    with op.batch_alter_table('recipe_items', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_recipe_items_material_product_id'),
            ['material_product_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_recipe_items_recipe_id'),
            ['recipe_id'],
            unique=False
        )

    # Production batch items
    op.create_table(
        'production_batch_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('batch_id', sa.Integer(), nullable=False),
        sa.Column('material_product_id', sa.Integer(), nullable=False),
        sa.Column('quantity_consumed', sa.Numeric(precision=14, scale=3), nullable=False),
        sa.Column('material_name', sa.String(length=150), nullable=False),
        sa.Column('material_unit', sa.String(length=30), nullable=False),
        sa.Column('unit_cost', sa.Numeric(precision=16, scale=4), nullable=False),
        sa.Column('total_cost', sa.Numeric(precision=16, scale=2), nullable=False),
        sa.CheckConstraint(
            'quantity_consumed > 0',
            name='ck_batch_item_quantity_positive'
        ),
        sa.CheckConstraint(
            'unit_cost >= 0',
            name='ck_batch_item_unit_cost_nonnegative'
        ),
        sa.ForeignKeyConstraint(['batch_id'], ['production_batches.id']),
        sa.ForeignKeyConstraint(['material_product_id'], ['products.id']),
        sa.PrimaryKeyConstraint('id')
    )

    with op.batch_alter_table('production_batch_items', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_production_batch_items_batch_id'),
            ['batch_id'],
            unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_production_batch_items_material_product_id'),
            ['material_product_id'],
            unique=False
        )

    # Enable production for companies by default.
    # PostgreSQL requires a Boolean default, not integer 0.
    with op.batch_alter_table('companies', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'production_enabled',
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False
            )
        )

    # Product classification
    with op.batch_alter_table('products', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'classification',
                sa.String(length=30),
                server_default='standard',
                nullable=False
            )
        )
        batch_op.create_index(
            batch_op.f('ix_products_classification'),
            ['classification'],
            unique=False
        )


def downgrade():
    # Remove product classification
    with op.batch_alter_table('products', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_products_classification')
        )
        batch_op.drop_column('classification')

    # Remove company production setting
    with op.batch_alter_table('companies', schema=None) as batch_op:
        batch_op.drop_column('production_enabled')

    # Remove production batch items
    with op.batch_alter_table('production_batch_items', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_production_batch_items_material_product_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_production_batch_items_batch_id')
        )

    op.drop_table('production_batch_items')

    # Remove recipe items
    with op.batch_alter_table('recipe_items', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_recipe_items_recipe_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_recipe_items_material_product_id')
        )

    op.drop_table('recipe_items')

    # Remove production batches
    with op.batch_alter_table('production_batches', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_production_batches_status')
        )
        batch_op.drop_index(
            batch_op.f('ix_production_batches_recipe_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_production_batches_finished_product_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_production_batches_company_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_production_batches_branch_id')
        )

    op.drop_table('production_batches')

    # Remove product recipes
    with op.batch_alter_table('product_recipes', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_product_recipes_finished_product_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_product_recipes_company_id')
        )
        batch_op.drop_index(
            batch_op.f('ix_product_recipes_branch_id')
        )

    op.drop_table('product_recipes')

    # Remove unit conversions
    with op.batch_alter_table('unit_conversions', schema=None) as batch_op:
        batch_op.drop_index(
            batch_op.f('ix_unit_conversions_company_id')
        )

    op.drop_table('unit_conversions')
