"""safety: check-in, live location, contact confirmation, ratings

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user') as batch:
        batch.add_column(sa.Column('emergency_token', sa.String(length=40), nullable=True))
        batch.add_column(sa.Column('emergency_confirmed_at', sa.DateTime(), nullable=True))
        batch.create_unique_constraint('uq_user_emergency_token', ['emergency_token'])
    with op.batch_alter_table('trip') as batch:
        batch.add_column(sa.Column('expected_minutes', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('check_in_due_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('overdue_alert_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('live_lat', sa.Float(), nullable=True))
        batch.add_column(sa.Column('live_lng', sa.Float(), nullable=True))
        batch.add_column(sa.Column('live_at', sa.DateTime(), nullable=True))
    op.create_table(
        'trip_alert',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('trip_id', sa.Integer(), sa.ForeignKey('trip.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_trip_alert_trip_id', 'trip_alert', ['trip_id'])
    op.create_table(
        'rating',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('trip_id', sa.Integer(), sa.ForeignKey('trip.id'), nullable=False),
        sa.Column('rater_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('ratee_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('stars', sa.Integer(), nullable=False),
        sa.Column('comment', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.UniqueConstraint('trip_id', 'rater_id', name='uq_rating_trip_rater'),
    )
    op.create_index('ix_rating_ratee_id', 'rating', ['ratee_id'])


def downgrade():
    op.drop_table('rating')
    op.drop_table('trip_alert')
    with op.batch_alter_table('trip') as batch:
        for column in ('live_at', 'live_lng', 'live_lat', 'overdue_alert_at', 'check_in_due_at', 'expected_minutes'):
            batch.drop_column(column)
    with op.batch_alter_table('user') as batch:
        batch.drop_constraint('uq_user_emergency_token', type_='unique')
        batch.drop_column('emergency_confirmed_at')
        batch.drop_column('emergency_token')
