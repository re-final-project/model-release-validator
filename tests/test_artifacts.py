import pytest
from app import artifacts

def test_real_models_and_integrity(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, 'ROOT', tmp_path)
    artifacts.generate()
    manifest = artifacts.catalog()
    b, c, d = manifest['models']['ridge-v1'], manifest['models']['xgboost-v1'], manifest['datasets']['validation-v1']
    snapshot = dict(baseline_id='ridge-v1', candidate_id='xgboost-v1', dataset_id='validation-v1', baseline_hash=b['digest'], candidate_hash=c['digest'], data_hash=d['digest'])
    y, bp, cp = artifacts.predictions(snapshot)
    assert len(y) == len(bp) == len(cp) == d['rows'] == 480
    assert (tmp_path / 'training-v1.npz').exists()
    (tmp_path / b['file']).write_bytes(b'tampered')
    with pytest.raises(ValueError, match='integrity'):
        artifacts.predictions(snapshot)

def test_registration_rejects_path_and_upload(service):
    client, _ = service
    assert client.post('/models', json={'version':'b','path':'/etc/passwd'}).status_code == 422
