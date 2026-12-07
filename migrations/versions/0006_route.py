"""trip destination point and estimated route distance

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('trip') as batch:
        batch.add_column(sa.Column('dest_lat', sa.Float(), nullable=True))
        batch.add_column(sa.Column('dest_lng', sa.Float(), nullable=True))
        batch.add_column(sa.Column('route_km', sa.Float(), nullable=True))


def downgrade():
    with op.batch_alter_table('trip') as batch:
        batch.drop_column('route_km')
        batch.drop_column('dest_lng')
        batch.drop_column('dest_lat')
