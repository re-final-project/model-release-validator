"""Initial immutable schema."""
from alembic import op
import sqlalchemy as sa
revision = '0001'
down_revision = None

def upgrade():
    op.create_table('models', sa.Column('id', sa.String(80), primary_key=True), sa.Column('digest', sa.String(64), nullable=False), sa.Column('kind', sa.String(30), nullable=False))
    op.create_table('datasets', sa.Column('id', sa.String(80), primary_key=True), sa.Column('digest', sa.String(64), nullable=False), sa.Column('rows', sa.Integer, nullable=False))
    op.create_table('evaluations', sa.Column('id', sa.String(36), primary_key=True), sa.Column('key', sa.String(200), unique=True, nullable=False), sa.Column('fingerprint', sa.String(64), nullable=False), sa.Column('baseline_id', sa.String(80), sa.ForeignKey('models.id'), nullable=False), sa.Column('candidate_id', sa.String(80), sa.ForeignKey('models.id'), nullable=False), sa.Column('dataset_id', sa.String(80), sa.ForeignKey('datasets.id'), nullable=False), sa.Column('snapshot', sa.JSON, nullable=False), sa.Column('status', sa.String(30), nullable=False), sa.Column('result', sa.JSON), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('outbox', sa.Column('evaluation_id', sa.String(36), sa.ForeignKey('evaluations.id'), primary_key=True), sa.Column('attempts', sa.Integer, nullable=False), sa.Column('last_error', sa.String(1000)), sa.Column('last_sent', sa.DateTime(timezone=True)))
    op.create_table('decisions', sa.Column('id', sa.String(36), primary_key=True), sa.Column('evaluation_id', sa.String(36), sa.ForeignKey('evaluations.id'), nullable=False, unique=True), sa.Column('action', sa.String(20), nullable=False), sa.Column('reviewer', sa.String(100), nullable=False), sa.Column('reason', sa.String(1000), nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('audits', sa.Column('id', sa.String(36), primary_key=True), sa.Column('decision_id', sa.String(36), sa.ForeignKey('decisions.id'), nullable=False, unique=True), sa.Column('event', sa.JSON, nullable=False), sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))

def downgrade():
    for name in ('audits', 'decisions', 'outbox', 'evaluations', 'datasets', 'models'):
        op.drop_table(name)
