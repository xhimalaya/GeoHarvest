"""Workbench public/editor projections and registered workflows."""
import json

from fastapi.testclient import TestClient
from backend.app.main import app


def test_shared_projection_is_read_only(client, monkeypatch):
    owner = TestClient(app)
    reader = TestClient(app)
    reader.auth = None
    draft = owner.post("/api/thematic-maps/create", json={}).json()
    shared = reader.get("/api/thematic-maps/shared/" + draft["share_id"])
    assert shared.status_code == 200
    assert "id" not in shared.json() and draft["id"] not in shared.text
    assert reader.get("/api/jobs").status_code == 401
    assert reader.post("/api/thematic-maps/edit/" + draft["id"] + "/reset").status_code == 401
    assert owner.get("/api/thematic-maps/edit/" + draft["id"]).json()["status"] == "DRAFT"
