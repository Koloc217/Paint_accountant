"""GET /api/stats: where the pots are, repeats, probable duplicate records, tidy-up counts."""

from __future__ import annotations

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from paint_accountant.app import create_app
from paint_accountant.config import load_settings
from paint_accountant.db import connect
from paint_accountant.repository import stats


@pytest.fixture()
def client(tmp_path):
    with TestClient(create_app(load_settings(data_dir=tmp_path))) as c:
        yield c


def test_empty_catalog(client):
    d = client.get("/api/stats").json()
    assert d["totals"]["paints"] == 0 and d["totals"]["pots"] == 0
    assert d["repeated"]["top"] == [] and d["possible_duplicates"] == [] and d["tags"] == []


def test_busiest_storage_repeats_and_spread(client):
    desk = client.post("/api/storages", json={"name": "Тумба"}).json()
    empty = client.post("/api/storages", json={"name": "Пустая"}).json()
    a = client.post("/api/paints", json={"name": "Nuln Oil", "manufacturer": "Citadel", "storage_id": desk["id"],
                                         "quantity": 3}).json()
    client.post(f"/api/paints/{a['id']}/add", json={"count": 1})  # one more, into the default "at hand" storage
    client.post("/api/paints", json={"name": "Black", "manufacturer": "Vallejo", "storage_id": desk["id"]})
    client.post("/api/paints", json={"name": "Loose", "manufacturer": "Vallejo", "storage_id": None})
    client.post("/api/paints", json={"name": "Gone", "manufacturer": "AK", "quantity": 0})

    d = client.get("/api/stats").json()
    assert d["totals"] == {"paints": 4, "pots": 6, "in_stock": 3, "out_of_stock": 1,
                           "storages": 3, "manufacturers": 3}
    assert d["storages"][0]["id"] == desk["id"] and d["storages"][0]["pots"] == 4  # busiest first
    assert d["empty_storages"] == 1 and any(s["id"] == empty["id"] and s["pots"] == 0 for s in d["storages"])
    assert d["without_storage"] == {"paints": 1, "pots": 1}
    assert d["repeated"]["paints"] == 1 and d["repeated"]["extra_pots"] == 3
    assert d["repeated"]["top"][0]["id"] == a["id"] and d["repeated"]["top"][0]["pots"] == 4
    assert d["repeated"]["spread"] == 1  # Nuln Oil lies in two storages
    assert d["manufacturers"][0]["name"] == "Citadel"
    makers = {maker["name"]: maker for maker in d["manufacturers"]}
    assert (makers["Citadel"]["in_stock"], makers["Citadel"]["out_of_stock"]) == (1, 0)
    assert (makers["Vallejo"]["in_stock"], makers["Vallejo"]["out_of_stock"]) == (2, 0)
    assert (makers["AK"]["in_stock"], makers["AK"]["out_of_stock"]) == (0, 1)

    gone = client.get("/api/paints", params={"manufacturer_id": makers["AK"]["id"], "in_stock": False})
    assert gone.status_code == 200 and [paint["name"] for paint in gone.json()] == ["Gone"]


def test_possible_duplicates_and_tidy(client):
    tag = client.get("/api/tags").json()[0]
    client.post("/api/paints", json={"name": "Doombull Brown", "manufacturer": "Citadel", "code": "LAYER",
                                     "barcode": "111", "hex": "#704214", "tag_ids": [tag["id"]]})
    b = client.post("/api/paints", json={"name": "  doombull   BROWN ", "manufacturer": "Citadel"}).json()
    client.post("/api/paints", json={"name": "Doombull Brown", "manufacturer": "Kimera"})  # another maker: not a twin
    d = client.get("/api/stats").json()
    assert d["possible_duplicates_total"] == 1
    g = d["possible_duplicates"][0]
    assert g["manufacturer"] == "Citadel" and [p["id"] for p in g["paints"]][1] == b["id"]
    assert d["tidy"] == {"no_tag": 2, "no_color": 2, "no_barcode": 2}
    assert len(d["tags"]) == 1 and d["tags"][0]["paints"] == 1


def test_user_created_manufacturers_in_stats(client):
    # Create paints across 10 different manufacturers (including user-created ones)
    makers = ["AK", "Army Painter", "Citadel", "Green Stuff World", "Kaleido",
              "Kimera", "Mr. Hobby", "Scale75", "Vallejo", "Daler-Rowney", "Pacific88"]
    for i, m in enumerate(makers):
        client.post("/api/paints", json={"name": f"Paint {i}", "manufacturer": m, "quantity": 1})

    d = client.get("/api/stats").json()
    stat_makers = [x["name"] for x in d["manufacturers"]]
    # All 11 manufacturers, including user-created Daler-Rowney and Pacific88, must be present
    for m in makers:
        assert m in stat_makers
    assert len(stat_makers) == len(makers)


