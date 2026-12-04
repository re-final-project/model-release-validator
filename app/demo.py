"""Real model demonstration; never substitutes fixtures for model predictions."""
import json
import os
import time
import uuid
import httpx

def main():
    base = os.getenv('API_URL', 'http://localhost:8000')
    with httpx.Client(base_url=base, timeout=60) as client:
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
        print(json.dumps(result, indent=2))
        verdict = client.post(f'/evaluations/{ident}/decision', headers={'Authorization':'Bearer ' + os.getenv('REVIEWER_TOKEN','local-demo-secret')}, json={'action':'approve','reason':'real model demo review'})
        print('Approval HTTP', verdict.status_code, verdict.text)
        if result['status'] == 'passed':
            verdict.raise_for_status()
        elif verdict.status_code != 409:
            raise RuntimeError('blocked evaluation unexpectedly approvable')

if __name__ == '__main__':
    main()
