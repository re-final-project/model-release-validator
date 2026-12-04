"""Real model demonstration; never substitutes fixtures for model predictions."""
import json
import os
import time
import uuid
from pathlib import Path
import httpx

def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', help='Save real measured results and model changes as JSON')
    args = parser.parse_args()
    base = os.getenv('API_URL', 'http://localhost:8000')
    with httpx.Client(base_url=base, timeout=60) as client:
        path = '/deployments/brain-age/demo'
        state = client.get(path)
        state.raise_for_status()
        initial = state.json()
        if initial['active_version'] != 'ridge-v1':
            raise RuntimeError('demo requires Ridge active; inspect history and explicitly roll back first')
        for version in ('ridge-v1', 'xgboost-v1'):
            client.post('/models', json={'version':version}).raise_for_status()
        client.post('/datasets', json={'version':'validation-v1'}).raise_for_status()
        response = client.post('/evaluations', headers={'Idempotency-Key':str(uuid.uuid4())}, json={'baseline_id':'ridge-v1','candidate_id':'xgboost-v1','dataset_id':'validation-v1'})
        response.raise_for_status()
        ident = response.json()['id']
        for _ in range(120):
            response = client.get('/evaluations/' + ident)
            response.raise_for_status()
            result = response.json()
            if result['status'] != 'queued':
                break
            time.sleep(1)
        else:
            raise RuntimeError('worker timeout; inspect dispatcher/worker')
        auth = {'Authorization':'Bearer ' + os.getenv('REVIEWER_TOKEN','local-demo-secret')}
        verdict = client.post(f'/evaluations/{ident}/decision', headers=auth, json={'action':'approve','reason':'real model demo review'})
        report = dict(data_source='actual synthetic-data training and predictions; no fixed fixtures',
                      initial=initial, evaluation=result, approval_http=verdict.status_code,
                      activation=None, rollback=None)
        if result['status'] == 'passed':
            verdict.raise_for_status()
            activation = client.post(path+'/activate', headers={**auth,'Idempotency-Key':str(uuid.uuid4())},
                                     json=dict(evaluation_id=ident, expected_active_version=initial['active_version'],
                                               expected_revision=initial['revision'], reason='Activate real passing XGBoost candidate'))
            activation.raise_for_status()
            report['activation'] = activation.json()
            rollback = client.post(path+'/rollback', headers={**auth,'Idempotency-Key':str(uuid.uuid4())},
                                   json=dict(expected_active_version=activation.json()['to_version'],
                                             expected_revision=activation.json()['revision'], reason='Demo rollback to previous Ridge version'))
            rollback.raise_for_status()
            report['rollback'] = rollback.json()
        elif verdict.status_code != 409:
            raise RuntimeError('blocked evaluation unexpectedly approvable')
        final = client.get(path)
        final.raise_for_status()
        report['final'] = final.json()
        if result['status'] == 'passed' and report['final']['active_version'] != 'ridge-v1':
            raise RuntimeError('rollback did not restore Ridge')
        print(json.dumps(report, indent=2))
        if args.report:
            destination = Path(args.report)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, indent=2), encoding='utf-8')

if __name__ == '__main__':
    main()
