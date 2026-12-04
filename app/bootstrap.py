"""Initialize the demo without replacing trained artifacts or active versions."""
import json
from . import artifacts, deployments
from .db import Session
from .main import Registration, register_model, register_dataset

def initialize_demo():
    if not (artifacts.ROOT / 'manifest.json').exists():
        artifacts.generate()
    # Reuse existing registration integrity and immutable-version checks.
    for version in ('ridge-v1', 'xgboost-v1'):
        register_model(Registration(version=version))
    register_dataset(Registration(version='validation-v1'))
    return deployments.initialize(Session)

if __name__ == '__main__':
    print(json.dumps(initialize_demo(), indent=2))
