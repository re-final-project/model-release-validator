"""Run separately against a disposable PostgreSQL database, never production."""
import os
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app import main, jobs, models, deployments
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

@pytest.mark.skipif(not os.getenv('TEST_POSTGRES_URL'), reason='TEST_POSTGRES_URL not configured')
def test_postgres_activation_replay_and_concurrent_rollback(monkeypatch):
    engine = create_engine(os.environ['TEST_POSTGRES_URL'])
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine,expire_on_commit=False)
    monkeypatch.setattr(main,'Session',factory)
    monkeypatch.setenv('REVIEWER_TOKENS','{"test-secret":"alice"}')
    with factory.begin() as db:
        db.add_all([models.Model(id=v,digest=v*64,kind='ridge' if v=='b' else 'xgboost') for v in ('b','c','n')])
        db.add(models.Dataset(id='d',digest='d'*64,rows=6))
        db.flush()
        for ident,baseline,candidate in [('e1','b','c'),('e2','c','n')]:
            db.add(models.Evaluation(id=ident,key=ident,fingerprint='f'*64,baseline_id=baseline,candidate_id=candidate,dataset_id='d',snapshot={'family':'brain-age'},result={'passed':True},status='approved'))
            db.flush()
            db.add(models.Decision(id='decision-'+ident,evaluation_id=ident,action='approve',reviewer='alice',reason='fixed PostgreSQL test fixture'))
    deployments.initialize(factory,version='b')
    path='/deployments/brain-age/demo'
    auth={'Authorization':'Bearer test-secret'}
    with TestClient(main.app) as client:
        def activate():
            return client.post(path+'/activate',json=dict(evaluation_id='e1',expected_active_version='b',expected_revision=1,reason='fixture activation'),headers={**auth,'Idempotency-Key':'same-key'})
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:activate(),range(2)))
        assert [r.status_code for r in results] == [200,200]
        assert results[0].json() == results[1].json()
        def change(action):
            body=dict(expected_active_version='c',expected_revision=2,reason='concurrent fixture change')
            if action=='activate':
                body['evaluation_id']='e2'
            return client.post(path+'/'+action,json=body,headers={**auth,'Idempotency-Key':action})
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(change,['activate','rollback']))
        assert sorted(r.status_code for r in results) == [200,409]
        history=client.get(path+'/history').json()
        state=client.get(path).json()
        assert len(history)==3 and state['revision']==3
        assert state['active_version']==history[-1]['to_version']
    Base.metadata.drop_all(engine)
    engine.dispose()
