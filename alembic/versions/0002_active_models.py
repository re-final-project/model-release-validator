"""Environment-scoped active versions and atomic change history."""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'

def upgrade():
    # Existing managed models belong to the original brain-age task; kind is
    # still ridge/xgboost, not the model family.
    op.add_column('models', sa.Column('family', sa.String(80), nullable=False, server_default='brain-age'))
    op.create_table(
        'active_models',
        sa.Column('family', sa.String(80), primary_key=True),
        sa.Column('environment', sa.String(80), primary_key=True),
        sa.Column('version_id', sa.String(80), sa.ForeignKey('models.id'), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.CheckConstraint('revision >= 1', name='ck_active_revision'),
    )
    op.create_table(
        'model_changes',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('family', sa.String(80), nullable=False),
        sa.Column('environment', sa.String(80), nullable=False),
        sa.Column('revision', sa.Integer, nullable=False),
        sa.Column('from_version', sa.String(80), sa.ForeignKey('models.id'), nullable=True),
        sa.Column('to_version', sa.String(80), sa.ForeignKey('models.id'), nullable=False),
        sa.Column('actor', sa.String(100), nullable=False),
        sa.Column('reason', sa.String(1000), nullable=False),
        sa.Column('change_type', sa.String(20), nullable=False),
        sa.Column('evaluation_id', sa.String(36), sa.ForeignKey('evaluations.id'), nullable=True),
        sa.Column('rollback_of_id', sa.String(36), sa.ForeignKey('model_changes.id'), nullable=True),
        sa.Column('key', sa.String(200), unique=True, nullable=True),
        sa.Column('fingerprint', sa.String(64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['family', 'environment'], ['active_models.family', 'active_models.environment']),
        sa.UniqueConstraint('family', 'environment', 'revision', name='uq_change_revision'),
        sa.CheckConstraint("change_type IN ('initialize', 'activate', 'rollback')", name='ck_change_type'),
        sa.CheckConstraint('revision >= 1', name='ck_change_revision'),
    )

def downgrade():
    op.drop_table('model_changes')
    op.drop_table('active_models')
    op.drop_column('models', 'family')
