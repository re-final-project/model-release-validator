"""Fixed prediction fixtures test state transitions independently of demo training."""
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from app import artifacts, bootstrap, deployments, jobs, models, main

PATH = '/deployments/brain-age/demo'
AUTH = {'Authorization': 'Bearer test-secret'}

@pytest.fixture
def deployment(service):
    client, factory = service
    deployments.initialize(factory, version='b')
    with factory.begin() as db:
        db.add(models.Model(id='next', kind='xgboost', digest='n'*64))
    return client, factory

def approve(client, monkeypatch, baseline='b', candidate='c', key='approved'):
    def predict(snapshot):
        y = np.resize(np.array([25.,30.,45.,50.,65.,70.]), snapshot['data_rows'])
        return y, y+2, y+1
    monkeypatch.setattr(jobs, 'predictions', predict)
    r = client.post('/evaluations', json=dict(baseline_id=baseline, candidate_id=candidate, dataset_id='d'), headers={'Idempotency-Key':key})
    assert r.status_code == 202, r.text
    ident = r.json()['id']
    jobs.execute(ident)
    r = client.post(f'/evaluations/{ident}/decision', json={'action':'approve','reason':'fixed test fixture'}, headers=AUTH)
    assert r.status_code == 200, r.text
    return ident

def post(client, action, key='activate-one', evaluation_id=None, expected='b', revision=1, path=PATH, reason='reviewed change', auth=AUTH):
    body = dict(expected_active_version=expected, expected_revision=revision, reason=reason)
    if evaluation_id is not None:
        body['evaluation_id'] = evaluation_id
    return client.post(path+'/'+action, json=body, headers={**auth, 'Idempotency-Key':key})

def test_approved_activation_and_rollback(deployment, monkeypatch):
    client, _ = deployment
    initial = client.get(PATH+'/history').json()
    assert len(initial) == 1
    assert initial[0]['change_type'] == 'initialize'
    assert initial[0]['actor'] == 'system:demo-bootstrap'
    assert initial[0]['from_version'] is None
    ident = approve(client, monkeypatch)
    activation = post(client, 'activate', evaluation_id=ident)
    assert activation.status_code == 200, activation.text
    change = activation.json()
    assert (change['from_version'], change['to_version'], change['actor']) == ('b','c','alice')
    assert change['evaluation_id'] == ident
    assert client.get(PATH).json() == dict(family='brain-age', environment='demo', active_version='c', revision=2)
    rollback = post(client, 'rollback', key='rollback-one', expected='c', revision=2)
    assert rollback.status_code == 200, rollback.text
    row = rollback.json()
    assert row['from_version'] == 'c' and row['to_version'] == 'b'
    assert row['rollback_of_id'] == change['id']
    assert row['evaluation_id'] == ident and row['reason'] == 'reviewed change'
    assert client.get(PATH).json()['active_version'] == 'b'
    assert [r['revision'] for r in client.get(PATH+'/history').json()] == [1,2,3]

def test_rollback_without_previous_version(deployment):
    client, _ = deployment
    assert post(client, 'rollback').status_code == 409
    assert len(client.get(PATH+'/history').json()) == 1

@pytest.mark.parametrize('status', ['queued','passed','blocked','failed','rejected'])
def test_unapproved_evaluations_rejected(deployment, status):
    client, factory = deployment
    with factory.begin() as db:
        db.add(models.Evaluation(id='unapproved', key='seed-evaluation', fingerprint='f'*64,
                                baseline_id='b', candidate_id='c', dataset_id='d', snapshot={}, status=status,
                                result={'passed':status == 'passed'}))
    assert post(client, 'activate', evaluation_id='unapproved').status_code == 409
    assert client.get(PATH).json()['active_version'] == 'b'
    assert len(client.get(PATH+'/history').json()) == 1

def test_approved_status_requires_committed_decision(deployment):
    client, factory = deployment
    with factory.begin() as db:
        db.add(models.Evaluation(id='fake-approved', key='fake', fingerprint='f'*64,
                                baseline_id='b', candidate_id='c', dataset_id='d', snapshot={}, status='approved', result={'passed':True}))
    assert post(client, 'activate', evaluation_id='fake-approved').status_code == 409

