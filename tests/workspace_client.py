"""An explicitly signed-in client for existing workspace integration tests."""
from fastapi.testclient import TestClient


EDITOR_AUTH = ("workspace", "fixture-workspace")


def editor_client(app):
    client = TestClient(app)
    client.auth = EDITOR_AUTH
    return client
