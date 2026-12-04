"""Only service-generated, manifest-listed artifacts can be registered or read."""
import hashlib
import json
import os
import pickle
from pathlib import Path
import numpy as np

ROOT = Path(os.getenv('ARTIFACT_DIR', 'data')).resolve()

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def catalog():
    return json.loads((ROOT / 'manifest.json').read_text())

def verified(entry):
    path = (ROOT / entry['file']).resolve()
    if path.parent != ROOT or digest(path) != entry['digest']:
        raise ValueError('artifact integrity check failed')
    return path

def generate():
    from sklearn.linear_model import Ridge
    from xgboost import XGBRegressor
    from sklearn.model_selection import train_test_split
    ROOT.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(66042)
    x = rng.normal(size=(1600, 66))
    age = 50 + 13 * np.tanh(x[:, 0]) + 10 * np.sin(x[:, 1]) + 5 * x[:, 2] ** 2 + rng.normal(0, 1.5, len(x))
    age = np.clip(age, 18, 89)
    xt, xv, yt, yv = train_test_split(x, age, test_size=.3, random_state=42)
    np.savez(ROOT / 'validation-v1.npz', x=xv, y=yv)
    np.savez(ROOT / 'training-v1.npz', x=xt, y=yt)
    manifest = {'models': {}, 'datasets': {}}
    for name, model in [('ridge-v1', Ridge(alpha=10)), ('xgboost-v1', XGBRegressor(n_estimators=180, max_depth=3, learning_rate=.06, random_state=42, n_jobs=1))]:
        model.fit(xt, yt)
        path = ROOT / (name + '.pkl')
        path.write_bytes(pickle.dumps(model))
        manifest['models'][name] = {'file': path.name, 'digest': digest(path), 'kind': name.split('-')[0], 'family': 'brain-age'}
    path = ROOT / 'validation-v1.npz'
    manifest['datasets']['validation-v1'] = {'file': path.name, 'digest': digest(path), 'rows': len(yv)}
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, indent=2))

def predictions(snapshot):
    manifest = catalog()
    dataset = manifest['datasets'][snapshot['dataset_id']]
    if dataset['digest'] != snapshot['data_hash']:
        raise ValueError('dataset changed since request')
    with np.load(verified(dataset)) as data:
        x, y = data['x'], data['y']
    values = []
    for role in ('baseline', 'candidate'):
        entry = manifest['models'][snapshot[role + '_id']]
        if entry['digest'] != snapshot[role + '_hash']:
            raise ValueError('model changed since request')
        # Pickle is permitted only for trusted locally generated models, never uploads.
        model = pickle.loads(verified(entry).read_bytes())
        values.append(model.predict(x))
    return y, *values

if __name__ == '__main__':
    generate()