def test_old_baseline_and_expected_version_mismatch(deployment, monkeypatch):
    client, _ = deployment
    first = approve(client, monkeypatch)
    stale = approve(client, monkeypatch, candidate='next', key='stale-approval')
    assert post(client, 'activate', evaluation_id=first).status_code == 200
    # Correct current version supplied, but evaluation was approved against b.
    assert post(client, 'activate', key='stale', evaluation_id=stale, expected='c', revision=2).status_code == 409
    # Both a stale expected version and an independently stale revision are denied.
    assert post(client, 'rollback', key='old-version', expected='b', revision=2).status_code == 409
    assert post(client, 'rollback', key='old-revision', expected='c', revision=1).status_code == 409
    assert client.get(PATH).json()['active_version'] == 'c'

def test_different_model_family_is_rejected(deployment, monkeypatch):
    client, factory = deployment
    with factory.begin() as db:
        db.add_all([models.Model(id='other-b',family='other',kind='ridge',digest='o'*64),
                    models.Model(id='other-c',family='other',kind='xgboost',digest='p'*64)])
    ident = approve(client, monkeypatch, baseline='other-b', candidate='other-c')
    assert post(client, 'activate', evaluation_id=ident).status_code == 409
    assert client.post('/evaluations', json=dict(baseline_id='b',candidate_id='other-c',dataset_id='d'), headers={'Idempotency-Key':'cross-family'}).status_code == 422

@pytest.mark.parametrize('action', ['activate','rollback'])
def test_change_auth_and_required_fields(deployment, action):
    client, _ = deployment
    for auth in ({}, {'Authorization':'Bearer wrong'}):
        assert post(client, action, evaluation_id='id' if action=='activate' else None, auth=auth).status_code == 403
    assert post(client, action, evaluation_id='id' if action=='activate' else None, reason='   ').status_code == 422
    body = dict(expected_active_version='b',expected_revision=1,reason='review',actor='spoofed')
    if action == 'activate':
        body['evaluation_id']='id'
    assert client.post(PATH+'/'+action,json=body,headers={**AUTH,'Idempotency-Key':'spoof'}).status_code == 422
    body.pop('actor')
    body.pop('reason')
    assert client.post(PATH+'/'+action,json=body,headers={**AUTH,'Idempotency-Key':'no-reason'}).status_code == 422
    assert len(client.get(PATH+'/history').json()) == 1

def test_idempotency_returns_original_result_after_rollback(deployment, monkeypatch):
    client, _ = deployment
    ident = approve(client, monkeypatch)
    first = post(client,'activate',evaluation_id=ident)
    assert first.status_code == 200
    assert post(client,'activate',evaluation_id=ident).json() == first.json()
    rollback = post(client,'rollback',key='undo',expected='c',revision=2)
    assert rollback.status_code == 200
    assert post(client,'rollback',key='undo',expected='c',revision=2).json() == rollback.json()
    # A retry describes the historical change, not today's active state.
    assert post(client,'activate',evaluation_id=ident).json() == first.json()
    assert client.get(PATH).json()['active_version'] == 'b'
    assert len(client.get(PATH+'/history').json()) == 3
    assert post(client,'activate',evaluation_id=ident,reason='changed').status_code == 409
    assert post(client,'rollback',key='activate-one',expected='b',revision=3).status_code == 409
    # New key with stale revision is blocked even though version b is active again.
    assert post(client,'activate',key='aba',evaluation_id=ident).status_code == 409

def test_idempotency_scope_includes_actor_and_environment(deployment, monkeypatch):
    client, factory = deployment
    ident = approve(client, monkeypatch)
    assert post(client,'activate',evaluation_id=ident).status_code == 200
    deployments.initialize(factory,environment='isolated',version='b')
    assert post(client,'activate',evaluation_id=ident,path='/deployments/brain-age/isolated').status_code == 409
    monkeypatch.setenv('REVIEWER_TOKENS','{"test-secret":"alice","bob-secret":"bob"}')
    assert post(client,'activate',evaluation_id=ident,auth={'Authorization':'Bearer bob-secret'}).status_code == 409
    assert client.get('/deployments/brain-age/isolated').json()['active_version'] == 'b'

def test_concurrent_same_key_activation(deployment, monkeypatch):
    client, _ = deployment
    ident = approve(client, monkeypatch)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _:post(client,'activate',evaluation_id=ident),range(2)))
    assert [r.status_code for r in responses] == [200,200]
    assert responses[0].json() == responses[1].json()
    assert len(client.get(PATH+'/history').json()) == 2

