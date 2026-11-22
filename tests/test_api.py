from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from paint_accountant import db
from paint_accountant.app import create_app
from paint_accountant.config import load_settings


@pytest.fixture()
def client(tmp_path):
    app = create_app(load_settings(data_dir=tmp_path))
    with TestClient(app) as c:
        yield c


def _paint(client, **kw):
    body = {"name": "Mephiston Red", "manufacturer": "Citadel"} | kw
    r = client.post("/api/paints", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_starter_tags(client):
    assert client.get("/api/health").json() == {"status": "ok", "schema_version": db.SCHEMA_VERSION}
    tags = client.get("/api/tags").json()
    names = [t["name"] for t in tags]
    assert "Проливка" in names and "Контраст" in names
    wash = next(t for t in tags if t["name"] == "Проливка")
    assert set(wash["keywords"]) == {"shade", "wash", "accent"}


def test_docs_still_available(client):
    assert client.get("/docs").status_code == 200


def test_paint_crud_and_hex_normalization(client):
    p = _paint(client, hex="C01", code=" 21-03 ")
    assert p["hex"] == "#cc0011"
    assert p["code"] == "21-03"
    assert p["quantity"] == 1 and p["tags"] == []
    assert [loc["storage"]["name"] for loc in p["locations"]] == ["Под рукой"]  # default storage

    r = client.patch(f"/api/paints/{p['id']}", json={"hex": None})
    assert r.status_code == 200
    assert r.json()["hex"] is None
    assert r.json()["code"] == "21-03"  # untouched field stays

    assert client.delete(f"/api/paints/{p['id']}").status_code == 204
    assert client.get(f"/api/paints/{p['id']}").status_code == 404


def test_invalid_input(client):
    assert client.post("/api/paints", json={"name": "X", "manufacturer": "Y", "hex": "zzz"}).status_code == 422
    assert client.post("/api/paints", json={"name": " ", "manufacturer": "Y"}).status_code == 422
    assert client.post("/api/paints", json={"name": "X", "manufacturer": "Y", "quantity": -1}).status_code == 422
    assert client.post("/api/paints", json={"name": "X", "manufacturer": "Y", "storage_id": 999}).status_code == 422
    assert client.post("/api/paints", json={"name": "X", "manufacturer": "Y", "tag_ids": [999]}).status_code == 422
    p = _paint(client)
    assert client.patch(f"/api/paints/{p['id']}", json={"name": None}).status_code == 422


def test_duplicate_paint_is_case_insensitive_including_cyrillic(client):
    _paint(client, name="Кровь дракона", manufacturer="Кимера")
    r = client.post("/api/paints", json={"name": "кровь ДРАКОНА", "manufacturer": "кимера"})
    assert r.status_code == 409
    # same name, different code is a different paint
    _paint(client, name="Кровь дракона", manufacturer="Кимера", code="K-01")


def test_search_and_filters(client):
    box = client.post("/api/storages", json={"name": "Коробка 1"}).json()
    desk = client.post("/api/storages", json={"name": "Ящик у стола", "at_hand": True}).json()
    tags = {t["name"]: t["id"] for t in client.get("/api/tags").json()}

    a = _paint(client, name="Nuln Oil", storage_id=box["id"], tag_ids=[tags["Проливка"]])
    b = _paint(client, name="Black Templar", storage_id=desk["id"], tag_ids=[tags["Контраст"]])
    c = _paint(client, name="Зелёная тень", manufacturer="Kimera", storage_id=None)
    d = _paint(client, name="Abaddon Black", quantity=0)

    ids = lambda r: {p["id"] for p in r.json()}  # noqa: E731
    assert ids(client.get("/api/paints", params={"q": "nuln"})) == {a["id"]}
    assert ids(client.get("/api/paints", params={"q": "ЗЕЛЁН"})) == {c["id"]}
    assert ids(client.get("/api/paints", params={"q": "citadel"})) == {a["id"], b["id"], d["id"]}
    assert ids(client.get("/api/paints", params={"storage_id": box["id"]})) == {a["id"]}
    assert ids(client.get("/api/paints", params={"no_storage": True})) == {c["id"]}
    assert ids(client.get("/api/paints", params={"at_hand": True})) == {b["id"]}
    assert ids(client.get("/api/paints", params={"in_stock": False})) == {d["id"]}
    assert ids(client.get("/api/paints", params={"tag_id": tags["Проливка"]})) == {a["id"]}
    assert ids(client.get("/api/paints", params=[("tag_id", tags["Проливка"]), ("tag_id", tags["Контраст"])])) == set()
    assert ids(client.get("/api/paints", params={"no_tags": True})) == {c["id"], d["id"]}
    # a tag and "no tags at all" contradict each other, so the tag is ignored
    assert ids(client.get("/api/paints", params=[("no_tags", True), ("tag_id", tags["Проливка"])])) == {c["id"], d["id"]}
    assert ids(client.get("/api/paints", params={"q": "%"})) == set()  # LIKE wildcards are escaped

    makers = {m["name"]: m["paint_count"] for m in client.get("/api/manufacturers").json()}
    assert makers["Citadel"] == 3 and makers["Kimera"] == 1 and makers["Tamiya"] == 0
    assert [m["name"] for m in client.get("/api/manufacturers", params={"q": "kim"}).json()] == ["Kimera"]
    kimera = next(m["id"] for m in client.get("/api/manufacturers").json() if m["name"] == "Kimera")
    assert ids(client.get("/api/paints", params={"manufacturer_id": kimera})) == {c["id"]}
    assert ids(client.get("/api/paints", params={"manufacturer": "citadel"})) == {a["id"], b["id"], d["id"]}


def test_storages(client):
    s = client.post("/api/storages", json={"name": "Коробка 2", "nfc_tag": "  04:A2:B3 "}).json()
    assert s["at_hand"] is False and s["paint_count"] == 0 and s["nfc_tag"] == "04:A2:B3"
    assert client.post("/api/storages", json={"name": "коробка 2"}).status_code == 409

    p = _paint(client, storage_id=s["id"], quantity=3)
    s2 = client.get(f"/api/storages/{s['id']}").json()
    assert s2["paint_count"] == 1 and s2["pot_count"] == 3

    r = client.patch(f"/api/storages/{s['id']}", json={"at_hand": True, "name": "Органайзер"})
    assert r.json()["at_hand"] is True and r.json()["name"] == "Органайзер"
    assert client.get(f"/api/paints/{p['id']}").json()["locations"][0]["storage"]["at_hand"] is True

    # deleting a storage keeps its pots, they just lose the storage
    assert client.delete(f"/api/storages/{s['id']}").status_code == 204
    locs = client.get(f"/api/paints/{p['id']}").json()["locations"]
    assert locs == [{"storage": None, "quantity": 3}]


def test_tags_crud_and_paint_tags(client):
    t = client.post("/api/tags", json={"name": "Флуоресцент", "color": "0f0"}).json()
    assert t["color"] == "#00ff00"
    assert client.post("/api/tags", json={"name": "флуоресцент"}).status_code == 409

    p = _paint(client, tag_ids=[t["id"]])
    assert [x["name"] for x in p["tags"]] == ["Флуоресцент"]
    p = client.patch(f"/api/paints/{p['id']}", json={"tag_ids": []}).json()
    assert p["tags"] == []

    client.patch(f"/api/paints/{p['id']}", json={"tag_ids": [t["id"]]})
    assert client.delete(f"/api/tags/{t['id']}").status_code == 204
    assert client.get(f"/api/paints/{p['id']}").json()["tags"] == []


def test_reopen_keeps_data(tmp_path):
    settings = load_settings(data_dir=tmp_path)
    with TestClient(create_app(settings)) as c:
        _paint(c)
    with TestClient(create_app(settings)) as c:
        assert len(c.get("/api/paints").json()) == 1
        assert len(c.get("/api/tags").json()) == len(db.STARTER_TAGS)  # starter tags not duplicated


def test_starter_manufacturers(client):
    names = [m["name"] for m in client.get("/api/manufacturers").json()]
    assert names == ["AK", "Army Painter", "Citadel", "Green Stuff World", "Kaleido", "Kimera",
                     "Mr. Hobby", "Scale75", "Tamiya", "Vallejo"]


def test_paint_by_manufacturer_id_or_name(client):
    vallejo = next(m for m in client.get("/api/manufacturers").json() if m["name"] == "Vallejo")
    p = _paint(client, manufacturer=None, manufacturer_id=vallejo["id"], name="Dead White")
    assert p["manufacturer"] == "Vallejo" and p["manufacturer_id"] == vallejo["id"]

    # name matches an existing manufacturer ignoring case — no duplicate created
    p2 = _paint(client, manufacturer="vallejo", name="Black")
    assert p2["manufacturer_id"] == vallejo["id"]

    # a new name is added to the list
    p3 = _paint(client, manufacturer="Pro Acryl", name="Black Rock")
    assert "Pro Acryl" in [m["name"] for m in client.get("/api/manufacturers").json()]

    # moving a paint to another manufacturer
    ak = next(m for m in client.get("/api/manufacturers").json() if m["name"] == "AK")
    moved = client.patch(f"/api/paints/{p3['id']}", json={"manufacturer_id": ak["id"]}).json()
    assert moved["manufacturer"] == "AK"

    assert client.post("/api/paints", json={"name": "X"}).status_code == 422
    assert client.post("/api/paints", json={"name": "X", "manufacturer_id": 999}).status_code == 422


def test_manufacturer_crud(client):
    # one that a new database doesn't start with, so it is this test's to create and delete
    m = client.post("/api/manufacturers", json={"name": " Monument Hobbies "}).json()
    assert m["name"] == "Monument Hobbies" and m["paint_count"] == 0
    assert client.post("/api/manufacturers", json={"name": "monument hobbies"}).status_code == 409
    assert client.post("/api/manufacturers", json={"name": "army painter"}).status_code == 409  # a starter one
    assert client.post("/api/manufacturers", json={"name": "  "}).status_code == 422

    r = client.patch(f"/api/manufacturers/{m['id']}", json={"name": "Monument Hobbies LLC"})
    assert r.json()["name"] == "Monument Hobbies LLC"
    assert client.patch(f"/api/manufacturers/{m['id']}", json={"name": "citadel"}).status_code == 409

    p = _paint(client, manufacturer=None, manufacturer_id=m["id"], name="Matt Black")
    assert client.delete(f"/api/manufacturers/{m['id']}").status_code == 409  # still has paints
    client.delete(f"/api/paints/{p['id']}")
    assert client.delete(f"/api/manufacturers/{m['id']}").status_code == 204
    assert client.delete(f"/api/manufacturers/{m['id']}").status_code == 404


def test_paint_has_permanent_uuid_and_can_be_found_by_it(client):
    a = _paint(client)
    b = _paint(client, name="Nuln Oil")
    assert len(a["uuid"]) == 36 and a["uuid"] != b["uuid"]

    got = client.get(f"/api/paints/by-uuid/{a['uuid']}")
    assert got.status_code == 200 and got.json()["id"] == a["id"]
    # upper case and braces, as some tools write them
    assert client.get(f"/api/paints/by-uuid/{{{a['uuid'].upper()}}}").json()["id"] == a["id"]
    assert client.get("/api/paints/by-uuid/00000000-0000-4000-8000-000000000000").status_code == 404

    # editing doesn't touch it, and a uuid sent in a patch is ignored
    patched = client.patch(f"/api/paints/{a['id']}", json={"name": "Evil Sunz Scarlet", "uuid": b["uuid"]}).json()
    assert patched["uuid"] == a["uuid"]

    several = client.get("/api/paints", params=[("uuid", a["uuid"]), ("uuid", b["uuid"].upper())]).json()
    assert {p["id"] for p in several} == {a["id"], b["id"]}
    assert client.get("/api/paints", params={"uuid": a["uuid"]}).json()[0]["id"] == a["id"]


def test_sort(client):
    a = _paint(client, name="Zandri Dust", quantity=1)
    b = _paint(client, name="Abaddon Black", quantity=3, storage_id=None)
    c = _paint(client, name="Basilicanum Grey", manufacturer="AK", quantity=2, storage_id=None)

    order = lambda **p: [x["id"] for x in client.get("/api/paints", params=p).json()]  # noqa: E731
    assert order() == [c["id"], b["id"], a["id"]]                     # AK first, then Citadel by name
    assert order(sort="maker") == order()
    assert order(sort="name") == [b["id"], c["id"], a["id"]]
    assert order(sort="qty_desc") == [b["id"], c["id"], a["id"]]
    assert order(sort="qty_asc") == [a["id"], c["id"], b["id"]]
    assert order(sort="new")[0] == c["id"]                            # same second -> newest id first
    assert client.get("/api/paints", params={"sort": "hex"}).status_code == 422


def test_bulk_move_and_tags(client):
    box = client.post("/api/storages", json={"name": "Коробка 1"}).json()
    box2 = client.post("/api/storages", json={"name": "Коробка 2"}).json()
    tags = {t["name"]: t["id"] for t in client.get("/api/tags").json()}
    a = _paint(client, name="Nuln Oil", quantity=2, storage_id=box["id"])
    b = _paint(client, name="Agrax Earthshade", storage_id=None)
    client.post(f"/api/paints/{b['id']}/add", json={"storage_id": box2["id"]})
    c = _paint(client, name="Abaddon Black", quantity=0)

    bulk = lambda **body: client.post("/api/paints/bulk", json=body)  # noqa: E731
    locs = lambda p: {(l["storage"] or {}).get("id"): l["quantity"] for l in p["locations"]}  # noqa: E731

    # everything to box 1: b gathers its two pots there, a is already there, c has no pots
    r = bulk(paint_ids=[a["id"], b["id"], c["id"]], action="move", to_storage_id=box["id"])
    assert r.status_code == 200, r.text
    got = {p["id"]: p for p in r.json()["paints"]}
    assert r.json()["changed"] == 1
    assert locs(got[a["id"]]) == {box["id"]: 2} and locs(got[b["id"]]) == {box["id"]: 2} and locs(got[c["id"]]) == {}

    # only what is in box 1 goes to "without storage"
    client.post(f"/api/paints/{a['id']}/add", json={"storage_id": box2["id"]})
    r = bulk(paint_ids=[a["id"]], action="move", from_storage_id=box["id"], to_storage_id=None)
    assert locs(r.json()["paints"][0]) == {None: 2, box2["id"]: 1}
    assert bulk(paint_ids=[a["id"]], action="move", from_storage_id=box["id"], to_storage_id=box["id"]).status_code == 422

    # tags: added once, the second time nothing changes; removed only where present
    wash = tags["Проливка"]
    r = bulk(paint_ids=[a["id"], b["id"]], action="add_tags", tag_ids=[wash])
    assert r.json()["changed"] == 2
    assert bulk(paint_ids=[a["id"], b["id"]], action="add_tags", tag_ids=[wash]).json()["changed"] == 0
    r = bulk(paint_ids=[a["id"], c["id"]], action="remove_tags", tag_ids=[wash])
    assert r.json()["changed"] == 1
    tagged = {p["id"]: [t["id"] for t in p["tags"]] for p in client.get("/api/paints").json()}
    assert tagged[a["id"]] == [] and tagged[b["id"]] == [wash]

    # bad input changes nothing
    assert bulk(paint_ids=[a["id"], 9999], action="add_tags", tag_ids=[wash]).status_code == 404
    assert client.get(f"/api/paints/{a['id']}").json()["tags"] == []
    assert bulk(paint_ids=[a["id"]], action="add_tags", tag_ids=[9999]).status_code == 422
    assert bulk(paint_ids=[a["id"]], action="add_tags").status_code == 422
    assert bulk(paint_ids=[a["id"]], action="move", to_storage_id=9999).status_code == 422
    assert bulk(paint_ids=[], action="move").status_code == 422


def test_duplicate_paint_tells_which_paint_exists_so_pots_can_go_to_another_storage(client):
    box = client.post("/api/storages", json={"name": "Коробка 1"}).json()
    stand = client.post("/api/storages", json={"name": "Тумба"}).json()
    first = client.post("/api/paints", json={"name": "Кровь дракона", "manufacturer": "Кимера",
                                             "storage_id": box["id"]}).json()
    r = client.post("/api/paints", json={"name": "кровь дракона", "manufacturer": "кимера",
                                         "storage_id": stand["id"]})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "paint_exists" and detail["paint_id"] == first["id"]
    # what the form does next: put the pot into the other storage of the same paint
    added = client.post(f"/api/paints/{detail['paint_id']}/add", json={"count": 1, "storage_id": stand["id"]})
    assert added.status_code == 200
    assert {loc["storage"]["id"]: loc["quantity"] for loc in added.json()["paint"]["locations"]} == {
        box["id"]: 1, stand["id"]: 1}


def test_merge_paints_moves_pots_tags_and_picks_barcode(client):
    box = client.post("/api/storages", json={"name": "Коробка 1"}).json()
    stand = client.post("/api/storages", json={"name": "Тумба"}).json()
    tag = client.get("/api/tags").json()[0]
    old = client.post("/api/paints", json={"name": "Doombull Brown", "manufacturer": "Citadel", "code": "LAYER",
                                           "barcode": "111", "storage_id": box["id"]}).json()
    new = client.post("/api/paints", json={"name": "Doombull Brown", "manufacturer": "Citadel",
                                           "barcode": "222", "tag_ids": [tag["id"]],
                                           "storage_id": stand["id"], "quantity": 2}).json()
    r = client.post(f"/api/paints/{old['id']}/merge", json={"from_id": new["id"], "barcode": "from"})
    assert r.status_code == 200, r.text
    merged = r.json()
    assert merged["id"] == old["id"] and merged["barcode"] == "222" and merged["code"] == "LAYER"
    assert merged["quantity"] == 3 and [t["id"] for t in merged["tags"]] == [tag["id"]]
    assert {loc["storage"]["id"]: loc["quantity"] for loc in merged["locations"]} == {box["id"]: 1, stand["id"]: 2}
    assert client.get(f"/api/paints?q=Doombull").json()[0]["id"] == old["id"]
    assert len(client.get("/api/paints?q=Doombull").json()) == 1
    assert client.post(f"/api/paints/{old['id']}/merge", json={"from_id": old["id"]}).status_code == 422
    assert client.post(f"/api/paints/{old['id']}/merge", json={"from_id": 9999}).status_code == 404


def test_search_every_word_in_any_field(client):
    vallejo = client.post("/api/manufacturers", json={"name": "Vallejo2"}).json()["id"]
    wash = client.post("/api/tags", json={"name": "Смывка", "names": {"en": "Rinse"}}).json()["id"]
    black = _paint(client, name="Black", manufacturer_id=vallejo, code="70.950", barcode="8429551709507")
    red = _paint(client, name="Flat Red", manufacturer_id=vallejo, code="70.957", tag_ids=[wash])
    other = _paint(client, name="Abaddon Black", manufacturer="Citadel", code="21-25")

    def found(q):
        return {p["id"] for p in client.get("/api/paints", params={"q": q}).json()}

    assert found("black") == {black["id"], other["id"]}
    assert found("vallejo2 black") == {black["id"]}          # manufacturer + name
    assert found("black 70.950") == {black["id"]}            # name + code
    assert found("  BLACK   vallejo2 ") == {black["id"]}     # order, case and spaces don't matter
    assert found("70950") == {black["id"]}                   # the code without its dot
    assert found("2125") == {other["id"]}
    assert found("8429551709507") == {black["id"]}           # barcode
    assert found("95517") == {black["id"]}                   # a part of it
    assert found("смывка") == {red["id"]} == found("rinse")  # tag, in either language
    assert found("vallejo2 смывка") == {red["id"]}
    assert found("vallejo2 citadel") == set()                # every word must be found
    assert found("100%") == set() and found("_") == set()    # LIKE wildcards are plain characters


def test_names_are_tidied_on_saving(client):
    p = client.post("/api/paints", json={"name": "  \u200bNuln \t  Oil\u00a0", "manufacturer": "  Citadel ",
                                         "code": " 24-14 ", "barcode": " 5011921026586 "}).json()
    assert (p["name"], p["manufacturer"], p["code"], p["barcode"]) == ("Nuln Oil", "Citadel", "24-14", "5011921026586")
    assert client.patch(f"/api/paints/{p['id']}", json={"name": "   Nuln   Oil 2 "}).json()["name"] == "Nuln Oil 2"
    assert client.patch(f"/api/paints/{p['id']}", json={"name": "   "}).status_code == 422
    assert client.post("/api/paints", json={"name": " \u200b ", "manufacturer": "Citadel"}).status_code == 422
    # a name that differs only by spaces is the same paint
    assert client.post("/api/paints", json={"name": " Nuln  Oil 2", "manufacturer": "Citadel", "code": "24-14"}
                       ).status_code == 409

    assert client.post("/api/manufacturers", json={"name": "  Two   Thin  Coats "}).json()["name"] == "Two Thin Coats"
    tag = client.post("/api/tags", json={"name": "  Глейз ", "names": {"en": " Glaze  "}}).json()
    assert tag["names"] == {"ru": "Глейз", "en": "Glaze"}
    assert client.patch(f"/api/tags/{tag['id']}", json={"name": "  Глейз  2 ", "lang": "ru"}).json()["name"] == "Глейз 2"
    box = client.post("/api/storages", json={"name": "   Коробка   7 "}).json()
    assert box["name"] == "Коробка 7"
    assert client.patch(f"/api/storages/{box['id']}", json={"name": " Ящик "}).json()["name"] == "Ящик"
    assert client.post("/api/storages", json={"name": "ящик  "}).status_code == 409


def test_similar_paints_api(client):
    # Tags
    met_tag = next(t for t in client.get("/api/tags").json() if "метал" in t["name"].lower() or "metal" in t["name"].lower())
    tech_tag = next(t for t in client.get("/api/tags").json() if "техн" in t["name"].lower() or "tech" in t["name"].lower())

    # Add paints
    p_gold1 = client.post("/api/paints", json={
        "name": "Gold 1", "manufacturer": "TestMaker", "hex": "#ffd700", "tag_ids": [met_tag["id"]], "quantity": 1
    }).json()
    p_gold2 = client.post("/api/paints", json={
        "name": "Gold 2", "manufacturer": "TestMaker", "hex": "#ffd800", "tag_ids": [met_tag["id"]], "quantity": 1
    }).json()
    p_yellow = client.post("/api/paints", json={
        "name": "Yellow Non-metal", "manufacturer": "TestMaker", "hex": "#ffd700", "quantity": 1
    }).json()
    p_varnish = client.post("/api/paints", json={
        "name": "Matt Varnish", "manufacturer": "TestMaker", "hex": "#ffd700", "tag_ids": [tech_tag["id"]], "quantity": 1
    }).json()
    p_no_hex = client.post("/api/paints", json={
        "name": "Unknown Hex", "manufacturer": "TestMaker", "quantity": 1
    }).json()

    # 1. Search for p_gold1 (metallic):
    # Under same_type=True, must match p_gold2 (metallic), but NOT p_yellow (non-metal) and NOT p_varnish (technical)
    r1 = client.get(f"/api/paints/{p_gold1['id']}/similar").json()
    assert r1["status"] == "ok"
    assert r1["target"]["category"] == "metallic"
    matches1 = r1["matches"]
    assert len(matches1) == 1
    assert matches1[0]["id"] == p_gold2["id"]
    assert matches1[0]["category"] == "metallic"

    # 2. Search for p_yellow (base):
    # Must NOT match p_gold1 or p_gold2 (metallic), and NOT p_varnish
    r2 = client.get(f"/api/paints/{p_yellow['id']}/similar").json()
    assert r2["status"] == "ok"
    assert r2["target"]["category"] == "base"
    for m in r2["matches"]:
        assert m["category"] == "base"

    # 3. Technical paint returns status 'technical'
    r3 = client.get(f"/api/paints/{p_varnish['id']}/similar").json()
    assert r3["status"] == "technical"
    assert len(r3["matches"]) == 0

    # 4. Paint with no hex returns status 'no_hex'
    r4 = client.get(f"/api/paints/{p_no_hex['id']}/similar").json()
    assert r4["status"] == "no_hex"
    assert len(r4["matches"]) == 0

    # 5. Combined wash / contrast / ink group
    ink_tag = next(t for t in client.get("/api/tags").json() if "чернил" in t["name"].lower() or "ink" in t["name"].lower())
    contrast_tag = next(t for t in client.get("/api/tags").json() if "контраст" in t["name"].lower() or "contrast" in t["name"].lower())
    oil_tag = next(t for t in client.get("/api/tags").json() if "масл" in t["name"].lower() or "oil" in t["name"].lower())

    p_ink1 = client.post("/api/paints", json={
        "name": "Ink Blue 1", "manufacturer": "TestMaker", "hex": "#0000ff", "tag_ids": [ink_tag["id"]], "quantity": 1
    }).json()
    p_ink2 = client.post("/api/paints", json={
        "name": "Ink Blue 2", "manufacturer": "TestMaker", "hex": "#0000ee", "tag_ids": [ink_tag["id"]], "quantity": 1
    }).json()
    p_contrast = client.post("/api/paints", json={
        "name": "Contrast Blue", "manufacturer": "TestMaker", "hex": "#0000fd", "tag_ids": [contrast_tag["id"]], "quantity": 1
    }).json()

    # Ink matches both other Ink and Contrast (united into wash_contrast_ink), but not Base or Metallic
    r_ink = client.get(f"/api/paints/{p_ink1['id']}/similar").json()
    assert r_ink["target"]["category"] == "wash_contrast_ink"
    assert len(r_ink["matches"]) == 2
    matched_ids = {m["id"] for m in r_ink["matches"]}
    assert matched_ids == {p_ink2["id"], p_contrast["id"]}
    for m in r_ink["matches"]:
        assert m["category"] == "wash_contrast_ink"

    # Contrast also matches Ink and other Contrasts
    r_contrast = client.get(f"/api/paints/{p_contrast['id']}/similar").json()
    assert r_contrast["target"]["category"] == "wash_contrast_ink"
    assert len(r_contrast["matches"]) == 2

    # 6. Oil paints isolation: Oil matches only Oil!
    p_oil1 = client.post("/api/paints", json={
        "name": "Oil Blue 1", "manufacturer": "TestMaker", "hex": "#0000ff", "tag_ids": [oil_tag["id"]], "quantity": 1
    }).json()
    p_oil2 = client.post("/api/paints", json={
        "name": "Oil Blue 2", "manufacturer": "TestMaker", "hex": "#0000ee", "tag_ids": [oil_tag["id"]], "quantity": 1
    }).json()

    r_oil = client.get(f"/api/paints/{p_oil1['id']}/similar").json()
    assert r_oil["target"]["category"] == "oil"
    assert len(r_oil["matches"]) == 1
    assert r_oil["matches"][0]["id"] == p_oil2["id"]
    assert r_oil["matches"][0]["category"] == "oil"


