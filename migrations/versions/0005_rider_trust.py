"""rider trust: document photos, appeals, prefer-female-rider

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user') as batch:
        batch.add_column(sa.Column('prefers_female_rider', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        'rider_document',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('rider_id', sa.Integer(), sa.ForeignKey('rider_profile.id'), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('data', sa.LargeBinary(), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('rider_id', 'kind', name='uq_rider_document_kind'),
    )
    op.create_index('ix_rider_document_rider_id', 'rider_document', ['rider_id'])
    op.create_table(
        'appeal',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('rider_id', sa.Integer(), sa.ForeignKey('rider_profile.id'), nullable=False),
        sa.Column('message', sa.String(length=1000), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('reply', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=True),
    )
    op.create_index('ix_appeal_rider_id', 'appeal', ['rider_id'])


def downgrade():
    op.drop_index('ix_appeal_rider_id', table_name='appeal')
    op.drop_table('appeal')
    op.drop_index('ix_rider_document_rider_id', table_name='rider_document')
    op.drop_table('rider_document')
    with op.batch_alter_table('user') as batch:
        batch.drop_column('prefers_female_rider')