def test_concurrent_activations_with_different_keys(deployment, monkeypatch):
    client, _ = deployment
    ids = [approve(client,monkeypatch), approve(client,monkeypatch,candidate='next',key='second')]
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda pair:post(client,'activate',key=pair[0],evaluation_id=pair[1]),zip(['one','two'],ids)))
    assert sorted(r.status_code for r in responses) == [200,409]
    assert len(client.get(PATH+'/history').json()) == 2
    assert client.get(PATH).json()['revision'] == 2

def test_concurrent_activation_and_rollback(deployment, monkeypatch):
    client, _ = deployment
    ident = approve(client,monkeypatch)
    assert post(client,'activate',evaluation_id=ident).status_code == 200
    next_id = approve(client,monkeypatch,baseline='c',candidate='next',key='next-approval')
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(post,client,'activate',key='forward',evaluation_id=next_id,expected='c',revision=2),
                   pool.submit(post,client,'rollback',key='back',expected='c',revision=2)]
        responses = [f.result() for f in futures]
    assert sorted(r.status_code for r in responses) == [200,409]
    history = client.get(PATH+'/history').json()
    state = client.get(PATH).json()
    assert len(history) == 3 and state['revision'] == 3
    assert state['active_version'] == history[-1]['to_version']

@pytest.mark.parametrize('action', ['activate','rollback'])
def test_history_failure_rolls_back_state_and_allows_retry(deployment, monkeypatch, action):
    client, factory = deployment
    ident = approve(client,monkeypatch)
    expected, revision = 'b',1
    if action == 'rollback':
        assert post(client,'activate',evaluation_id=ident).status_code == 200
        expected, revision = 'c',2
    before, history = client.get(PATH).json(),client.get(PATH+'/history').json()
    def fail(mapper,connection,target):
        raise RuntimeError('simulated history insert failure')
    event.listen(models.ModelChange,'before_insert',fail)
    try:
        with TestClient(main.app,raise_server_exceptions=False) as failing_client:
            r=post(failing_client,action,key='failed-tx',evaluation_id=ident if action=='activate' else None,expected=expected,revision=revision)
            assert r.status_code == 500
    finally:
        event.remove(models.ModelChange,'before_insert',fail)
    assert client.get(PATH).json() == before
    assert client.get(PATH+'/history').json() == history
    assert post(client,action,key='failed-tx',evaluation_id=ident if action=='activate' else None,expected=expected,revision=revision).status_code == 200

def test_initialization_is_idempotent_and_preserves_active_model(deployment, monkeypatch):
    client, factory = deployment
    ident = approve(client,monkeypatch)
    assert post(client,'activate',evaluation_id=ident).status_code == 200
    assert deployments.initialize(factory,version='b')['active_version'] == 'c'
    assert len(client.get(PATH+'/history').json()) == 2

def test_initialization_history_failure_is_atomic(service):
    client, factory = service
    def fail(mapper, connection, target):
        raise RuntimeError('bootstrap history failed')
    event.listen(models.ModelChange,'before_insert',fail)
    try:
        with pytest.raises(RuntimeError,match='bootstrap history failed'):
            deployments.initialize(factory,version='b')
    finally:
        event.remove(models.ModelChange,'before_insert',fail)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(models.ActiveModel)) == 0
        assert db.scalar(select(func.count()).select_from(models.ModelChange)) == 0

def test_unknown_environment_is_not_created_on_request(deployment):
    client, _ = deployment
    unknown = '/deployments/brain-age/missing'
    assert client.get(unknown).status_code == client.get(unknown+'/history').status_code == 404
    assert post(client,'activate',evaluation_id='id',path=unknown).status_code == 404
    assert post(client,'rollback',path=unknown).status_code == 404

def test_demo_bootstrap_preserves_artifacts_and_active_candidate(service, monkeypatch, tmp_path):
    client, factory = service
    monkeypatch.setattr(artifacts,'ROOT',tmp_path)
    monkeypatch.setattr(bootstrap,'Session',factory)
    artifacts.generate()
    original_manifest = artifacts.catalog()
    first = bootstrap.initialize_demo()
    assert first['active_version'] == 'ridge-v1'
    ident = approve(client,monkeypatch,baseline='ridge-v1',candidate='xgboost-v1')
    assert post(client,'activate',evaluation_id=ident,expected='ridge-v1').status_code == 200
    def never_retrain():
        raise AssertionError('existing artifacts must not be overwritten on startup')
    monkeypatch.setattr(artifacts,'generate',never_retrain)
    assert bootstrap.initialize_demo()['active_version'] == 'xgboost-v1'
    assert artifacts.catalog() == original_manifest
    assert len(client.get(PATH+'/history').json()) == 2
