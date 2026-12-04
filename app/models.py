from datetime import datetime, timezone
from sqlalchemy import String, JSON, ForeignKey, ForeignKeyConstraint, DateTime, Integer, UniqueConstraint, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base

def now():
    return datetime.now(timezone.utc)

class Model(Base):
    __tablename__ = 'models'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(30))
    family: Mapped[str] = mapped_column(String(80), default='brain-age', server_default='brain-age')

class Dataset(Base):
    __tablename__ = 'datasets'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    rows: Mapped[int] = mapped_column(Integer)

class Evaluation(Base):
    __tablename__ = 'evaluations'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    baseline_id: Mapped[str] = mapped_column(ForeignKey('models.id'))
    candidate_id: Mapped[str] = mapped_column(ForeignKey('models.id'))
    dataset_id: Mapped[str] = mapped_column(ForeignKey('datasets.id'))
    snapshot: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), default='queued')
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Outbox(Base):
    __tablename__ = 'outbox'
    evaluation_id: Mapped[str] = mapped_column(ForeignKey('evaluations.id'), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_sent: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class Decision(Base):
    __tablename__ = 'decisions'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey('evaluations.id'), unique=True)
    action: Mapped[str] = mapped_column(String(20))
    reviewer: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class Audit(Base):
    __tablename__ = 'audits'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    decision_id: Mapped[str] = mapped_column(ForeignKey('decisions.id'), unique=True)
    event: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

class ActiveModel(Base):
    __tablename__ = 'active_models'
    __table_args__ = (CheckConstraint('revision >= 1', name='ck_active_revision'),)
    family: Mapped[str] = mapped_column(String(80), primary_key=True)
    environment: Mapped[str] = mapped_column(String(80), primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey('models.id'))
    revision: Mapped[int] = mapped_column(Integer)

class ModelChange(Base):
    __tablename__ = 'model_changes'
    __table_args__ = (
        ForeignKeyConstraint(['family', 'environment'], ['active_models.family', 'active_models.environment']),
        UniqueConstraint('family', 'environment', 'revision', name='uq_change_revision'),
        CheckConstraint("change_type IN ('initialize', 'activate', 'rollback')", name='ck_change_type'),
        CheckConstraint('revision >= 1', name='ck_change_revision'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    family: Mapped[str] = mapped_column(String(80))
    environment: Mapped[str] = mapped_column(String(80))
    revision: Mapped[int] = mapped_column(Integer)
    from_version: Mapped[str | None] = mapped_column(ForeignKey('models.id'), nullable=True)
    to_version: Mapped[str] = mapped_column(ForeignKey('models.id'))
    actor: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(1000))
    change_type: Mapped[str] = mapped_column(String(20))
    evaluation_id: Mapped[str | None] = mapped_column(ForeignKey('evaluations.id'), nullable=True)
    rollback_of_id: Mapped[str | None] = mapped_column(ForeignKey('model_changes.id'), nullable=True)
    key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
