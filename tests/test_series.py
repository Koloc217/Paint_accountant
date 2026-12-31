"""Manual series assignment, scoped to one manufacturer."""

import sqlite3

import pytest

from paint_accountant import db
from fastapi.testclient import TestClient

from paint_accountant.app import create_app
from paint_accountant.config import load_settings


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(load_settings(data_dir=tmp_path))) as c:
        yield c


def test_fixed_catalog(client):
    series = client.get("/api/series").json()
    assert {s["manufacturer"] for s in series} == {
        "AK", "Citadel", "Green Stuff World", "Vallejo", "Kaleido", "Scale75"}
    assert not any("Pigment" in s["name"] or "Auxiliaries" in s["name"] for s in series)
    assert {s["name"] for s in series if s["manufacturer"] == "Citadel"} == {
        "Base", "Layer", "Contrast", "Shade", "Technical", "Air", "Glaze", "Edge"}
    ak = next(s for s in series if s["manufacturer"] == "AK")
    maker = ak["manufacturer_id"]
    assert client.post("/api/series", json={"manufacturer_id": maker, "name": "Contrast"}).status_code == 405
    assert client.patch(f"/api/series/{ak['id']}", json={"name": "Contrast"}).status_code in (404, 405)
    assert client.delete(f"/api/series/{ak['id']}").status_code == 204
    assert client.patch(f"/api/manufacturers/{maker}", json={"name": "Other"}).status_code == 409


def test_series_lifecycle(client):
    paint = client.post("/api/paints", json={"name": "Brown", "manufacturer": "Citadel"}).json()
    assert paint["series_id"] is None
    sid = next(s["id"] for s in client.get("/api/series").json() if s["name"] == "Contrast")
    assert [p["id"] for p in client.get("/api/paints?no_series=true").json()] == [paint["id"]]
    url = f"/api/paints/{paint['id']}"
    assert client.patch(url, json={"series_id": sid}).json()["series"] == "Contrast"
    assert client.get("/api/paints?q=contrast").json()[0]["series"] == "Contrast"
    assert client.get("/api/paints?no_series=true").json() == []
    stats = client.get("/api/stats").json()["series"]
    assert next(s for s in stats if s["id"] == sid)["paint_count"] == 1
    assert "Contrast" in client.get("/api/backup/paints.csv").text
    assert "Contrast" in client.get(f"/api/export/paints.md?series_id={sid}").text
    wrong = {"manufacturer": "AK", "series_id": sid}
    assert client.patch(url, json=wrong).status_code == 422
    assert client.post("/api/paints", json={**wrong, "name": "Red"}).status_code == 422
    assert client.patch(url, json={"manufacturer": "AK"}).json()["series_id"] is None


def test_series_identity(client):
    series = client.get("/api/series").json()
    for name in ("Base", "Layer"):
        sid = next(s["id"] for s in series if s["name"] == name)
        body = {"manufacturer": "Citadel", "name": "Brown", "series_id": sid}
        assert client.post("/api/paints", json=body).status_code == 201
        assert client.post("/api/paints", json=body).status_code == 409
        assert len(client.get(f"/api/paints?series_id={sid}").json()) == 1
    assert client.get("/api/stats").json()["possible_duplicates_total"] == 0


def test_direct_series_writes_are_guarded(tmp_path):
    path = tmp_path / "paints.sqlite3"
    db.init_db(path)
    conn = db.connect(path)
    try:
        ak = conn.execute("SELECT id FROM manufacturer WHERE name='AK'").fetchone()[0]
        contrast = conn.execute("SELECT id FROM series WHERE name='Contrast'").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO series(manufacturer_id,name) VALUES (?, 'Contrast')", (ak,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE series SET name='Contrast' WHERE manufacturer_id=?", (ak,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO paint(name, manufacturer_id, series_id) VALUES ('Red',?,?)",
                         (ak, contrast))
    finally:
        conn.close()


def test_delete_and_restore_series(client):
    sid = next(s["id"] for s in client.get("/api/series").json() if s["name"] == "Contrast")
    url = f"/api/series/{sid}"
    body = {"manufacturer": "Citadel", "name": "Red", "series_id": sid}
    paint = client.post("/api/paints", json=body).json()
    assert client.delete(url).status_code == 409
    assert client.delete(url + "?expected_count=1").status_code == 204
    assert sid not in {s["id"] for s in client.get("/api/series").json()}
    assert sid not in {s["id"] for s in client.get("/api/stats").json()["series"]}
    saved = client.get(f"/api/paints/{paint['id']}").json()
    assert saved["series_id"] is None and saved["locations"] == paint["locations"]
    assert client.post("/api/paints", json=body).status_code == 422
    assert client.post(url + "/restore").status_code == 204
    assert client.post("/api/paints", json=body).status_code == 201
    assert client.delete(url + "?expected_count=1").status_code == 409
    assert len(client.get(f"/api/paints?series_id={sid}").json()) == 1


def test_upgrade_preserves_existing_series(tmp_path, monkeypatch):
    path = tmp_path / "paints.sqlite3"
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:23 - db.BASELINE_VERSION])
        old.setattr(db, "SCHEMA_VERSION", 23)
        db.init_db(path)
    conn = db.connect(path)
    try:
        with conn:
            maker = conn.execute("SELECT id FROM manufacturer WHERE name='Citadel'").fetchone()[0]
            for sid, name in [(101, "base"), (102, "Custom")]:
                conn.execute("INSERT INTO series VALUES (?, ?, ?)", (sid, maker, name))
                conn.execute("INSERT INTO paint(name, manufacturer_id, series_id) VALUES (?, ?, ?)",
                             (name, maker, sid))
            conn.execute("DELETE FROM manufacturer WHERE name='AK'")
    finally:
        conn.close()
    db.init_db(path)
    db.init_db(path)
    conn = db.connect(path)
    try:
        assert [r[0] for r in conn.execute("SELECT series_id FROM paint ORDER BY id")] == [101, 102]
        assert conn.execute("SELECT count(*) FROM series").fetchone()[0] == 48 - 7 + 1
        assert not conn.execute("SELECT 1 FROM manufacturer WHERE name='AK'").fetchone()
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()
