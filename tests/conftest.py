import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from app.db import Base
from app import models, main, jobs

@pytest.fixture
def service(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'test.db'), connect_args={'check_same_thread': False, 'timeout': 30})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(main, 'Session', factory)
    monkeypatch.setattr(jobs, 'Session', factory)
    monkeypatch.setattr(jobs, 'enqueue', lambda ident: None)
    monkeypatch.setenv('REVIEWER_TOKENS', '{"test-secret":"alice"}')
    monkeypatch.setenv('MIN_SAMPLES', '2')
    with factory.begin() as db:
        db.add_all([models.Model(id='b', digest='b'*64, kind='ridge'), models.Model(id='c', digest='c'*64, kind='xgboost'), models.Dataset(id='d', digest='d'*64, rows=6)])
    with TestClient(main.app) as client:
        yield client, factory
    engine.dispose()
