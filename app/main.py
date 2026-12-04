import json
import os
import secrets
import uuid
from typing import Literal
from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from .db import Session
from .models import Model, Dataset, Evaluation, Outbox, Decision, Audit, ActiveModel, ModelChange
from . import artifacts, jobs, deployments
from .idempotency import request_fingerprint

app = FastAPI(title='Model Release Validator', version='1.0.0')
bearer = HTTPBearer(auto_error=False)

def reviewer(auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
    # Map secret credentials to server-owned identities; no client identity field.
    credentials = json.loads(os.getenv('REVIEWER_TOKENS', '{}'))
    if auth:
        for token, identity in credentials.items():
            if secrets.compare_digest(auth.credentials, token):
                return identity
    raise HTTPException(403, 'reviewer credentials required')

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')

class Registration(Strict):
    version: str = Field(min_length=1, max_length=80)

class Request(Strict):
    baseline_id: str = Field(max_length=80)
    candidate_id: str = Field(max_length=80)
    dataset_id: str = Field(max_length=80)

class Verdict(Strict):
    action: Literal['approve', 'reject']
    reason: str = Field(min_length=1, max_length=1000)

class ModelChangeRequest(Strict):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    expected_active_version: str = Field(min_length=1, max_length=80)
    expected_revision: int = Field(ge=1, description='Revision returned by active-model GET; prevents stale requests after rollback')
    reason: str = Field(min_length=1, max_length=1000)

class ActivationRequest(ModelChangeRequest):
    evaluation_id: str = Field(min_length=1, max_length=36)

def policy():
    value = dict(age_bins=json.loads(os.getenv('AGE_BINS', '[[18,40],[40,60],[60,90]]')), min_samples=int(os.getenv('MIN_SAMPLES', '20')), overall_tolerance=float(os.getenv('OVERALL_TOLERANCE', '0')), group_tolerance=float(os.getenv('GROUP_TOLERANCE', '0.5')))
    bins = value['age_bins']
    if not bins or any(a >= b for a, b in bins) or any(bins[i][1] != bins[i+1][0] for i in range(len(bins)-1)) or value['min_samples'] < 1 or value['overall_tolerance'] < 0 or value['group_tolerance'] < 0:
        raise ValueError('invalid evaluation policy')
    return value

@app.get('/catalog')
def catalog():
    manifest = artifacts.catalog()
    return {k: list(v) for k, v in manifest.items()}

@app.post('/models', status_code=201)
def register_model(body: Registration):
    entry = artifacts.catalog()['models'].get(body.version)
    if not entry:
        raise HTTPException(404, 'unknown managed model')
    artifacts.verified(entry)
    with Session.begin() as db:
        row = db.get(Model, body.version)
        family = entry.get('family', 'brain-age')
        if row and (row.digest != entry['digest'] or row.family != family):
            raise HTTPException(409, 'immutable version already registered')
        if not row:
            db.add(Model(id=body.version, digest=entry['digest'], kind=entry['kind'], family=family))
    return {'id': body.version}

@app.post('/datasets', status_code=201)
def register_dataset(body: Registration):
    entry = artifacts.catalog()['datasets'].get(body.version)
    if not entry:
        raise HTTPException(404, 'unknown managed dataset')
    artifacts.verified(entry)
    with Session.begin() as db:
        row = db.get(Dataset, body.version)
        if row and row.digest != entry['digest']:
            raise HTTPException(409, 'immutable version already registered')
        if not row:
            db.add(Dataset(id=body.version, digest=entry['digest'], rows=entry['rows']))
    return {'id': body.version}

@app.post('/evaluations', status_code=202)
def request_evaluation(body: Request, idempotency_key: str = Header(min_length=1, max_length=200)):
    payload = body.model_dump()
    if body.baseline_id == body.candidate_id:
        raise HTTPException(422, 'different model versions required')
    fingerprint = request_fingerprint(payload)
    def existing(db):
        row = db.scalar(select(Evaluation).where(Evaluation.key == idempotency_key))
        if row and row.fingerprint != fingerprint:
            raise HTTPException(409, 'key reused with different request')
        return row
    try:
        with Session.begin() as db:
            row = existing(db)
            if row:
                return {'id': row.id}
            b, c, d = db.get(Model, body.baseline_id), db.get(Model, body.candidate_id), db.get(Dataset, body.dataset_id)
            if not all((b, c, d)):
                raise HTTPException(404, 'register models and dataset first')
            if b.family != c.family:
                raise HTTPException(422, 'baseline and candidate must belong to the same model family')
            ident = str(uuid.uuid4())
            snapshot = dict(**payload, family=b.family, baseline_hash=b.digest, candidate_hash=c.digest, data_hash=d.digest, data_rows=d.rows, policy=policy())
            db.add(Evaluation(id=ident, key=idempotency_key, fingerprint=fingerprint, **payload, snapshot=snapshot, status='queued'))
            db.flush()
            db.add(Outbox(evaluation_id=ident))
    except IntegrityError:
        with Session() as db:
            row = existing(db)
            if row is None:
                raise
            return {'id': row.id}
    jobs.dispatch(ident)
    return {'id': ident}

@app.get('/evaluations/{ident}')
def get_evaluation(ident: str):
    with Session() as db:
        row = db.get(Evaluation, ident)
        if not row:
            raise HTTPException(404, 'evaluation not found')
        return {k: getattr(row, k) for k in ('id', 'status', 'snapshot', 'result', 'created_at')}

@app.post('/evaluations/{ident}/decision')
def decide(ident: str, body: Verdict, identity: str = Depends(reviewer)):
    try:
        with Session.begin() as db:
            allowed = ['passed'] if body.action == 'approve' else ['passed', 'blocked', 'failed']
            changed = db.execute(update(Evaluation).where(Evaluation.id == ident, Evaluation.status.in_(allowed)).values(status='approved' if body.action == 'approve' else 'rejected')).rowcount
            if changed != 1:
                raise HTTPException(409, 'evaluation is incomplete, blocked, or already decided')
            decision_id = str(uuid.uuid4())
            db.add(Decision(id=decision_id, evaluation_id=ident, action=body.action, reviewer=identity, reason=body.reason))
            db.flush()
            db.add(Audit(id=str(uuid.uuid4()), decision_id=decision_id, event={'evaluation_id': ident, 'action': body.action, 'reviewer': identity, 'reason': body.reason}))
    except IntegrityError:
        raise HTTPException(409, 'already decided')
    return {'id': decision_id, 'action': body.action}

@app.get('/evaluations/{ident}/history')
def history(ident: str):
    with Session() as db:
        rows = db.execute(select(Decision, Audit).join(Audit, Audit.decision_id == Decision.id).where(Decision.evaluation_id == ident)).all()
        return [dict(id=d.id, action=d.action, reviewer=d.reviewer, reason=d.reason, created_at=d.created_at, audit=a.event) for d, a in rows]

@app.get('/deployments/{family}/{environment}', tags=['Active models'])
def get_active_model(family: str, environment: str):
    with Session() as db:
        state = db.get(ActiveModel, (family, environment))
        if state is None:
            raise HTTPException(404, 'model family/environment is not initialized')
        return deployments.active_result(state)

@app.post('/deployments/{family}/{environment}/activate', tags=['Active models'])
def activate_model(family: str, environment: str, body: ActivationRequest,
                   idempotency_key: str = Header(min_length=1, max_length=200),
                   identity: str = Depends(reviewer)):
    return deployments.change(Session, family=family, environment=environment,
                              action='activate', body=body.model_dump(), key=idempotency_key, actor=identity)

@app.post('/deployments/{family}/{environment}/rollback', tags=['Active models'])
def rollback_model(family: str, environment: str, body: ModelChangeRequest,
                   idempotency_key: str = Header(min_length=1, max_length=200),
                   identity: str = Depends(reviewer)):
    return deployments.change(Session, family=family, environment=environment,
                              action='rollback', body=body.model_dump(), key=idempotency_key, actor=identity)

@app.get('/deployments/{family}/{environment}/history', tags=['Active models'])
def model_change_history(family: str, environment: str):
    with Session() as db:
        if db.get(ActiveModel, (family, environment)) is None:
            raise HTTPException(404, 'model family/environment is not initialized')
        rows = db.scalars(select(ModelChange).where(
            ModelChange.family == family, ModelChange.environment == environment,
        ).order_by(ModelChange.revision))
        return [deployments.change_result(row) for row in rows]
