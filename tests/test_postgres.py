"""Run separately against a disposable PostgreSQL database, never production."""
import os
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app import main, jobs, models
from fastapi.testclient import TestClient
import numpy as np

@pytest.mark.skipif(not os.getenv('TEST_POSTGRES_URL'), reason='TEST_POSTGRES_URL not configured')
def test_postgres_duplicate_workers_and_decisions(monkeypatch):
    engine = create_engine(os.environ['TEST_POSTGRES_URL'])
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(main, 'Session', factory)
    monkeypatch.setattr(jobs, 'Session', factory)
    monkeypatch.setattr(jobs, 'enqueue', lambda _: None)
    monkeypatch.setenv('MIN_SAMPLES','2')
    monkeypatch.setenv('REVIEWER_TOKENS','{"test-secret":"alice"}')
    with factory.begin() as db:
        db.add_all([models.Model(id='b',digest='b'*64,kind='ridge'),models.Model(id='c',digest='c'*64,kind='xgboost'),models.Dataset(id='d',digest='d'*64,rows=6)])
    y = np.array([25.,30.,45.,50.,65.,70.])
    calls = []
    def predict(snapshot):
        import time
        calls.append(1)
        time.sleep(.1)
        return y,y+2,y+1
    monkeypatch.setattr(jobs,'predictions',predict)
    with TestClient(main.app) as client:
        body = dict(baseline_id='b',candidate_id='c',dataset_id='d')
        with ThreadPoolExecutor(2) as pool:
            requests = list(pool.map(lambda _: client.post('/evaluations',json=body,headers={'Idempotency-Key':'parallel'}),range(2)))
        assert all(r.status_code == 202 for r in requests)
        assert requests[0].json() == requests[1].json()
        ident = requests[0].json()['id']
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(jobs.execute,[ident,ident]))
        assert len(calls) == 1
        with ThreadPoolExecutor(2) as pool:
            decisions = list(pool.map(lambda action:client.post(f'/evaluations/{ident}/decision',json={'action':action,'reason':'review'},headers={'Authorization':'Bearer test-secret'}),['approve','reject']))
        assert sorted(r.status_code for r in decisions) == [200,409]
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(models.Decision)) == 1
            assert db.scalar(select(func.count()).select_from(models.Audit)) == 1
    Base.metadata.drop_all(engine)
    engine.dispose()
