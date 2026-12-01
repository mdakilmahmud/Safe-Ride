"""staff roles

Lets the admin make a user a moderator or support agent.

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('user', sa.Column('staff_role', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('user') as batch:
        batch.drop_column('staff_role')
