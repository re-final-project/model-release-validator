"""Canonical request hashing shared by evaluations and model changes."""
import hashlib
import json

def request_fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
