"""Atomic active-version changes. Callers provide the existing DB session factory."""
import uuid
from datetime import timezone
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from .idempotency import request_fingerprint
from .models import ActiveModel, ModelChange, Model, Evaluation, Decision

def change_result(row):
    timestamp = row.created_at
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {**{name: getattr(row, name) for name in (
        'id', 'family', 'environment', 'revision', 'from_version', 'to_version',
        'actor', 'reason', 'change_type', 'evaluation_id', 'rollback_of_id',
    )}, 'created_at': timestamp.isoformat()}

def active_result(row):
    return dict(family=row.family, environment=row.environment,
                active_version=row.version_id, revision=row.revision)

def _existing(db, key, fingerprint):
    row = db.scalar(select(ModelChange).where(ModelChange.key == key))
    if row and row.fingerprint != fingerprint:
        raise HTTPException(409, 'key reused with different model change request')
    return row

def initialize(factory, *, family='brain-age', environment='demo', version='ridge-v1'):
    """CLI-only bootstrap. Repeated startup never resets an existing deployment."""
    try:
        with factory.begin() as db:
            row = db.get(ActiveModel, (family, environment))
            if row:
                return active_result(row)
            model = db.get(Model, version)
            if not model or model.family != family:
                raise ValueError('bootstrap baseline must be registered in the model family')
            row = ActiveModel(family=family, environment=environment, version_id=version, revision=1)
            db.add(row)
            db.flush()
            db.add(ModelChange(
                id=str(uuid.uuid4()), family=family, environment=environment,
                revision=1, from_version=None, to_version=version,
                actor='system:demo-bootstrap', reason='Initial Ridge baseline via app.bootstrap',
                change_type='initialize',
            ))
            db.flush()
            return active_result(row)
    except IntegrityError:
        # Concurrent initializers may race on the deployment's composite PK.
        with factory() as db:
            row = db.get(ActiveModel, (family, environment))
            if row is None:
                raise
            return active_result(row)

def change(factory, *, family, environment, action, body, key, actor):
    fingerprint = request_fingerprint(dict(family=family, environment=environment,
                                          action=action, actor=actor, **body))
    try:
        with factory.begin() as db:
            previous = _existing(db, key, fingerprint)
            if previous:
                return change_result(previous)
            state = db.scalar(select(ActiveModel).where(
                ActiveModel.family == family, ActiveModel.environment == environment,
            ).with_for_update())
            if state is None:
                raise HTTPException(404, 'model family/environment is not initialized')
            # Under READ COMMITTED another same-key transaction may have completed
            # while this request waited for the deployment row lock.
            previous = _existing(db, key, fingerprint)
            if previous:
                return change_result(previous)
            if state.version_id != body['expected_active_version'] or state.revision != body['expected_revision']:
                raise HTTPException(409, 'active version or revision changed; refresh active model')
            source = None
            if action == 'activate':
                evaluation = db.get(Evaluation, body['evaluation_id'])
                decision = db.scalar(select(Decision).where(
                    Decision.evaluation_id == body['evaluation_id'], Decision.action == 'approve',
                ))
                if not evaluation or evaluation.status != 'approved' or decision is None or not (evaluation.result or {}).get('passed'):
                    raise HTTPException(409, 'a completed approved passing evaluation is required')
                baseline = db.get(Model, evaluation.baseline_id)
                candidate = db.get(Model, evaluation.candidate_id)
                if baseline.family != family or candidate.family != family or evaluation.snapshot.get('family', family) != family:
                    raise HTTPException(409, 'evaluation belongs to a different model family')
                if evaluation.baseline_id != state.version_id:
                    raise HTTPException(409, 'evaluation baseline differs from active model')
                target, evaluation_id = evaluation.candidate_id, evaluation.id
            else:
                source = db.scalar(select(ModelChange).where(
                    ModelChange.family == family, ModelChange.environment == environment,
                    ModelChange.revision == state.revision,
                ))
                if source is None or source.to_version != state.version_id or source.from_version is None:
                    raise HTTPException(409, 'no previous active version to restore')
                target, evaluation_id = source.from_version, source.evaluation_id
            if target == state.version_id:
                raise HTTPException(409, 'model version is already active')
            old_version, old_revision = state.version_id, state.revision
            # PostgreSQL row lock is primary; CAS also protects SQLite and guards
            # stale writes. Revision prevents ABA after activate -> rollback.
            changed = db.execute(update(ActiveModel).where(
                ActiveModel.family == family, ActiveModel.environment == environment,
                ActiveModel.version_id == old_version, ActiveModel.revision == old_revision,
            ).values(version_id=target, revision=old_revision + 1)).rowcount
            if changed != 1:
                raise HTTPException(409, 'concurrent model change; refresh active model')
            row = ModelChange(
                id=str(uuid.uuid4()), family=family, environment=environment,
                revision=old_revision + 1, from_version=old_version, to_version=target,
                actor=actor, reason=body['reason'], change_type=action,
                evaluation_id=evaluation_id, rollback_of_id=source.id if source else None,
                key=key, fingerprint=fingerprint,
            )
            db.add(row)
            db.flush()
            return change_result(row)
    except (IntegrityError, HTTPException):
        # A same-key race can lose a unique constraint or a SQLite CAS. Once
        # the transaction is rolled back, return the committed original result.
        with factory() as db:
            previous = _existing(db, key, fingerprint)
            if previous:
                return change_result(previous)
        raise
