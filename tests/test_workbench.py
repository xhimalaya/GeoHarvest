"""Workbench public/editor projections and registered workflows."""
import json

from fastapi.testclient import TestClient
from backend.app.main import app


def test_shared_projection_is_read_only(client, monkeypatch):
    owner = client
    reader = TestClient(app)
    draft = owner.post("/api/thematic-maps/create", json={}).json()
    shared = reader.get("/api/thematic-maps/shared/" + draft["share_id"])
    assert shared.status_code == 200
    assert "id" not in shared.json() and draft["id"] not in shared.text
    assert reader.get("/api/jobs").status_code == 401
    assert reader.post("/api/thematic-maps/edit/" + draft["id"] + "/reset").status_code == 401
    assert owner.get("/api/thematic-maps/edit/" + draft["id"]).json()["status"] == "DRAFT"


def test_draft_revision_and_missing_temperature_reference(client):
    draft = client.post("/api/thematic-maps/create", json={}).json()
    path = "/api/workbench/requests/" + draft["id"]
    patch = {"expected_revision": 1, "start_date": "2024-05-01", "end_date": "2024-05-28"}
    assert client.patch(path, json=patch).json()["revision"] == 2
    assert client.patch(path, json={**patch, "end_date": None}).status_code == 409
    assert client.patch(path, json={"expected_revision": 2, "start_date": "2024-06-01"}).status_code == 422
    assert client.get("/api/thematic-maps/edit/" + draft["id"]).json()["start_date"] == "2024-05-01"
    reply = client.post("/api/ai/chat/stream", json={"provider":"ollama", "prompt":"Plot monthly LST anomalies over Leh."})
    done = json.loads(reply.text.split("event: done\ndata: ")[-1])
    assert "No verified reference" in done["text"] and "map_id" not in done


def test_legacy_reader_through_job_states(client, db_session):
    from uuid import uuid4
    from backend.ai.models import ThematicMap
    from backend.app.models.models import Job, JobStatus, ProcessingTask

    reader = TestClient(app)
    draft = client.post("/api/thematic-maps/create", json={}).json()
    key = "raster_" + uuid4().hex
    job = Job(id=key, type="raster_workflow", status=JobStatus.QUEUED)
    db_session.add(ProcessingTask(id=key, job=job, task_type="spectral_index", parameters={}))
    db_session.flush()
    db_session.get(ThematicMap, draft["id"]).job_id = key
    db_session.commit()
    view = "/api/thematic-maps/shared/" + draft["share_id"]
    for status in [JobStatus.RUNNING, JobStatus.FAILED, JobStatus.COMPLETED]:
        job.status = status
        job.error = "private provider details" if status == JobStatus.FAILED else None
        db_session.commit()
        projection = reader.get(view)
        assert projection.json()["status"] == status.value
        assert key not in projection.text and "private provider details" not in projection.text
        before = client.get("/api/thematic-maps/edit/" + draft["id"]).json()
        for action in ["cancel", "run", "reset"]:
            assert reader.post("/api/thematic-maps/edit/" + draft["id"] + "/" + action).status_code == 401
        assert reader.put("/api/thematic-maps/edit/" + draft["id"] + "/selection", json={}).status_code == 401
        assert reader.put("/api/thematic-maps/edit/" + draft["id"] + "/legend", json={}).status_code == 401
        assert before == client.get("/api/thematic-maps/edit/" + draft["id"]).json()


def test_invalid_edit_keeps_last_valid_aoi(client):
    from shapely.geometry import box, mapping
    geometry = mapping(box(77.5, 34.1, 77.51, 34.11))
    draft = client.post("/api/thematic-maps/create", json={"geometry": geometry, "start_date": "2024-05-28"}).json()
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}
    result = client.patch("/api/workbench/requests/" + draft["id"],
                          json={"expected_revision": draft["revision"], "geometry": bowtie})
    assert result.status_code == 422
    state = client.get("/api/thematic-maps/edit/" + draft["id"]).json()
    assert (state["geometry"], state["revision"], state["start_date"]) == (draft["geometry"], 1, "2024-05-28")