def test_color_spectrum_in_stats(client):
    client.post("/api/paints", json={"name": "Khorne Red", "manufacturer": "Citadel", "hex": "#e53935"})
    client.post("/api/paints", json={"name": "Macragge Blue", "manufacturer": "Citadel", "hex": "#1e88e5"})
    client.post("/api/paints", json={"name": "Mournfang Brown", "manufacturer": "Citadel", "hex": "#6d4c41"})
    client.post("/api/paints", json={"name": "No Color Paint", "manufacturer": "Vallejo"})

    d = client.get("/api/stats").json()
    assert "colors" in d
    assert d["colors"]["total_with_color"] == 3
    assert d["colors"]["without_color"] == 1
    group_ids = [g["id"] for g in d["colors"]["groups"]]
    assert "red" in group_ids
    assert "blue" in group_ids
    assert "brown" in group_ids
    red_grp = next(g for g in d["colors"]["groups"] if g["id"] == "red")
    assert red_grp["paints"] == 1
    assert red_grp["samples"][0]["name"] == "Khorne Red"


def test_color_spectrum_split_base_and_metallics(client):
    tags = client.get("/api/tags").json()
    met_tag = next(t for t in tags if t.get("name") in ("Металлик", "Metallic") or (t.get("names") and (t["names"].get("ru") == "Металлик" or t["names"].get("en") == "Metallic")))

    client.post("/api/paints", json={"name": "Khorne Red", "manufacturer": "Citadel", "hex": "#e53935"})
    client.post("/api/paints", json={"name": "Leadbelcher", "manufacturer": "Citadel", "hex": "#717478", "tag_ids": [met_tag["id"]]})
    client.post("/api/paints", json={"name": "Runefang Steel", "manufacturer": "Citadel", "tag_ids": [met_tag["id"]]})

    d = client.get("/api/stats").json()
    assert "colors" in d
    assert "base" in d["colors"]
    assert "metallic" in d["colors"]

    base = d["colors"]["base"]
    assert base["total_with_color"] == 1
    assert base["without_color"] == 0
    base_names = [s["name"] for g in base["groups"] for s in g["samples"]]
    assert "Khorne Red" in base_names
    assert "Leadbelcher" not in base_names

    met = d["colors"]["metallic"]
    assert met["total_with_color"] == 1
    assert met["without_color"] == 1
    met_names = [s["name"] for g in met["groups"] for s in g["samples"]]
    assert "Leadbelcher" in met_names
    assert "Khorne Red" not in met_names


def test_warm_yellows_in_palettes_matrix_and_filters(client):
    tags = {tag["names"]["en"]: tag["id"] for tag in client.get("/api/tags").json()}
    paints = [
        ("Averland Sunset", "#fbb81c", "Base", 1),
        ("Flat Yellow", "#f6ba36", "Layer", 0),
        ("Warm Yellow", "#e6a91d", "Layer", 1),
        ("Antique Gold", "#fedf8a", "Metallic", 1),
        ("Troll Slayer Orange", "#f16c23", "Layer", 1),
        ("Orange near cutoff", "#ffa900", "Layer", 1),
        ("Nazdreg Yellow", "#6c4c00", "Contrast", 1),
    ]
    for name, hex_value, paint_type, quantity in paints:
        response = client.post("/api/paints", json={
            "name": name, "manufacturer": "Test", "hex": hex_value,
            "tag_ids": [tags[paint_type]], "quantity": quantity,
        })
        assert response.status_code == 201, response.text

    colors = client.get("/api/stats").json()["colors"]
    expected_palettes = {
        "base": {
            "yellow": {"Averland Sunset", "Flat Yellow", "Warm Yellow"},
            "orange": {"Troll Slayer Orange", "Orange near cutoff"},
            "brown": {"Nazdreg Yellow"},
        },
        "metallic": {"yellow": {"Antique Gold"}},
    }
    for palette, expected in expected_palettes.items():
        assert {
            group["id"]: {paint["name"] for paint in group["samples"]}
            for group in colors[palette]["groups"]
        } == expected
        for color_group, names in expected.items():
            response = client.get("/api/paints", params={"palette": palette, "color_group": color_group})
            assert response.status_code == 200 and {paint["name"] for paint in response.json()} == names

    matrix = colors["matrix"]
    for group in matrix["groups"]:
        for paint_type in matrix["types"]:
            cell = group["cells"].get(paint_type, {})
            params = {"color_group": group["id"], "paint_type": paint_type}
            catalog = client.get("/api/paints", params=params)
            stocked = client.get("/api/paints", params={**params, "in_stock": True})
            assert catalog.status_code == stocked.status_code == 200
            assert len(catalog.json()) == cell.get("paints", 0), params
            assert len(stocked.json()) == cell.get("in_stock", 0), params


