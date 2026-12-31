from contextlib import closing
import sqlite3

from paint_accountant import db, repository
from scripts.fill_hex import UnifiedPaintCatalog, process_database


def test_ak_swatches_require_matching_brand_and_code(tmp_path):
    catalog = UnifiedPaintCatalog(tmp_path)
    assert catalog.match("AK Interactive", "Magenta", "ak-abt 250")[0] == "#9f2050"
    assert catalog.match("AK", "Pale Brass", "AK672")[0] == "#bfaf92"
    assert catalog.match("AK", "Magenta")[0] is None
    assert catalog.match("Vallejo", "Magenta", "AKABT250")[0] is None


def test_fill_hex_backs_up_wal_and_keeps_concurrent_manual_color(tmp_path):
    path = tmp_path / "paints.sqlite3"
    db.init_db(path)
    with closing(db.connect(path)) as live:
        manual = repository.create_paint(live, {"name": "Manual", "manufacturer": "Citadel"})
        automatic = repository.create_paint(live, {"name": "Automatic", "manufacturer": "Citadel"})

        class Catalog:
            def match(self, *, name, **kwargs):
                if name == "Manual":
                    repository.update_paint(live, manual["id"], {"hex": "#112233"})
                return "#445566", "Name match", 1.0, False

        process_database(path, Catalog(), unmatched_file=tmp_path / "unmatched.csv")
        assert repository.get_paint(live, manual["id"])["hex"] == "#112233"
        assert repository.get_paint(live, automatic["id"])["hex"] == "#445566"

    saved, = tmp_path.glob("paints.sqlite3.bak-*")
    with closing(sqlite3.connect(saved)) as snapshot:
        assert snapshot.execute("SELECT name, hex FROM paint ORDER BY name").fetchall() == [
            ("Automatic", None), ("Manual", "#112233"),
        ]


def test_settings_runs_color_matching_for_configured_catalog(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from paint_accountant.app import create_app
    from paint_accountant.config import load_settings
    from scripts.fill_hex import UnifiedPaintCatalog

    def load_catalog(catalog):
        assert catalog.cache_dir == tmp_path / "cache" / "unified-catalogs"
        catalog.add_record("Citadel", "Abaddon Black", hex_color="#112233")

    monkeypatch.setattr(UnifiedPaintCatalog, "load_all_sources", load_catalog)
    with TestClient(create_app(load_settings(data_dir=tmp_path))) as client:
        paint = client.post("/api/paints", json={
            "name": "Abaddon Black", "manufacturer": "Citadel",
        })
        assert paint.status_code == 201
        paint_id = paint.json()["id"]

        result = client.post("/api/settings/fill-hex")
        assert result.status_code == 200
        assert result.json() == {"updated": 1}
        assert client.get(f"/api/paints/{paint_id}").json()["hex"] == "#112233"
        assert client.post("/api/settings/fill-hex").json() == {"updated": 0}

    assert (tmp_path / "unmatched_paints.csv").is_file()
