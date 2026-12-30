"""Manual series assignment, scoped to one manufacturer."""

import pytest
from fastapi.testclient import TestClient

from paint_accountant.app import create_app
from paint_accountant.config import load_settings


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(load_settings(data_dir=tmp_path))) as c:
        yield c


def test_series_lifecycle(client):
    paint = client.post("/api/paints", json={"name": "Brown", "manufacturer": "A"}).json()
    assert paint["series_id"] is None
    maker = paint["manufacturer_id"]
    body = {"manufacturer_id": maker, "name": "Classic"}
    sid = client.post("/api/series", json=body).json()["id"]
    assert client.post("/api/series", json={**body, "name": "classic"}).status_code == 409
    assert [p["id"] for p in client.get("/api/paints?no_series=true").json()] == [paint["id"]]
    url = f"/api/paints/{paint['id']}"
    assert client.patch(url, json={"series_id": sid}).json()["series"] == "Classic"
    assert client.delete(f"/api/series/{sid}").status_code == 409
    assert client.patch(f"/api/series/{sid}", json={"name": "Studio"}).status_code == 200
    assert client.get("/api/paints?q=studio").json()[0]["series"] == "Studio"
    assert client.get("/api/paints?no_series=true").json() == []
    assert client.get("/api/stats").json()["series"][0]["paint_count"] == 1
    assert "Studio" in client.get("/api/backup/paints.csv").text
    assert "Studio" in client.get(f"/api/export/paints.md?series_id={sid}").text
    assert client.patch(url, json={"manufacturer": "B", "series_id": sid}).status_code == 422
    assert client.patch(url, json={"manufacturer": "B"}).json()["series_id"] is None
    assert client.delete(f"/api/series/{sid}").status_code == 204


def test_series_identity(client):
    maker = client.post("/api/manufacturers", json={"name": "Test"}).json()["id"]
    for name in ("Classic", "Fanatic"):
        sid = client.post("/api/series", json={"name": name, "manufacturer_id": maker}).json()["id"]
        body = {"manufacturer_id": maker, "name": "Brown", "series_id": sid}
        assert client.post("/api/paints", json=body).status_code == 201
        assert client.post("/api/paints", json=body).status_code == 409
        assert len(client.get(f"/api/paints?series_id={sid}").json()) == 1
    assert client.get("/api/stats").json()["possible_duplicates_total"] == 0
