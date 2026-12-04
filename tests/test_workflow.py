from concurrent.futures import ThreadPoolExecutor
import numpy as np
from sqlalchemy import select, func
from app import jobs, models

AUTH = {'Authorization': 'Bearer test-secret'}
BODY = dict(baseline_id='b', candidate_id='c', dataset_id='d')
Y = np.array([25., 30., 45., 50., 65., 70.])

def request(client, key='one', body=None):
    return client.post('/evaluations', json=body or BODY, headers={'Idempotency-Key': key})

def run(service, monkeypatch, candidate=None, y=Y):
    client, db = service
    monkeypatch.setattr(jobs, 'predictions', lambda snapshot: (y, y+2, y+1 if candidate is None else candidate))
    response = request(client)
    assert response.status_code == 202
    ident = response.json()['id']
    jobs.execute(ident)
    return client, db, ident

def test_approval_and_duplicate_worker(service, monkeypatch):
    client, db, ident = run(service, monkeypatch)
    before = client.get(f'/evaluations/{ident}').json()
    assert before['status'] == 'passed'
    jobs.execute(ident)
    assert client.get(f'/evaluations/{ident}').json() == before
    assert client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':'approve','reason':'validated'}).status_code == 200
    assert client.get(f'/evaluations/{ident}').json()['status'] == 'approved'
    assert len(client.get(f'/evaluations/{ident}/history').json()) == 1
    with db() as session:
        assert session.scalar(select(func.count()).select_from(models.Audit)) == 1

def test_overall_improves_but_group_regresses(service, monkeypatch):
    client, _, ident = run(service, monkeypatch, Y + np.array([3,3,0,0,0,0]))
    result = client.get(f'/evaluations/{ident}').json()['result']
    assert result['candidate_mae'] < result['baseline_mae']
    assert 'group_mae:18-40' in result['blocking_reasons']
    assert client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':'approve','reason':'try'}).status_code == 409

def test_insufficient_samples(service, monkeypatch):
    with service[1].begin() as db:
        db.get(models.Dataset, 'd').rows = 3
    client, _, ident = run(service, monkeypatch, y=np.array([25.,45.,65.]))
    assert 'sample_count:18-40' in client.get(f'/evaluations/{ident}').json()['result']['blocking_reasons']

def test_idempotency(service):
    client, db = service
    first, second = request(client), request(client)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert request(client, body={**BODY, 'dataset_id':'other'}).status_code == 409
    with db() as session:
        assert session.scalar(select(func.count()).select_from(models.Evaluation)) == 1

def test_concurrent_idempotency(service):
    client, _ = service
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: request(client), range(2)))
    assert [r.status_code for r in responses] == [202,202]
    assert responses[0].json() == responses[1].json()

def test_queue_recovery(service, monkeypatch):
    client, db = service
    def fail(ident):
        raise ConnectionError('redis unavailable')
    monkeypatch.setattr(jobs, 'enqueue', fail)
    response = request(client)
    assert response.status_code == 202
    ident = response.json()['id']
    with db() as session:
        assert 'redis unavailable' in session.get(models.Outbox, ident).last_error
    monkeypatch.setattr(jobs, 'predictions', lambda _: (Y,Y+2,Y+1))
    monkeypatch.setattr(jobs, 'enqueue', jobs.execute)
    jobs.dispatch()
    jobs.dispatch()
    assert client.get(f'/evaluations/{ident}').json()['status'] == 'passed'

def test_permissions_and_identity_spoof(service, monkeypatch):
    client, _, ident = run(service, monkeypatch)
    path = f'/evaluations/{ident}/decision'
    assert client.post(path, json={'action':'approve','reason':'try'}).status_code == 403
    assert client.post(path, headers=AUTH, json={'action':'approve','reason':'try','reviewer_id':'admin'}).status_code == 422

def test_concurrent_approve_reject(service, monkeypatch):
    client, db, ident = run(service, monkeypatch)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda action: client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':action,'reason':'review'}), ['approve','reject']))
    assert sorted(r.status_code for r in responses) == [200,409]
    with db() as session:
        assert session.scalar(select(func.count()).select_from(models.Decision)) == 1
        assert session.scalar(select(func.count()).select_from(models.Audit)) == 1

def test_execution_failure(service, monkeypatch):
    client, _ = service
    def fail(_):
        raise ValueError('bad artifact')
    monkeypatch.setattr(jobs, 'predictions', fail)
    ident = request(client).json()['id']
    jobs.execute(ident)
    assert client.get(f'/evaluations/{ident}').json()['status'] == 'failed'
    assert client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':'approve','reason':'try'}).status_code == 409

def test_pending_cannot_be_decided(service):
    client, _ = service
    ident = request(client).json()['id']
    for action in ('approve','reject'):
        assert client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':action,'reason':'try'}).status_code == 409

def test_sent_but_lost_job_is_resent(service, monkeypatch):
    client, db = service
    sent = []
    monkeypatch.setattr(jobs, 'enqueue', sent.append)
    ident = request(client).json()['id']
    jobs.dispatch()
    assert sent == [ident, ident]
    with db() as session:
        assert session.get(models.Outbox,ident).attempts == 2

def test_audit_failure_rolls_back_decision(service, monkeypatch):
    from sqlalchemy import event
    from fastapi.testclient import TestClient
    from app.main import app
    client, db, ident = run(service, monkeypatch)
    def fail(mapper, connection, target):
        raise RuntimeError('audit insert failure')
    event.listen(models.Audit, 'before_insert', fail)
    try:
        with TestClient(app, raise_server_exceptions=False) as failing_client:
            assert failing_client.post(f'/evaluations/{ident}/decision', headers=AUTH, json={'action':'approve','reason':'review'}).status_code == 500
    finally:
        event.remove(models.Audit, 'before_insert', fail)
    assert client.get(f'/evaluations/{ident}').json()['status'] == 'passed'
    with db() as session:
        assert session.scalar(select(func.count()).select_from(models.Decision)) == 0
        assert session.scalar(select(func.count()).select_from(models.Audit)) == 0
