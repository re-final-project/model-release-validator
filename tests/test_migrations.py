from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text, inspect
from app import db

def test_upgrade_existing_database_and_downgrade(tmp_path, monkeypatch):
    """Old models/evaluations survive 0001 -> 0002 -> 0001 -> 0002."""
    engine = create_engine('sqlite:///' + str(tmp_path / 'migration.db'))
    monkeypatch.setattr(db,'engine',engine)
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / 'alembic.ini'))
    config.set_main_option('script_location',str(root / 'alembic'))
    command.upgrade(config,'0001')
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO models (id,digest,kind) VALUES ('old-ridge','abc','ridge')"))
        connection.execute(text("INSERT INTO datasets (id,digest,rows) VALUES ('old-data','xyz',6)"))
        connection.execute(text("INSERT INTO evaluations (id,key,fingerprint,baseline_id,candidate_id,dataset_id,snapshot,status,result,created_at) VALUES ('old-eval','old-key','hash','old-ridge','old-ridge','old-data','{}','approved',:result,'2026-12-04 00:00:00')"), {'result':'{"passed":true}'})
    command.upgrade(config,'head')
    command.upgrade(config,'head')
    with engine.connect() as connection:
        assert connection.execute(text('SELECT family FROM models')).scalar_one() == 'brain-age'
        assert connection.execute(text('SELECT status FROM evaluations')).scalar_one() == 'approved'
        assert connection.execute(text('SELECT version_num FROM alembic_version')).scalar_one() == '0002'
    assert {'active_models','model_changes'} <= set(inspect(engine).get_table_names())
    command.downgrade(config,'0001')
    assert 'model_changes' not in inspect(engine).get_table_names()
    assert 'family' not in {c['name'] for c in inspect(engine).get_columns('models')}
    command.upgrade(config,'head')
    with engine.connect() as connection:
        assert connection.execute(text('SELECT id FROM evaluations')).scalar_one() == 'old-eval'
    engine.dispose()
