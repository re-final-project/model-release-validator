import os
from datetime import datetime, timezone
from sqlalchemy import select
from .db import Session
from .models import Evaluation, Outbox
from .artifacts import predictions
from .scoring import score

def execute(evaluation_id):
    # Lock spans calculation and result commit. A crashed process rolls back, so
    # there is no permanently stranded 'running' state; competing workers wait.
    with Session.begin() as db:
        row = db.scalar(select(Evaluation).where(Evaluation.id == evaluation_id).with_for_update())
        if row is None or row.status != 'queued':
            return
        try:
            y, b, c = predictions(row.snapshot)
            if len(y) != row.snapshot['data_rows']:
                raise ValueError('validation row count differs from registered snapshot')
            result = score(y, b, c, row.snapshot['policy'])
            row.result = result
            row.status = 'passed' if result['passed'] else 'blocked'
        except Exception as exc:
            row.result = {'passed': False, 'blocking_reasons': ['execution_failed'], 'error': type(exc).__name__ + ': ' + str(exc)[:500]}
            row.status = 'failed'

def enqueue(evaluation_id):
    from redis import Redis
    from rq import Queue, Retry
    Queue('evaluations', connection=Redis.from_url(os.getenv('REDIS_URL', 'redis://localhost:6379/0'))).enqueue(execute, evaluation_id, job_timeout=600, retry=Retry(max=3))

def dispatch(evaluation_id=None):
    # Durable intent is never deleted. Queued rows are resent periodically even
    # after successful send (covers Redis loss and worker death).
    with Session() as db:
        ids = list(db.scalars(select(Outbox.evaluation_id).join(Evaluation).where(Evaluation.status == 'queued')))
    for ident in ids:
        if evaluation_id and ident != evaluation_id:
            continue
        error = None
        try:
            enqueue(ident)
        except Exception as exc:
            error = str(exc)[:1000]
        with Session.begin() as db:
            item = db.get(Outbox, ident)
            item.attempts += 1
            item.last_error = error
            if error is None:
                item.last_sent = datetime.now(timezone.utc)

if __name__ == '__main__':
    import time
    while True:
        dispatch()
        time.sleep(30)
