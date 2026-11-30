"""accounts, trips and safety

Adds rider verification, trip confirmation and sharing, incident reports, emergency contacts,
login lockout, and moves profile photos into the database.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()

    # Clean legacy rows that would break the new unique constraints.
    taken = {email for (email,) in conn.execute(sa.text('SELECT email FROM "user"'))}
    for user_id, email in conn.execute(sa.text('SELECT id, email FROM "user" ORDER BY id')).fetchall():
        lowered = email.lower()
        # When two old accounts differ only by capitalisation, the oldest gets the lower-case address.
        if lowered != email and lowered not in taken:
            conn.execute(sa.text('UPDATE "user" SET email = :email WHERE id = :id'), {'email': lowered, 'id': user_id})
            taken.add(lowered)
    conn.execute(sa.text(
        'UPDATE rider_profile SET plate_number = plate_number || \'-dup\' || id WHERE id NOT IN ('
        'SELECT keep FROM (SELECT min(id) AS keep FROM rider_profile '
        'GROUP BY plate_area, plate_category, plate_number) AS firsts)'
    ))

    op.create_table(
        'incident_report',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('trip_id', sa.Integer(), nullable=False),
        sa.Column('reporter_id', sa.Integer(), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('description', sa.String(length=2000), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['reporter_id'], ['user.id']),
        sa.ForeignKeyConstraint(['trip_id'], ['trip.id']),
        sa.PrimaryKeyConstraint('id'),
    )

    with op.batch_alter_table('passenger_profile', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_passenger_profile_user_id', ['user_id'])

    with op.batch_alter_table('rider_profile', schema=None) as batch_op:
        batch_op.add_column(sa.Column('license_number', sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column('nid_number', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'))
        batch_op.add_column(sa.Column('reviewed_at', sa.DateTime(), nullable=True))
        batch_op.alter_column('plate_area', existing_type=sa.VARCHAR(length=50), nullable=True)
        batch_op.alter_column('plate_category', existing_type=sa.VARCHAR(length=10), nullable=True)
        batch_op.alter_column('plate_number', existing_type=sa.VARCHAR(length=20), nullable=True)
        batch_op.create_unique_constraint('uq_rider_plate', ['plate_area', 'plate_category', 'plate_number'])
        batch_op.create_unique_constraint('uq_rider_profile_user_id', ['user_id'])

    with op.batch_alter_table('trip', schema=None) as batch_op:
        batch_op.add_column(sa.Column('share_token', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('passenger_user_id', sa.Integer(), nullable=True))
        # Trips that already exist were never confirmed by a rider, so they are marked 'legacy'.
        batch_op.add_column(sa.Column('status', sa.String(length=20), nullable=False, server_default='legacy'))
        batch_op.add_column(sa.Column('confirmed_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('ended_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('sos_at', sa.DateTime(), nullable=True))
        batch_op.alter_column('fare', existing_type=sa.FLOAT(), type_=sa.Numeric(precision=10, scale=2),
                              existing_nullable=False)
        batch_op.create_index('ix_trip_passenger_user_id', ['passenger_user_id'], unique=False)
        batch_op.create_unique_constraint('uq_trip_share_token', ['share_token'])
        batch_op.create_foreign_key('fk_trip_passenger_user_id', 'user', ['passenger_user_id'], ['id'])

    with op.batch_alter_table('trip', schema=None) as batch_op:
        batch_op.alter_column('status', existing_type=sa.String(length=20), existing_nullable=False,
                              server_default=None)

    conn.execute(sa.text("UPDATE \"user\" SET account_status = 'active' WHERE account_status IS NULL"))
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('photo_data', sa.LargeBinary(), nullable=True))
        batch_op.add_column(sa.Column('photo_updated_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('otp_attempts', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('failed_logins', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('locked_until', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('emergency_name', sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column('emergency_phone', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('emergency_email', sa.String(length=150), nullable=True))
        batch_op.alter_column('account_status', existing_type=sa.VARCHAR(length=20), nullable=False)
        batch_op.create_unique_constraint('uq_user_phone', ['phone'])
        # Old photos lived on local disk, which hosts like Render wipe; the file names are useless now.
        batch_op.drop_column('profile_photo')


def downgrade():
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('profile_photo', sa.VARCHAR(length=200), nullable=True))
        batch_op.drop_constraint('uq_user_phone', type_='unique')
        batch_op.alter_column('account_status', existing_type=sa.VARCHAR(length=20), nullable=True)
        for column in ('emergency_email', 'emergency_phone', 'emergency_name', 'locked_until',
                       'failed_logins', 'otp_attempts', 'photo_updated_at', 'photo_data'):
            batch_op.drop_column(column)

    with op.batch_alter_table('trip', schema=None) as batch_op:
        batch_op.drop_constraint('fk_trip_passenger_user_id', type_='foreignkey')
        batch_op.drop_constraint('uq_trip_share_token', type_='unique')
        batch_op.drop_index('ix_trip_passenger_user_id')
        batch_op.alter_column('fare', existing_type=sa.Numeric(precision=10, scale=2), type_=sa.FLOAT(),
                              existing_nullable=False)
        for column in ('sos_at', 'ended_at', 'confirmed_at', 'status', 'passenger_user_id', 'share_token'):
            batch_op.drop_column(column)

    with op.batch_alter_table('rider_profile', schema=None) as batch_op:
        batch_op.drop_constraint('uq_rider_profile_user_id', type_='unique')
        batch_op.drop_constraint('uq_rider_plate', type_='unique')
        for column in ('reviewed_at', 'status', 'nid_number', 'license_number'):
            batch_op.drop_column(column)

    with op.batch_alter_table('passenger_profile', schema=None) as batch_op:
        batch_op.drop_constraint('uq_passenger_profile_user_id', type_='unique')

    op.drop_table('incident_report')
