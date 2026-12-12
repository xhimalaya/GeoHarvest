import json
from functools import partial

import httpx
import pytest
from backend.core.discovery.manager import DiscoveryManager
from backend.app.schemas.schemas import SearchResultItem


@pytest.mark.asyncio
async def test_stac_search_integration():
    mgr = DiscoveryManager()
    # Search AWS Earth Search STAC for a small bounding box in Ladakh
    # Leh / Ladakh area roughly [77.5, 34.1, 77.6, 34.2]
    results = await mgr.search(
        provider_id="aws-earthsearch",
        collection="sentinel-2-l2a",
        start_date="2024-06-01",
        end_date="2024-06-15",
        bbox=[77.5, 34.1, 77.6, 34.2],
        max_cloud_cover=50.0,
        limit=2
    )

    # May find 1 or 2 scenes
    assert isinstance(results, list)
    if results:
        scene = results[0]
        assert isinstance(scene, SearchResultItem)
        assert scene.collection in ["sentinel-2-l2a", "sentinel-2-c1-l2a"]
        assert "visual" in scene.assets or "red" in scene.assets
        assert len(scene.bbox) == 4


@pytest.mark.parametrize(("options", "expected"), [
    ({}, 50),
    ({"limit": 101}, 101),
    ({"all_matches": True}, 205),
])
@pytest.mark.parametrize("provider", ["aws-earthsearch", "copernicus-dataspace", "nasa-earthdata"])
def test_harvest_search_paginates(client, monkeypatch, provider, options, expected):
    def catalogue(request):
        offset = int(request.url.params.get("offset", 0))
        if request.method == "POST":
            assert json.loads(request.content)["limit"] == min(expected, 100)
        end = min(offset + 100, 205)
        page = [{"id": f"scene-{i}"} for i in range(offset, end)]
        # Overlap one item between adjacent pages as some catalogues do.
        links = [{"rel": "next", "href": f"?offset={end - 1}"}] if end < 205 else []
        return httpx.Response(200, json={"features": page, "links": links})

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(catalogue)))
    response = client.post("/api/search", json={"provider_id": provider, **options})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total_found"] == expected
    assert [item["id"] for item in result["items"]] == [f"scene-{i}" for i in range(expected)]
    assert all(item["provider_id"] == provider for item in result["items"])


def test_failed_continuation_reports_incomplete_search(client, monkeypatch):
    def catalogue(request):
        if request.method == "GET":
            return httpx.Response(503)
        return httpx.Response(200, json={
            "features": [{"id": "scene-1"}],
            "links": [{"rel": "next", "href": "?page=2"}],
        })

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(catalogue)))
    response = client.post("/api/search", json={"provider_id": "copernicus-dataspace", "all_matches": True})
    assert response.status_code == 502
    assert "next page" in response.json()["detail"]