def test_statistics_links_filter_the_full_catalog(client):
    tag_response = client.post("/api/tags", json={"name": "Metallics"})
    assert tag_response.status_code == 201, tag_response.text
    tag_id = tag_response.json()["id"]

    def add(name, **fields):
        response = client.post("/api/paints", json={"name": name, "manufacturer": "Test", **fields})
        assert response.status_code == 201, response.text

    for i in range(31):
        add(f"Metal {i:02}", hex="#717478", quantity=1, tag_ids=[tag_id])
    add("Base Grey", hex="#717478", quantity=0, barcode="12345678")
    add("Color Pending", quantity=0, tag_ids=[tag_id])

    def listed(**params):
        response = client.get("/api/paints", params=params)
        assert response.status_code == 200, response.text
        return {p["name"] for p in response.json()}

    stats = client.get("/api/stats").json()
    grey = stats["colors"]["metallic"]["groups"][0]
    assert grey["id"] == "grey"
    assert grey["paints"] == 31 and len(grey["samples"]) == 30
    metals = {f"Metal {i:02}" for i in range(31)}
    assert listed(palette="metallic", color_group="grey") == metals
    assert listed(palette="base", color_group="grey") == {"Base Grey"}
    assert listed(palette="metallic", no_color=True) == {"Color Pending"}
    assert listed(no_color=True) == {"Color Pending"}
    assert listed(no_barcode=True) == metals | {"Color Pending"}
    assert listed(no_tags=True) == {"Base Grey"}
    assert listed(in_stock=True) == metals
    assert listed(in_stock=False) == {"Base Grey", "Color Pending"}

    export = client.get("/api/export/paints.md", params={"palette": "metallic", "color_group": "grey"})
    assert export.status_code == 200
    assert "Metal 30" in export.text and "Base Grey" not in export.text


def test_color_and_storage_charts_use_existing_records(client):
    tags = {tag["names"]["en"]: tag["id"] for tag in client.get("/api/tags").json()}
    hand = next(s for s in client.get("/api/storages").json() if s["at_hand"])
    drawer = client.post("/api/storages", json={"name": "Drawer"}).json()

    def add_paint(name, maker, hex_value, qty, place, *types):
        response = client.post("/api/paints", json={
            "name": name, "manufacturer": maker, "hex": hex_value,
            "quantity": qty, "storage_id": place, "tag_ids": [tags[kind] for kind in types],
        })
        assert response.status_code == 201, response.text
        return response.json()["id"]

    metal = add_paint("Metal red", "Maker A", "#ee2222", 6, drawer["id"], "Metallic", "Layer")
    layer = add_paint("Layer red", "Maker A", "#ee2222", 0, None, "Layer")
    grey = add_paint("Airbrush grey", "Maker B", "#777777", 2, drawer["id"], "Airbrush")
    add_paint("Loose", "Maker B", None, 1, None)
    assert client.post(f"/api/paints/{metal}/add", json={"count": 1, "storage_id": hand["id"]}).is_success

    # Statistics also works when SQLite forbids writes on the connection.
    with closing(connect(client.app.state.settings.db_path)) as conn:
        conn.execute("PRAGMA query_only = ON")
        d = stats(conn)

    color_rows = {row["id"]: row["cells"] for row in d["colors"]["matrix"]["groups"]}
    assert color_rows["red"] == {
        "metallic": {"paints": 1, "in_stock": 1}, "layer": {"paints": 1, "in_stock": 0},
    }
    assert color_rows["grey"] == {"unspecified": {"paints": 1, "in_stock": 1}}
    points = {p["id"]: p for p in d["colors"]["shades"]}
    assert set(points) == {metal, layer, grey}
    assert points[metal]["hue"] == points[layer]["hue"] == 0
    assert points[grey]["hue"] is None

    found = client.get("/api/paints", params={"color_group": "red", "paint_type": "layer"})
    assert found.status_code == 200 and [row["id"] for row in found.json()] == [layer]
    stocked = client.get("/api/paints", params={"color_group": "red", "paint_type": "layer", "in_stock": True})
    assert stocked.status_code == 200 and stocked.json() == []
    export = client.get("/api/export/paints.md", params={"color_group": "red", "paint_type": "metallic"})
    assert export.status_code == 200 and "Metal red" in export.text and "Layer red" not in export.text

    assert d["repeated"]["spread_paints"][0]["locations"] == [
        {"storage_id": drawer["id"], "pots": 6}, {"storage_id": hand["id"], "pots": 1},
    ]
    drawer_mix = next(s["manufacturers"] for s in d["storages"] if s["id"] == drawer["id"])
    assert [(m["name"], m["pots"]) for m in drawer_mix] == [("Maker A", 6), ("Maker B", 2)]
    assert d["without_storage_manufacturers"][0]["pots"] == 1
    storage_colors = {s["id"]: s["colors"] for s in d["storages"]}
    assert storage_colors[drawer["id"]] == {"red": 6, "grey": 2}
    assert storage_colors[hand["id"]] == {"red": 1}
    assert d["without_storage_colors"] == {"no_color": 1}



