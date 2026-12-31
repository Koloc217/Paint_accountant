"""Data access: all SQL lives here, the API layer only calls these functions.

Text comparisons for search and duplicate checks go through `py_lower`
(Python's str.lower registered in SQLite), because SQLite's own LIKE and
NOCASE only fold ASCII letters — Cyrillic names would otherwise be
case-sensitive.
"""

from __future__ import annotations

import colorsys
import re
import sqlite3
from typing import Any, Iterable

from .color_math import (
    PAINT_CATEGORIES,
    classify_paint_category,
    delta_e_76,
    delta_e_cie2000,
    hex_to_lab,
    perception_rating,
)
from .textclean import clean_text


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class PaintExists(Conflict):
    """A paint with this manufacturer, name and code is already in the catalog."""

    def __init__(self, paint_id: int, message: str):
        super().__init__(message)
        self.paint_id = paint_id


class InvalidReference(Exception):
    pass


class DuplicateAtHand(Exception):
    """Adding a pot to an "at hand" storage that already holds this paint — needs confirmation."""

    def __init__(self, storage: dict, have: int, suggest: dict | None):
        super().__init__(f"this paint is already in '{storage['name']}' ({have}); confirm with allow_duplicate")
        self.storage = storage
        self.have = have
        self.suggest = suggest


def register_functions(conn: sqlite3.Connection) -> None:
    conn.create_function(
        "py_lower", 1, lambda s: s.lower() if isinstance(s, str) else s, deterministic=True
    )
    conn.create_function("py_clean", 1, clean_text, deterministic=True)
    conn.create_function("paint_color_group", 1, _paint_color_group, deterministic=True)


def _like_pattern(text: str) -> str:
    escaped = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# what the search looks through, per word of the query
_SEARCH_FIELDS = ("py_lower(ifnull(s.name, ''))", "py_lower(p.name)", "py_lower(m.name)", "py_lower(ifnull(p.code, ''))", "ifnull(p.barcode, '')")
# a code without its dots, dashes and spaces: "70950" finds "70.950", "xf1" finds "XF-1"
_CODE_SQUASHED = ("replace(replace(replace(replace(py_lower(ifnull(p.code, '')), '.', ''), '-', ''), ' ', ''), '/', '')")
_SEARCH_TAG = ("EXISTS (SELECT 1 FROM paint_tag pt JOIN tag_name tn ON tn.tag_id = pt.tag_id"
               " WHERE pt.paint_id = p.id AND py_lower(tn.name) LIKE ? ESCAPE '\\')")


def _search_words(q: str | None) -> list[str]:
    return clean_text(q or "").lower().split()[:10]


def _word_clause(word: str) -> tuple[str, list[str]]:
    """One word of the query must be in the name, the manufacturer, the code, the barcode
    or a tag name (in any interface language). Every word has to be found somewhere, so
    "vallejo black" and "black 70.950" narrow the list instead of emptying it."""
    pattern = _like_pattern(word)
    parts = [f"{field} LIKE ? ESCAPE '\\'" for field in _SEARCH_FIELDS]
    args = [pattern] * len(_SEARCH_FIELDS)
    squashed = re.sub(r"[.\-/\s]", "", word)
    if squashed and squashed != word:
        parts.append(f"{_CODE_SQUASHED} LIKE ? ESCAPE '\\'")
        args.append(_like_pattern(squashed))
    elif len(squashed) >= 3 and any(ch.isdigit() for ch in squashed):
        parts.append(f"{_CODE_SQUASHED} LIKE ? ESCAPE '\\'")
        args.append(pattern)
    parts.append(_SEARCH_TAG)
    args.append(pattern)
    return "(" + " OR ".join(parts) + ")", args


def _paint_key(name: str) -> str:
    return " ".join((name or "").lower().split())


def _unique_counts(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict[Any, int]:
    """How many different paints each group has; `sql` yields (grp, manufacturer_id, series_id, name, code).

    The same paint entered twice (same manufacturer and name) counts once. Same name with
    different codes are different paints (Vallejo "Black" 70.950 and 72.051); an entry
    without a code joins the others of that name.
    """
    codes: dict[Any, dict[tuple, set]] = {}
    for grp, maker_id, series_id, name, code in conn.execute(sql, params):
        per_name = codes.setdefault(grp, {}).setdefault((maker_id, series_id, _paint_key(name)), set())
        code = _paint_key(code or "").replace(" ", "")
        if code:
            per_name.add(code)
    return {grp: sum(max(1, len(c)) for c in names.values()) for grp, names in codes.items()}


def _set_unique_counts(rows: list[dict], conn: sqlite3.Connection, sql: str) -> list[dict]:
    counts = _unique_counts(conn, sql)
    for r in rows:
        r["paint_count"] = counts.get(r["id"], 0)
    return rows


_STORAGE_PAINTS = """SELECT l.storage_id, p.manufacturer_id, p.series_id, p.name, p.code
                     FROM paint_location l JOIN paint p ON p.id = l.paint_id"""
_MANUFACTURER_PAINTS = "SELECT manufacturer_id, manufacturer_id, series_id, name, code FROM paint"
_TAG_PAINTS = """SELECT pt.tag_id, p.manufacturer_id, p.series_id, p.name, p.code
                 FROM paint_tag pt JOIN paint p ON p.id = pt.paint_id"""


# ======================= settings =======================

def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    """Part of the caller's transaction: call inside `with conn:`."""
    if value is None:
        conn.execute("DELETE FROM setting WHERE key = ?", (key,))
    else:
        conn.execute("INSERT INTO setting (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


# ======================= names per language =======================

# Interface languages. Tags and storages have a name in each; "name" in answers is the
# Russian one, "names" has all of them (the page shows the one for its language).
LANGS = ("ru", "en")

# the Russian name of a storage in SQL: for sorting and for code that needs one name
STORAGE_RU = "(SELECT sn.name FROM storage_name sn WHERE sn.storage_id = {0}.id AND sn.lang = 'ru')"


def _names_of(conn: sqlite3.Connection, table: str, key: str) -> dict[int, dict[str, str]]:
    names: dict[int, dict[str, str]] = {}
    for r in conn.execute(f"SELECT {key} AS id, lang, name FROM {table}"):
        names.setdefault(r["id"], {})[r["lang"]] = r["name"]
    return names


def _with_names(item: dict, names: dict[int, dict[str, str]]) -> dict:
    own = names.get(item["id"], {})
    item["names"] = {lang: own.get(lang) or next(iter(own.values()), "") for lang in LANGS}
    item["name"] = item["names"][LANGS[0]]
    return item


def _clean_names(names: dict | None) -> dict[str, str]:
    return {lang: clean_text(v) for lang, v in (names or {}).items() if lang in LANGS and v and clean_text(v)}


def _names_change(changes: dict) -> dict[str, str]:
    """"name" + "lang" -> that language; "name" alone -> every language; plus "names"."""
    names = _clean_names(changes.get("names"))
    name = clean_text(changes.get("name") or "")
    if name:
        lang = changes.get("lang")
        names.update({lang: name} if lang in LANGS else {lg: name for lg in LANGS})
    return names


def _set_names(conn: sqlite3.Connection, table: str, key: str, item_id: int, names: dict[str, str],
               what: str) -> None:
    for lang, name in names.items():
        row = conn.execute(
            f"SELECT {key} FROM {table} WHERE lang = ? AND py_lower(name) = py_lower(?) AND {key} IS NOT ?",
            (lang, name, item_id),
        ).fetchone()
        if row:
            raise Conflict(f"{what} named '{name}' already exists")
    conn.executemany(
        f"INSERT INTO {table} ({key}, lang, name) VALUES (?, ?, ?) "
        f"ON CONFLICT ({key}, lang) DO UPDATE SET name = excluded.name",
        [(item_id, lang, name) for lang, name in names.items()],
    )


def _storage_names(conn: sqlite3.Connection) -> dict[int, dict[str, str]]:
    return _names_of(conn, "storage_name", "storage_id")


def _tag_names(conn: sqlite3.Connection) -> dict[int, dict[str, str]]:
    return _names_of(conn, "tag_name", "tag_id")


# ======================= storages =======================

_STORAGE_SELECT = """
    SELECT s.id, s.nfc_tag, s.at_hand, s.is_default, s.copies_storage_id,
           count(l.paint_id)               AS paint_count,
           coalesce(sum(l.quantity), 0)    AS pot_count
    FROM storage s
    LEFT JOIN paint_location l ON l.storage_id = s.id
"""


def _storage_row(row: sqlite3.Row, names: dict[int, dict[str, str]]) -> dict[str, Any]:
    d = _with_names(dict(row), names)
    d["at_hand"] = bool(d["at_hand"])
    d["is_default"] = bool(d["is_default"])
    cid = d["copies_storage_id"]
    d["copies_storage"] = _with_names({"id": cid}, names) if cid else None
    return d


def list_storages(conn: sqlite3.Connection, at_hand: bool | None = None) -> list[dict]:
    sql = _STORAGE_SELECT
    params: list[Any] = []
    if at_hand is not None:
        sql += " WHERE s.at_hand = ?"
        params.append(int(at_hand))
    sql += f" GROUP BY s.id ORDER BY s.is_default DESC, s.at_hand DESC, py_lower({STORAGE_RU.format('s')})"
    names = _storage_names(conn)
    return _set_unique_counts([_storage_row(r, names) for r in conn.execute(sql, params)], conn, _STORAGE_PAINTS)


def get_storage(conn: sqlite3.Connection, storage_id: int) -> dict:
    row = conn.execute(_STORAGE_SELECT + " WHERE s.id = ? GROUP BY s.id", (storage_id,)).fetchone()
    if row is None:
        raise NotFound(f"storage {storage_id} not found")
    return _set_unique_counts([_storage_row(row, _storage_names(conn))], conn, _STORAGE_PAINTS)[0]


def default_storage_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM storage WHERE is_default = 1").fetchone()
    return row["id"] if row else None


def _check_copies_target(conn: sqlite3.Connection, storage_id: int | None, copies_id: int | None) -> None:
    if copies_id is None:
        return
    if copies_id == storage_id:
        raise InvalidReference("a storage can't be its own copies storage")
    if conn.execute("SELECT 1 FROM storage WHERE id = ?", (copies_id,)).fetchone() is None:
        raise InvalidReference(f"storage {copies_id} does not exist")


def create_storage(conn: sqlite3.Connection, data: dict) -> dict:
    """A new storage gets the same name in every language, unless "names" gives some of them."""
    name = clean_text(data["name"])
    given = _clean_names(data.get("names"))
    with conn:
        _check_copies_target(conn, None, data.get("copies_storage_id"))
        if data.get("is_default"):
            conn.execute("UPDATE storage SET is_default = 0 WHERE is_default = 1")
        storage_id = conn.execute(
            "INSERT INTO storage (nfc_tag, at_hand, is_default, copies_storage_id) VALUES (?, ?, ?, ?)",
            (
                data.get("nfc_tag"),
                int(data.get("at_hand", False)),
                int(bool(data.get("is_default"))),
                data.get("copies_storage_id"),
            ),
        ).lastrowid
        _set_names(conn, "storage_name", "storage_id", storage_id,
                   {lang: given.get(lang, name) for lang in LANGS}, "storage")
    return get_storage(conn, storage_id)


def update_storage(conn: sqlite3.Connection, storage_id: int, changes: dict) -> dict:
    """"name" with "lang" renames the storage in that language; "name" alone — in every language."""
    get_storage(conn, storage_id)
    if "name" in changes and (changes["name"] is None or not clean_text(changes["name"])):
        raise InvalidReference("name must not be empty")
    names = _names_change(changes)
    for key in ("name", "lang", "names"):
        changes.pop(key, None)
    with conn:
        if names:
            _set_names(conn, "storage_name", "storage_id", storage_id, names, "storage")
        if "copies_storage_id" in changes:
            _check_copies_target(conn, storage_id, changes["copies_storage_id"])
        # null means "leave as is"; the default storage can only be moved to another one
        # (is_default=true there), never cleared, or new pots would have nowhere to go
        if changes.get("at_hand") is None:
            changes.pop("at_hand", None)
        if not changes.get("is_default"):
            changes.pop("is_default", None)
        for flag in ("at_hand", "is_default"):
            if flag in changes:
                changes[flag] = int(bool(changes[flag]))
        if not changes:
            return get_storage(conn, storage_id)
        if changes.get("is_default"):
            conn.execute("UPDATE storage SET is_default = 0 WHERE is_default = 1 AND id != ?", (storage_id,))
        sets = ", ".join(f"{col} = ?" for col in changes)
        conn.execute(
            f"UPDATE storage SET {sets}, updated_at = datetime('now') WHERE id = ?",
            [*changes.values(), storage_id],
        )
    return get_storage(conn, storage_id)


def delete_storage(conn: sqlite3.Connection, storage_id: int) -> None:
    """Pots that were inside stay in the catalog, without a storage.
    The default storage can't be deleted — make another one default first."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        s = get_storage(conn, storage_id)
        if s["is_default"]:
            raise Conflict("the default storage can't be deleted; make another storage default first")
        for row in conn.execute(
            "SELECT paint_id, quantity FROM paint_location WHERE storage_id = ?", (storage_id,)
        ).fetchall():
            _change(conn, row["paint_id"], None, row["quantity"])
        conn.execute("DELETE FROM paint_location WHERE storage_id = ?", (storage_id,))
        conn.execute("UPDATE storage SET copies_storage_id = NULL WHERE copies_storage_id = ?", (storage_id,))
        conn.execute("DELETE FROM storage WHERE id = ?", (storage_id,))


# ======================= tags =======================

def list_tags(conn: sqlite3.Connection) -> list[dict]:
    names = _tag_names(conn)
    tags = [_with_names(dict(r), names) for r in conn.execute(
        """SELECT t.id, t.color, count(pt.paint_id) AS paint_count
           FROM tag t LEFT JOIN paint_tag pt ON pt.tag_id = t.id
           GROUP BY t.id ORDER BY t.id"""
    )]
    _set_unique_counts(tags, conn, _TAG_PAINTS)
    keywords: dict[int, list[str]] = {}
    for r in conn.execute("SELECT tag_id, keyword FROM tag_keyword ORDER BY keyword"):
        keywords.setdefault(r["tag_id"], []).append(r["keyword"])
    for t in tags:
        t["keywords"] = keywords.get(t["id"], [])
    return tags


def get_tag(conn: sqlite3.Connection, tag_id: int) -> dict:
    for t in list_tags(conn):
        if t["id"] == tag_id:
            return t
    raise NotFound(f"tag {tag_id} not found")


def _set_tag_names(conn: sqlite3.Connection, tag_id: int, names: dict[str, str]) -> None:
    _set_names(conn, "tag_name", "tag_id", tag_id, names, "tag")


def create_tag(conn: sqlite3.Connection, data: dict) -> dict:
    """A new tag gets the same name in every language, unless "names" gives some of them."""
    name = clean_text(data["name"])
    given = _clean_names(data.get("names"))
    with conn:
        tag_id = conn.execute("INSERT INTO tag (color) VALUES (?)", (data["color"],)).lastrowid
        _set_tag_names(conn, tag_id, {lang: given.get(lang, name) for lang in LANGS})
    return get_tag(conn, tag_id)


def update_tag(conn: sqlite3.Connection, tag_id: int, changes: dict) -> dict:
    """"name" with "lang" renames the tag in that language; "name" alone — in every language;
    "names" sets several at once."""
    get_tag(conn, tag_id)
    names = _names_change(changes)
    with conn:
        if names:
            _set_tag_names(conn, tag_id, names)
        if changes.get("color"):
            conn.execute("UPDATE tag SET color = ? WHERE id = ?", (changes["color"], tag_id))
    return get_tag(conn, tag_id)


def delete_tag(conn: sqlite3.Connection, tag_id: int) -> None:
    with conn:
        if conn.execute("DELETE FROM tag WHERE id = ?", (tag_id,)).rowcount == 0:
            raise NotFound(f"tag {tag_id} not found")


# ======================= manufacturers =======================

_MANUFACTURER_SELECT = """
    SELECT m.id, m.name, count(p.id) AS paint_count
    FROM manufacturer m
    LEFT JOIN paint p ON p.manufacturer_id = m.id
"""


def list_manufacturers(conn: sqlite3.Connection, q: str | None = None) -> list[dict]:
    sql = _MANUFACTURER_SELECT
    params: list[Any] = []
    if q and clean_text(q):
        sql += " WHERE py_lower(m.name) LIKE ? ESCAPE '\\'"
        params.append(_like_pattern(clean_text(q)))
    sql += " GROUP BY m.id ORDER BY py_lower(m.name)"
    return _set_unique_counts([dict(r) for r in conn.execute(sql, params)], conn, _MANUFACTURER_PAINTS)


def get_manufacturer(conn: sqlite3.Connection, manufacturer_id: int) -> dict:
    row = conn.execute(_MANUFACTURER_SELECT + " WHERE m.id = ? GROUP BY m.id", (manufacturer_id,)).fetchone()
    if row is None:
        raise NotFound(f"manufacturer {manufacturer_id} not found")
    return _set_unique_counts([dict(row)], conn, _MANUFACTURER_PAINTS)[0]


def _find_manufacturer(conn: sqlite3.Connection, name: str, exclude_id: int | None = None) -> int | None:
    row = conn.execute(
        "SELECT id FROM manufacturer WHERE py_lower(name) = py_lower(?) AND id IS NOT ?",
        (clean_text(name), exclude_id),
    ).fetchone()
    return row["id"] if row else None


def create_manufacturer(conn: sqlite3.Connection, data: dict) -> dict:
    name = clean_text(data["name"])
    with conn:
        if _find_manufacturer(conn, name) is not None:
            raise Conflict(f"manufacturer '{name}' already exists")
        manufacturer_id = conn.execute("INSERT INTO manufacturer (name) VALUES (?)", (name,)).lastrowid
    return get_manufacturer(conn, manufacturer_id)


def update_manufacturer(conn: sqlite3.Connection, manufacturer_id: int, changes: dict) -> dict:
    current = get_manufacturer(conn, manufacturer_id)
    name = clean_text(changes.get("name") or "")
    if name and name != current["name"]:
        with conn:
            if _find_manufacturer(conn, name, exclude_id=manufacturer_id) is not None:
                raise Conflict(f"manufacturer '{name}' already exists")
            if conn.execute("SELECT 1 FROM series WHERE manufacturer_id=?", (manufacturer_id,)).fetchone():
                raise Conflict("manufacturer has fixed series")
            conn.execute("UPDATE manufacturer SET name = ? WHERE id = ?", (name, manufacturer_id))
    return get_manufacturer(conn, manufacturer_id)


def delete_manufacturer(conn: sqlite3.Connection, manufacturer_id: int) -> None:
    m = get_manufacturer(conn, manufacturer_id)
    if conn.execute("SELECT 1 FROM series WHERE manufacturer_id=?", (manufacturer_id,)).fetchone():
        raise Conflict("manufacturer still has series")
    if m["paint_count"]:
        raise Conflict(f"manufacturer '{m['name']}' still has {m['paint_count']} paints")
    with conn:
        conn.execute("DELETE FROM manufacturer WHERE id = ?", (manufacturer_id,))


def list_series(conn: sqlite3.Connection, include_removed: bool = False) -> list[dict]:
    return [dict(row) for row in conn.execute("""
        SELECT s.id, s.name, s.manufacturer_id, m.name AS manufacturer, count(p.id) AS paint_count,
               r.series_id IS NOT NULL AS removed
        FROM series s JOIN manufacturer m ON m.id = s.manufacturer_id
        LEFT JOIN paint p ON p.series_id = s.id
        LEFT JOIN removed_series r ON r.series_id = s.id
        WHERE ? OR r.series_id IS NULL
        GROUP BY s.id ORDER BY py_lower(m.name), py_lower(s.name)
    """, (include_removed,))]


def delete_series(conn: sqlite3.Connection, series_id: int, expected_count: int | None = None) -> None:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("""SELECT 1 FROM series WHERE id=?
                              AND id NOT IN (SELECT series_id FROM removed_series)""", (series_id,)).fetchone():
            raise NotFound("series not found")
        paints = conn.execute("SELECT id, manufacturer_id, name, code FROM paint WHERE series_id=?",
                              (series_id,)).fetchall()
        if len(paints) != (expected_count or 0):
            raise Conflict("series count changed")
        try:
            for paint in paints:
                _check_paint_unique(conn, paint["manufacturer_id"], paint["name"], paint["code"])
            conn.execute("UPDATE paint SET series_id=NULL, updated_at=datetime('now') WHERE series_id=?",
                         (series_id,))
        except (PaintExists, sqlite3.IntegrityError) as exc:
            raise Conflict("duplicate without series") from exc
        conn.execute("INSERT INTO removed_series(series_id) VALUES (?)", (series_id,))


def restore_series(conn: sqlite3.Connection, series_id: int) -> None:
    with conn:
        if not conn.execute("DELETE FROM removed_series WHERE series_id=?", (series_id,)).rowcount:
            raise NotFound("removed series not found")


def _check_series(conn, maker_id, series_id):
    if series_id is not None and not conn.execute(
        "SELECT 1 FROM series WHERE id=? AND manufacturer_id=? AND id NOT IN (SELECT series_id FROM removed_series)", (series_id, maker_id)
    ).fetchone():
        raise InvalidReference("series does not belong to manufacturer")


def _resolve_manufacturer(conn: sqlite3.Connection, manufacturer_id: int | None, name: str | None) -> int:
    """By id (must exist) or by name (found ignoring case, created if new)."""
    if manufacturer_id is not None:
        if conn.execute("SELECT 1 FROM manufacturer WHERE id = ?", (manufacturer_id,)).fetchone() is None:
            raise InvalidReference(f"manufacturer {manufacturer_id} does not exist")
        return manufacturer_id
    name = clean_text(name or "")
    if not name:
        raise InvalidReference("manufacturer is required")
    found = _find_manufacturer(conn, name)
    if found is not None:
        return found
    return conn.execute("INSERT INTO manufacturer (name) VALUES (?)", (name,)).lastrowid


# ======================= paints =======================

def _check_refs(conn: sqlite3.Connection, storage_id: int | None, tag_ids: Iterable[int] | None) -> None:
    if storage_id is not None:
        if conn.execute("SELECT 1 FROM storage WHERE id = ?", (storage_id,)).fetchone() is None:
            raise InvalidReference(f"storage {storage_id} does not exist")
    if tag_ids:
        ids = sorted(set(tag_ids))
        placeholders = ",".join("?" * len(ids))
        found = {r[0] for r in conn.execute(f"SELECT id FROM tag WHERE id IN ({placeholders})", ids)}
        missing = [i for i in ids if i not in found]
        if missing:
            raise InvalidReference(f"tags do not exist: {missing}")


def _check_paint_unique(
    conn: sqlite3.Connection, manufacturer_id: int, name: str, code: str | None,
    exclude_id: int | None = None, series_id: int | None = None
) -> None:
    row = conn.execute(
        """SELECT id FROM paint
           WHERE manufacturer_id = ?
             AND series_id IS ? AND py_lower(name) = py_lower(?)
             AND py_lower(ifnull(code, '')) = py_lower(ifnull(?, ''))
             AND id IS NOT ?""",
        (manufacturer_id, series_id, name, code, exclude_id),
    ).fetchone()
    if row:
        raise PaintExists(
            row["id"],
            f"paint '{name}'{' ' + code if code else ''} of this manufacturer already exists "
            f"(id {row['id']}); change its quantity instead",
        )


def _check_barcode_free(conn: sqlite3.Connection, barcode: str | None, exclude_id: int | None = None) -> None:
    if not barcode:
        return
    row = conn.execute(
        "SELECT p.id, p.name FROM paint p WHERE p.barcode = ? AND p.id IS NOT ?", (barcode, exclude_id)
    ).fetchone()
    if row:
        raise Conflict(f"barcode {barcode} already belongs to paint '{row['name']}' (id {row['id']})")


def find_paint_by_barcode(conn: sqlite3.Connection, barcode: str) -> dict | None:
    rows = conn.execute(_PAINT_SELECT + " WHERE p.barcode = ?", (barcode,)).fetchall()
    return _assemble_paints(conn, rows)[0] if rows else None


def _set_tags(conn: sqlite3.Connection, paint_id: int, tag_ids: Iterable[int]) -> None:
    conn.execute("DELETE FROM paint_tag WHERE paint_id = ?", (paint_id,))
    conn.executemany(
        "INSERT INTO paint_tag (paint_id, tag_id) VALUES (?, ?)",
        [(paint_id, t) for t in sorted(set(tag_ids))],
    )


def _locations(conn: sqlite3.Connection, paint_ids: list[int]) -> dict[int, list[dict]]:
    placeholders = ",".join("?" * len(paint_ids))
    result: dict[int, list[dict]] = {}
    names = _storage_names(conn)
    for r in conn.execute(
        f"""SELECT l.paint_id, l.quantity, s.id, s.at_hand, s.is_default
            FROM paint_location l LEFT JOIN storage s ON s.id = l.storage_id
            WHERE l.paint_id IN ({placeholders})
            ORDER BY s.id IS NULL, s.is_default DESC, s.at_hand DESC, py_lower({STORAGE_RU.format('s')})""",
        paint_ids,
    ):
        storage = None
        if r["id"] is not None:
            storage = _with_names({"id": r["id"], "at_hand": bool(r["at_hand"]), "is_default": bool(r["is_default"])},
                                  names)
        result.setdefault(r["paint_id"], []).append({"storage": storage, "quantity": r["quantity"]})
    return result


def _assemble_paints(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict]:
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    placeholders = ",".join("?" * len(ids))
    tags: dict[int, list[dict]] = {}
    names = _tag_names(conn)
    for r in conn.execute(
        f"""SELECT pt.paint_id, t.id, t.color
            FROM paint_tag pt JOIN tag t ON t.id = pt.tag_id
            WHERE pt.paint_id IN ({placeholders}) ORDER BY t.id""",
        ids,
    ):
        tags.setdefault(r["paint_id"], []).append(_with_names({"id": r["id"], "color": r["color"]}, names))
    locations = _locations(conn, ids)

    result = []
    for r in rows:
        locs = locations.get(r["id"], [])
        result.append(
            {
                "id": r["id"],
                "uuid": r["uuid"],
                "name": r["name"],
                "series_id": r["series_id"], "series": r["series_name"],
                "manufacturer": r["manufacturer_name"],
                "manufacturer_id": r["manufacturer_id"],
                "code": r["code"],
                "barcode": r["barcode"],
                "hex": r["hex"],
                "quantity": sum(loc["quantity"] for loc in locs),
                "locations": locs,
                "tags": tags.get(r["id"], []),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
        )
    return result


_PAINT_SELECT = """
    SELECT p.*, m.name AS manufacturer_name, s.name AS series_name
    FROM paint p
    JOIN manufacturer m ON m.id = p.manufacturer_id
    LEFT JOIN series s ON s.id = p.series_id
"""

_TOTAL = "(SELECT coalesce(sum(quantity), 0) FROM paint_location WHERE paint_id = p.id)"
_IS_METALLIC = """EXISTS (
    SELECT 1 FROM paint_tag pt
    WHERE pt.paint_id = p.id AND pt.tag_id IN (
        SELECT tag_id FROM tag_name
        WHERE py_lower(name) IN ('металлик', 'металлики', 'metallic', 'metallics')
        UNION
        SELECT tag_id FROM tag_keyword WHERE py_lower(keyword) IN ('metal', 'metallic')
    )
)"""

# Precedence for entries with several type tags. Application and solvent tags
# (e.g. Airbrush and Alcohol-based) don't replace the paint's type.
_PAINT_TYPE_TERMS = {
    "metallic": {"металлик", "металлики", "metallic", "metallics", "metal"},
    "oil": {"масляные", "масляная", "oil", "oils", "oilbrusher"},
    "ink": {"чернила", "ink", "inks"},
    "wash": {"проливка", "wash", "shade"},
    "contrast": {"контраст", "contrast", "speedpaint", "xpress"},
    "primer": {"грунт", "primer"},
    "technical": {"техническая", "technical", "спецэффект", "special effect", "лак", "varnish"},
    "layer": {"слой", "layer"},
    "base": {"основа", "базовая", "base"},
}
PAINT_TYPES = ("base", "layer", "contrast", "wash", "metallic", "ink", "primer", "oil", "technical", "unspecified")


def _paint_types(conn: sqlite3.Connection) -> dict[int, str]:
    ordered_types = tuple(_PAINT_TYPE_TERMS)
    priorities = {
        term: rank for rank, terms in enumerate(_PAINT_TYPE_TERMS.values()) for term in terms
    }
    best: dict[int, int] = {}
    for paint_id, term in conn.execute(
        """SELECT pt.paint_id, py_lower(tn.name) FROM paint_tag pt JOIN tag_name tn USING (tag_id)
           UNION ALL
           SELECT pt.paint_id, py_lower(tk.keyword) FROM paint_tag pt JOIN tag_keyword tk USING (tag_id)"""
    ):
        rank = priorities.get(term)
        if rank is not None and rank < best.get(paint_id, len(ordered_types)):
            best[paint_id] = rank
    return {paint_id: ordered_types[rank] for paint_id, rank in best.items()}


# list orders; ties always fall back to manufacturer + name so the list is stable
_ORDER = {
    "maker": "py_lower(m.name), py_lower(p.name), p.id",
    "name": "py_lower(p.name), py_lower(m.name), p.id",
    "qty_desc": f"{_TOTAL} DESC, py_lower(m.name), py_lower(p.name), p.id",
    "qty_asc": f"{_TOTAL} ASC, py_lower(m.name), py_lower(p.name), p.id",
    "new": "p.created_at DESC, p.id DESC",
}
SORTS = tuple(_ORDER)


def list_paints(
    conn: sqlite3.Connection,
    *,
    q: str | None = None,
    manufacturer: str | None = None,
    manufacturer_id: int | None = None,
    series_id: int | None = None,
    no_series: bool = False,
    storage_id: int | None = None,
    no_storage: bool = False,
    tag_ids: list[int] | None = None,
    no_tags: bool = False,
    no_color: bool = False,
    no_barcode: bool = False,
    palette: str | None = None,
    color_group: str | None = None,
    paint_type: str | None = None,
    at_hand: bool | None = None,
    in_stock: bool | None = None,
    barcode: str | None = None,
    uuids: list[str] | None = None,
    sort: str = "maker",
) -> list[dict]:
    where: list[str] = []
    params: list[Any] = []
    if uuids:
        keys = sorted({u.strip().strip("{}").lower() for u in uuids if u.strip()})
        where.append(f"p.uuid IN ({','.join('?' * len(keys))})")
        params += keys
    for word in _search_words(q):
        clause, args = _word_clause(word)
        where.append(clause)
        params += args
    if manufacturer_id is not None:
        where.append("p.manufacturer_id = ?")
        params.append(manufacturer_id)
    elif manufacturer:
        where.append("py_lower(m.name) = py_lower(?)")
        params.append(manufacturer.strip())
    if no_series:
        where.append("p.series_id IS NULL")
    elif series_id is not None:
        where.append("p.series_id = ?")
        params.append(series_id)
    if no_storage:
        where.append("EXISTS (SELECT 1 FROM paint_location l WHERE l.paint_id = p.id AND l.storage_id IS NULL)")
    elif storage_id is not None:
        where.append("EXISTS (SELECT 1 FROM paint_location l WHERE l.paint_id = p.id AND l.storage_id = ?)")
        params.append(storage_id)
    if no_tags:  # what hasn't been sorted yet; asking for a tag as well would contradict it
        where.append("NOT EXISTS (SELECT 1 FROM paint_tag pt WHERE pt.paint_id = p.id)")
    else:
        for tag_id in sorted(set(tag_ids or [])):  # all given tags must be present
            where.append("EXISTS (SELECT 1 FROM paint_tag pt WHERE pt.paint_id = p.id AND pt.tag_id = ?)")
            params.append(tag_id)
    if at_hand is not None:
        hand = ("EXISTS (SELECT 1 FROM paint_location l JOIN storage s ON s.id = l.storage_id"
                " WHERE l.paint_id = p.id AND s.at_hand = 1)")
        where.append(hand if at_hand else f"NOT {hand}")
    if in_stock is not None:
        where.append(f"{_TOTAL} > 0" if in_stock else f"{_TOTAL} = 0")
    if palette:
        where.append(_IS_METALLIC if palette == "metallic" else f"NOT {_IS_METALLIC}")
    if color_group:
        where.append("paint_color_group(p.hex) = ?")
        params.append(color_group)
    if no_color:
        where.append("paint_color_group(p.hex) IS NULL")
    if no_barcode:
        where.append("p.barcode IS NULL")
    if barcode:
        where.append("p.barcode = ?")
        params.append(barcode.strip())

    sql = _PAINT_SELECT
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY " + _ORDER.get(sort, _ORDER["maker"])
    rows = conn.execute(sql, params).fetchall()
    if paint_type:
        types = _paint_types(conn)
        rows = [r for r in rows if types.get(r["id"], "unspecified") == paint_type]
    return _assemble_paints(conn, rows)


def get_paint(conn: sqlite3.Connection, paint_id: int) -> dict:
    rows = conn.execute(_PAINT_SELECT + " WHERE p.id = ?", (paint_id,)).fetchall()
    if not rows:
        raise NotFound(f"paint {paint_id} not found")
    return _assemble_paints(conn, rows)[0]


def get_paint_by_uuid(conn: sqlite3.Connection, paint_uuid: str) -> dict:
    """The permanent id other apps keep. Upper case and braces are accepted."""
    key = paint_uuid.strip().strip("{}").lower()
    rows = conn.execute(_PAINT_SELECT + " WHERE p.uuid = ?", (key,)).fetchall()
    if not rows:
        raise NotFound(f"paint {paint_uuid} not found")
    return _assemble_paints(conn, rows)[0]


def find_similar_paints(
    conn: sqlite3.Connection,
    paint_id: int,
    *,
    in_stock_only: bool = True,
    same_type: bool = True,
    limit: int = 5,
    lang: str = "ru",
) -> dict[str, Any]:
    """Find similar paints by color difference (CIEDE2000), respecting paint categories.

    - Target without hex returns status 'no_hex'.
    - Target tagged varnish/technical returns status 'technical' (color search not applicable).
    - If same_type is True: metallic only matches metallic, base only matches base, etc.
    - Technical/varnish paints are excluded from matches.
    """
    target = get_paint(conn, paint_id)
    target_tag_names = [t["name"] for t in target.get("tags", [])]
    target_cat = classify_paint_category(target_tag_names)
    cat_info = PAINT_CATEGORIES.get(target_cat, {})
    cat_label = cat_info.get(lang, cat_info.get("ru", target_cat))

    if not target.get("hex"):
        return {
            "status": "no_hex",
            "message": "У краски не задан цвет (HEX)" if lang == "ru" else "Paint has no color (HEX)",
            "target": {
                "id": target["id"],
                "name": target["name"],
                "manufacturer": target["manufacturer"],
                "hex": None,
                "category": target_cat,
                "category_label": cat_label,
                "tags": target.get("tags", []),
            },
            "matches": [],
        }

    if target_cat == "technical":
        return {
            "status": "technical",
            "message": (
                "Цветовой поиск не применяется к лакам и техническим средствам"
                if lang == "ru"
                else "Color search is not applicable to varnishes and technical auxiliaries"
            ),
            "target": {
                "id": target["id"],
                "name": target["name"],
                "manufacturer": target["manufacturer"],
                "hex": target.get("hex"),
                "category": target_cat,
                "category_label": cat_label,
                "tags": target.get("tags", []),
            },
            "category": target_cat,
            "matches": [],
        }

    target_lab = hex_to_lab(target["hex"])

    rows = conn.execute(
        _PAINT_SELECT + " WHERE p.hex IS NOT NULL AND p.id != ?", (paint_id,)
    ).fetchall()
    candidates = _assemble_paints(conn, rows)

    matches = []
    for cand in candidates:
        if in_stock_only and cand["quantity"] <= 0:
            continue

        cand_tag_names = [t["name"] for t in cand.get("tags", [])]
        cand_cat = classify_paint_category(cand_tag_names)

        # Always exclude technical/varnish products from color matches
        if cand_cat == "technical":
            continue

        # Filter by type: metallic to metallic, base to base, etc.
        if same_type and cand_cat != target_cat:
            continue

        try:
            cand_lab = hex_to_lab(cand["hex"])
        except Exception:
            continue

        de00 = delta_e_cie2000(target_lab, cand_lab)
        de76 = delta_e_76(target_lab, cand_lab)
        rating = perception_rating(de00, lang=lang)

        c_info = PAINT_CATEGORIES.get(cand_cat, {})
        c_label = c_info.get(lang, c_info.get("ru", cand_cat))

        loc_parts = []
        for loc in cand.get("locations", []):
            st = loc.get("storage")
            fallback_none = "Without storage" if lang == "en" else "Без хранилища"
            st_name = (
                (st.get("names", {}).get(lang) or st.get("name") or fallback_none)
                if st
                else fallback_none
            )
            icon = "✋ " if (st and st.get("at_hand")) else "📦 "
            unit = ("pot" if loc["quantity"] == 1 else "pots") if lang == "en" else "шт."
            loc_parts.append(f"{icon}{st_name} ({loc['quantity']} {unit})")

        loc_text = (
            ", ".join(loc_parts)
            if loc_parts
            else ("Out of stock (0 pots)" if lang == "en" else "Нет в наличии (0 шт.)")
        )

        matches.append(
            {
                "id": cand["id"],
                "name": cand["name"],
                "manufacturer": cand["manufacturer"],
                "code": cand["code"],
                "barcode": cand["barcode"],
                "hex": cand["hex"],
                "quantity": cand["quantity"],
                "locations": cand.get("locations", []),
                "locations_text": loc_text,
                "tags": cand.get("tags", []),
                "category": cand_cat,
                "category_label": c_label,
                "delta_e": round(de00, 2),
                "delta_e_76": round(de76, 2),
                "perception": rating,
            }
        )

    matches.sort(key=lambda m: m["delta_e"])

    return {
        "status": "ok",
        "target": {
            "id": target["id"],
            "name": target["name"],
            "manufacturer": target["manufacturer"],
            "code": target["code"],
            "hex": target["hex"],
            "category": target_cat,
            "category_label": cat_label,
            "tags": target.get("tags", []),
        },
        "same_type": same_type,
        "in_stock_only": in_stock_only,
        "matches": matches[:limit],
    }


# ---------- pots: where they lie ----------

AUTO = object()  # "no storage given": use the default storage and its copies rule


def _qty(conn: sqlite3.Connection, paint_id: int, storage_id: int | None) -> int:
    row = conn.execute(
        "SELECT quantity FROM paint_location WHERE paint_id = ? AND storage_id IS ?", (paint_id, storage_id)
    ).fetchone()
    return row["quantity"] if row else 0


def _change(conn: sqlite3.Connection, paint_id: int, storage_id: int | None, delta: int) -> None:
    current = _qty(conn, paint_id, storage_id)
    new = current + delta
    if new < 0:
        raise Conflict("not enough pots there")
    if current == 0:
        if new:
            conn.execute(
                "INSERT INTO paint_location (paint_id, storage_id, quantity) VALUES (?, ?, ?)",
                (paint_id, storage_id, new),
            )
    elif new == 0:
        conn.execute("DELETE FROM paint_location WHERE paint_id = ? AND storage_id IS ?", (paint_id, storage_id))
    else:
        conn.execute(
            "UPDATE paint_location SET quantity = ? WHERE paint_id = ? AND storage_id IS ?",
            (new, paint_id, storage_id),
        )


def _storage_brief(conn: sqlite3.Connection, storage_id: int | None) -> dict | None:
    if storage_id is None:
        return None
    r = conn.execute("SELECT id, at_hand FROM storage WHERE id = ?", (storage_id,)).fetchone()
    return _with_names({"id": r["id"], "at_hand": bool(r["at_hand"])}, _storage_names(conn))


def _add_pots(conn: sqlite3.Connection, paint_id: int, count: int, target: Any = AUTO,
              allow_duplicate: bool = False) -> dict:
    """Put `count` pots of a paint into one storage and say where they went.

    No storage given -> the default storage. Any storage may hold several pots of a
    paint, but for an "at hand" storage a second pot needs allow_duplicate — otherwise
    DuplicateAtHand is raised, suggesting the storage's copies storage instead.
    The answer also lists storages that held this paint while the target didn't
    (to warn "you already have it in Box 1").
    """
    if target is AUTO:
        target = default_storage_id(conn)
    else:
        _check_refs(conn, target, None)

    have = _qty(conn, paint_id, target)
    if target is not None and not allow_duplicate and have + count > 1:
        row = conn.execute("SELECT at_hand, copies_storage_id FROM storage WHERE id = ?", (target,)).fetchone()
        if row["at_hand"]:
            raise DuplicateAtHand(_storage_brief(conn, target), have, _storage_brief(conn, row["copies_storage_id"]))

    already_in = []
    if target is not None and have == 0:
        for r in conn.execute(
            "SELECT storage_id, quantity FROM paint_location WHERE paint_id = ? AND storage_id IS NOT ?",
            (paint_id, target),
        ).fetchall():
            already_in.append({"storage": _storage_brief(conn, r["storage_id"]), "quantity": r["quantity"]})

    _change(conn, paint_id, target, +count)
    return {
        "action": "added",
        "placed": [{"storage": _storage_brief(conn, target), "count": count}],
        "already_in": already_in,
    }


def add_pots(conn: sqlite3.Connection, paint_id: int, count: int = 1, storage_id: Any = AUTO,
             allow_duplicate: bool = False) -> dict:
    with conn:
        # sqlite3 doesn't start a transaction for SELECT. Lock before reading stock.
        conn.execute("BEGIN IMMEDIATE")
        get_paint(conn, paint_id)
        notice = _add_pots(conn, paint_id, count, storage_id, allow_duplicate)
        conn.execute("UPDATE paint SET updated_at = datetime('now') WHERE id = ?", (paint_id,))
        return {"paint": get_paint(conn, paint_id), "notice": notice}


def remove_pots(conn: sqlite3.Connection, paint_id: int, count: int = 1, storage_id: Any = AUTO) -> dict:
    """Take pots away (used up). Without a storage: from the default storage first,
    then other "at hand" ones, then the rest. If an "at hand" storage runs out while
    pots are left elsewhere, the answer offers where to take one from."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        paint = get_paint(conn, paint_id)
        if count > paint["quantity"]:
            raise Conflict("there are fewer pots than that")
        taken: dict[Any, int] = {}
        if storage_id is AUTO:
            for loc in paint["locations"]:  # already ordered: default, at hand, others, no storage
                if count == 0:
                    break
                sid = loc["storage"]["id"] if loc["storage"] else None
                n = min(count, loc["quantity"])
                _change(conn, paint_id, sid, -n)
                taken[sid] = n
                count -= n
        else:
            if _qty(conn, paint_id, storage_id) < count:
                raise Conflict("not enough pots in that storage")
            _change(conn, paint_id, storage_id, -count)
            taken[storage_id] = count
        conn.execute("UPDATE paint SET updated_at = datetime('now') WHERE id = ?", (paint_id,))

        paint = get_paint(conn, paint_id)
        refill_from = []
        emptied_hand = [sid for sid in taken if sid is not None and _storage_brief(conn, sid)["at_hand"]
                        and _qty(conn, paint_id, sid) == 0]
        if emptied_hand:
            refill_from = [loc for loc in paint["locations"] if not (loc["storage"] and loc["storage"]["at_hand"])]
        return {
            "paint": paint,
            "notice": {
                "action": "removed",
                "taken": [{"storage": _storage_brief(conn, sid), "count": n} for sid, n in taken.items()],
                "emptied": [_storage_brief(conn, sid) for sid in emptied_hand],
                "refill_from": refill_from,
            },
        }


def move_pots(conn: sqlite3.Connection, paint_id: int, from_storage_id: int | None,
              to_storage_id: int | None, count: int = 1) -> dict:
    """Move pots between storages as asked — the copies rule doesn't apply here."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        get_paint(conn, paint_id)
        if from_storage_id == to_storage_id:
            raise InvalidReference("from and to are the same")
        _check_refs(conn, to_storage_id, None)
        if _qty(conn, paint_id, from_storage_id) < count:
            raise Conflict("not enough pots in that storage")
        _change(conn, paint_id, from_storage_id, -count)
        _change(conn, paint_id, to_storage_id, +count)
        conn.execute("UPDATE paint SET updated_at = datetime('now') WHERE id = ?", (paint_id,))
        return {
            "paint": get_paint(conn, paint_id),
            "notice": {
                "action": "moved",
                "from": _storage_brief(conn, from_storage_id),
                "to": _storage_brief(conn, to_storage_id),
                "count": count,
            },
        }


# ---------- several paints at once ----------

ALL = object()  # bulk move: take pots from every storage


def bulk_paints(conn: sqlite3.Connection, paint_ids: list[int], action: str, *,
                to_storage_id: int | None = None, from_storage_id: Any = ALL,
                tag_ids: list[int] | None = None) -> dict:
    """One change for many paints, all or nothing.

    move: every pot of each paint (or only those in from_storage_id) goes to to_storage_id
    (None = without storage); no copies prompt, as with a single move.
    add_tags / remove_tags: the given tags are put on / taken off each paint.
    Returns how many paints really changed and the paints as they are now."""
    ids = sorted(set(paint_ids))
    if not ids:
        raise InvalidReference("no paints given")
    marks = ",".join("?" * len(ids))
    changed: set[int] = set()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        found = {r[0] for r in conn.execute(f"SELECT id FROM paint WHERE id IN ({marks})", ids)}
        missing = [i for i in ids if i not in found]
        if missing:
            raise NotFound(f"paints not found: {missing}")
        if action == "move":
            _check_refs(conn, to_storage_id, None)
            if from_storage_id is not ALL:
                if from_storage_id == to_storage_id:
                    raise InvalidReference("from and to are the same")
                _check_refs(conn, from_storage_id, None)
            for pid in ids:
                rows = conn.execute(
                    "SELECT storage_id, quantity FROM paint_location WHERE paint_id = ? AND storage_id IS NOT ?",
                    (pid, to_storage_id),
                ).fetchall()
                if from_storage_id is not ALL:
                    rows = [r for r in rows if r["storage_id"] == from_storage_id]
                total = sum(r["quantity"] for r in rows)
                if not total:
                    continue
                for r in rows:
                    _change(conn, pid, r["storage_id"], -r["quantity"])
                _change(conn, pid, to_storage_id, +total)
                changed.add(pid)
        elif action in ("add_tags", "remove_tags"):
            tags = sorted(set(tag_ids or []))
            if not tags:
                raise InvalidReference("no tags given")
            _check_refs(conn, None, tags)
            pairs = [(pid, tg) for pid in ids for tg in tags]
            for pid, tg in pairs:
                if action == "add_tags":
                    cur = conn.execute("INSERT OR IGNORE INTO paint_tag (paint_id, tag_id) VALUES (?, ?)", (pid, tg))
                else:
                    cur = conn.execute("DELETE FROM paint_tag WHERE paint_id = ? AND tag_id = ?", (pid, tg))
                if cur.rowcount:
                    changed.add(pid)
        else:
            raise InvalidReference(f"unknown action {action!r}")
        if changed:
            done = sorted(changed)
            conn.execute(
                f"UPDATE paint SET updated_at = datetime('now') WHERE id IN ({','.join('?' * len(done))})", done
            )
    rows = conn.execute(_PAINT_SELECT + f" WHERE p.id IN ({marks}) ORDER BY p.id", ids).fetchall()
    return {"changed": len(changed), "paints": _assemble_paints(conn, rows)}


# ---------- create / update / delete ----------

def create_paint(conn: sqlite3.Connection, data: dict, storage_id: Any = AUTO,
                 allow_duplicate: bool = False) -> dict:
    """`storage_id` AUTO puts the pots into the default storage; an explicit id
    (or None for "no storage") puts them there. Several pots into an "at hand"
    storage need allow_duplicate."""
    data = {**data, "name": clean_text(data["name"])}
    if not data["name"]:
        raise InvalidReference("name cannot be empty")
    with conn:
        _check_refs(conn, None if storage_id is AUTO else storage_id, data.get("tag_ids"))
        manufacturer_id = _resolve_manufacturer(conn, data.get("manufacturer_id"), data.get("manufacturer"))
        series_id = data.get("series_id")
        _check_series(conn, manufacturer_id, series_id)
        _check_paint_unique(conn, manufacturer_id, data["name"], data.get("code"), series_id=series_id)
        _check_barcode_free(conn, data.get("barcode"))
        paint_id = conn.execute(
            """INSERT INTO paint (name, manufacturer_id, series_id, code, barcode, hex) VALUES (?, ?, ?, ?, ?, ?)""",
            (data["name"], manufacturer_id, series_id, data.get("code"), data.get("barcode"), data.get("hex")),
        ).lastrowid
        _set_tags(conn, paint_id, data.get("tag_ids") or [])
        notice = None
        quantity = data.get("quantity", 1)
        if quantity:
            notice = _add_pots(conn, paint_id, quantity, storage_id, allow_duplicate)
    return {**get_paint(conn, paint_id), "notice": notice}


def update_paint(conn: sqlite3.Connection, paint_id: int, changes: dict) -> dict:
    """Name, manufacturer, code, barcode, color, tags. Pots change via add/remove/move."""
    current = get_paint(conn, paint_id)
    if "name" in changes:
        if changes["name"] is None or not clean_text(changes["name"]):
            raise InvalidReference("name cannot be empty")
        changes["name"] = clean_text(changes["name"])

    tag_ids = changes.pop("tag_ids", None)
    manufacturer_id = changes.pop("manufacturer_id", None)
    manufacturer_name = changes.pop("manufacturer", None)
    with conn:
        _check_refs(conn, None, tag_ids)
        if manufacturer_id is not None or manufacturer_name is not None:
            changes["manufacturer_id"] = _resolve_manufacturer(conn, manufacturer_id, manufacturer_name)
        maker = changes.get("manufacturer_id", current["manufacturer_id"])
        if maker != current["manufacturer_id"]:
            changes.setdefault("series_id", None)
        series_id = changes.get("series_id", current["series_id"])
        _check_series(conn, maker, series_id)
        if {"name", "manufacturer_id", "code", "series_id"} & changes.keys():
            _check_paint_unique(
                conn,
                changes.get("manufacturer_id", current["manufacturer_id"]),
                changes.get("name", current["name"]),
                changes["code"] if "code" in changes else current["code"],
                exclude_id=paint_id, series_id=series_id,
            )
        if changes.get("barcode"):
            _check_barcode_free(conn, changes["barcode"], exclude_id=paint_id)
        if changes:
            sets = ", ".join(f"{col} = ?" for col in changes)
            conn.execute(
                f"UPDATE paint SET {sets}, updated_at = datetime('now') WHERE id = ?",
                [*changes.values(), paint_id],
            )
        if tag_ids is not None:
            _set_tags(conn, paint_id, tag_ids)
            if not changes:
                conn.execute("UPDATE paint SET updated_at = datetime('now') WHERE id = ?", (paint_id,))
    return get_paint(conn, paint_id)


def merge_paints(conn: sqlite3.Connection, keep_id: int, from_id: int, barcode: str = "keep") -> dict:
    """Fold the paint `from_id` into `keep_id`: its pots and tags move over and it disappears.

    The kept paint keeps its name, manufacturer, code and colour; empty code and colour are
    filled from the other one. `barcode` says which barcode stays: "keep" or "from"
    (if the kept paint has none, the other one's is taken either way)."""
    if keep_id == from_id:
        raise InvalidReference("can't merge a paint with itself")
    if barcode not in ("keep", "from"):
        raise InvalidReference("barcode must be 'keep' or 'from'")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        keep = get_paint(conn, keep_id)
        other = get_paint(conn, from_id)
        for loc in other["locations"]:
            _change(conn, keep_id, loc["storage"]["id"] if loc["storage"] else None, loc["quantity"])
        tag_ids = {t["id"] for t in keep["tags"]} | {t["id"] for t in other["tags"]}
        conn.execute("DELETE FROM paint WHERE id = ?", (from_id,))  # frees its barcode and identity
        changes: dict[str, Any] = {}
        wanted = other["barcode"] if (barcode == "from" or not keep["barcode"]) else keep["barcode"]
        if wanted != keep["barcode"]:
            changes["barcode"] = wanted
        if not keep["code"] and other["code"]:
            changes["code"] = other["code"]
            _check_paint_unique(conn, keep["manufacturer_id"], keep["name"], other["code"], exclude_id=keep_id, series_id=keep["series_id"])
        if not keep["hex"] and other["hex"]:
            changes["hex"] = other["hex"]
        if changes:
            sets = ", ".join(f"{col} = ?" for col in changes)
            conn.execute(f"UPDATE paint SET {sets} WHERE id = ?", [*changes.values(), keep_id])
        _set_tags(conn, keep_id, tag_ids)
        conn.execute("UPDATE paint SET updated_at = datetime('now') WHERE id = ?", (keep_id,))
    return get_paint(conn, keep_id)


# ======================= statistics =======================

COLOR_SPECTRUM: list[tuple[str, str, str, str]] = [
    ("red", "Красные", "Red", "#e53935"),
    ("orange", "Оранжевые", "Orange", "#fb8c00"),
    ("yellow", "Жёлтые", "Yellow", "#fdd835"),
    ("green", "Зелёные", "Green", "#43a047"),
    ("teal", "Бирюзовые", "Teal", "#00acc1"),
    ("blue", "Синие", "Blue", "#1e88e5"),
    ("purple", "Фиолетовые", "Purple", "#8e24aa"),
    ("brown", "Коричневые", "Brown", "#6d4c41"),
    ("black", "Чёрные", "Black", "#212121"),
    ("grey", "Серые", "Grey", "#757575"),
    ("white", "Белые", "White", "#e0e0e0"),
]


def _hex_to_hsl(hex_str: str | None) -> tuple[float, float, float] | None:
    if not hex_str:
        return None
    h = hex_str.lstrip("#")
    if len(h) != 6:
        return None
    try:
        r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    except ValueError:
        return None
    h_val, l_val, s_val = colorsys.rgb_to_hls(r, g, b)
    return h_val * 360.0, s_val * 100.0, l_val * 100.0


def _classify_paint_color(h: float, s: float, l: float) -> str:
    if l < 18:
        return "black"
    if l > 85 and s < 20:
        return "white"
    if s < 14:
        return "grey"
    # Browns / earth tones: warm hues (15 to 55 deg) with lower lightness or saturation
    if 15 <= h < 55 and (l < 45 or s < 45):
        return "brown"
    if h >= 345 or h < 15:
        return "red"
    if h < 40:
        return "orange"
    if h < 70:
        return "yellow"
    if 70 <= h < 165:
        return "green"
    if 165 <= h < 200:
        return "teal"
    if 200 <= h < 260:
        return "blue"
    if 260 <= h < 345:
        return "purple"
    return "grey"


def _paint_color_group(hex_str: str | None) -> str | None:
    hsl = _hex_to_hsl(hex_str)
    return _classify_paint_color(*hsl) if hsl is not None else None


def stats(conn: sqlite3.Connection) -> dict:
    """Numbers about the whole catalog: where the pots are, what repeats, what needs tidying."""
    def one(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    paints = one("SELECT count(*) FROM paint")
    pots = one("SELECT coalesce(sum(quantity), 0) FROM paint_location")
    in_stock = one("SELECT count(DISTINCT paint_id) FROM paint_location")

    # where the pots lie: busiest storage first, empty ones last
    snames = _storage_names(conn)
    storages = [
        _with_names({"id": r["id"], "at_hand": bool(r["at_hand"]), "is_default": bool(r["is_default"]),
                     "paints": r["paints"], "pots": r["pots"]}, snames)
        for r in conn.execute(
            """SELECT s.id, s.at_hand, s.is_default, count(l.paint_id) AS paints,
                      coalesce(sum(l.quantity), 0) AS pots
               FROM storage s LEFT JOIN paint_location l ON l.storage_id = s.id
               GROUP BY s.id ORDER BY pots DESC, s.id""")
    ]
    loose = conn.execute(
        "SELECT count(*) AS paints, coalesce(sum(quantity), 0) AS pots FROM paint_location WHERE storage_id IS NULL"
    ).fetchone()
    storage_makers: dict[int | None, list[dict]] = {}
    for r in conn.execute(
        """SELECT l.storage_id, m.id, m.name, sum(l.quantity) AS pots
           FROM paint_location l JOIN paint p ON p.id = l.paint_id
           JOIN manufacturer m ON m.id = p.manufacturer_id
           GROUP BY l.storage_id, m.id ORDER BY pots DESC, m.name, m.id"""
    ):
        storage_makers.setdefault(r["storage_id"], []).append(
            {"id": r["id"], "name": r["name"], "pots": r["pots"]}
        )
    storage_colors: dict[int | None, dict[str, int]] = {}
    for r in conn.execute(
        """SELECT l.storage_id, coalesce(paint_color_group(p.hex), 'no_color') AS color_group,
                  sum(l.quantity) AS pots
           FROM paint_location l JOIN paint p ON p.id = l.paint_id
           GROUP BY l.storage_id, color_group"""
    ):
        storage_colors.setdefault(r["storage_id"], {})[r["color_group"]] = r["pots"]
    for storage in storages:
        storage["manufacturers"] = storage_makers.get(storage["id"], [])
        storage["colors"] = storage_colors.get(storage["id"], {})

    # one paint, several pots
    repeated = [dict(r) for r in conn.execute(
        """SELECT p.id, p.name, p.code, p.hex, m.name AS manufacturer,
                  sum(l.quantity) AS pots, count(*) AS places
           FROM paint p JOIN manufacturer m ON m.id = p.manufacturer_id
           JOIN paint_location l ON l.paint_id = p.id
           GROUP BY p.id HAVING pots >= 2 ORDER BY pots DESC, p.name LIMIT 10""")]
    rep_paints, rep_extra = conn.execute(
        """SELECT count(*), coalesce(sum(pots - 1), 0)
           FROM (SELECT sum(quantity) AS pots FROM paint_location GROUP BY paint_id HAVING pots >= 2)"""
    ).fetchone()
    spread_paints: dict[int, dict] = {}
    for r in conn.execute(
        """WITH spread AS (
               SELECT paint_id, sum(quantity) AS pots FROM paint_location
               GROUP BY paint_id HAVING count(*) > 1
           )
           SELECT p.id, p.name, p.code, m.name AS manufacturer, spread.pots, l.storage_id, l.quantity
           FROM spread JOIN paint p ON p.id = spread.paint_id
           JOIN manufacturer m ON m.id = p.manufacturer_id
           JOIN paint_location l ON l.paint_id = p.id
           ORDER BY spread.pots DESC, p.name, p.id, l.quantity DESC, l.storage_id"""
    ):
        paint = spread_paints.setdefault(r["id"], {
            "id": r["id"], "name": r["name"], "code": r["code"],
            "manufacturer": r["manufacturer"], "pots": r["pots"], "locations": [],
        })
        paint["locations"].append({"storage_id": r["storage_id"], "pots": r["quantity"]})

    # probably the same paint entered twice: same manufacturer and name, another code or barcode
    groups: dict[tuple[int, str], list[dict]] = {}
    for r in conn.execute(
        """SELECT p.id, p.manufacturer_id, p.series_id, m.name AS manufacturer, p.name, p.code, p.barcode,
                  coalesce((SELECT sum(quantity) FROM paint_location WHERE paint_id = p.id), 0) AS pots
           FROM paint p JOIN manufacturer m ON m.id = p.manufacturer_id ORDER BY p.id"""):
        groups.setdefault((r["manufacturer_id"], r["series_id"], _paint_key(r["name"])), []).append(dict(r))
    twins = [{"manufacturer": g[0]["manufacturer"], "name": g[0]["name"],
              "paints": [{k: x[k] for k in ("id", "code", "barcode", "pots")} for x in g]}
             for g in groups.values() if len(g) > 1]
    twins.sort(key=lambda g: (g["manufacturer"].lower(), g["name"].lower()))

    makers = [dict(r) for r in conn.execute(
        """SELECT m.id, m.name, count(DISTINCT p.id) AS paints, coalesce(sum(l.quantity), 0) AS pots,
                  count(DISTINCT l.paint_id) AS in_stock,
                  count(DISTINCT p.id) - count(DISTINCT l.paint_id) AS out_of_stock
           FROM manufacturer m JOIN paint p ON p.manufacturer_id = m.id
           LEFT JOIN paint_location l ON l.paint_id = p.id
           GROUP BY m.id ORDER BY pots DESC, paints DESC, m.name""")]

    tnames = _tag_names(conn)
    tags = [_with_names(dict(r), tnames) for r in conn.execute(
        """SELECT t.id, t.color, count(pt.paint_id) AS paints
           FROM tag t JOIN paint_tag pt ON pt.tag_id = t.id GROUP BY t.id ORDER BY paints DESC, t.id""")]

    # color spectrum / palette distribution (Base vs Metallic)
    def _build_palette(rows: list[tuple[sqlite3.Row, tuple[float, float, float] | None]]) -> dict:
        color_map: dict[str, dict] = {
            gid: {"id": gid, "name": ru, "name_en": en, "color": swatch, "paints": 0, "pots": 0, "samples": []}
            for gid, ru, en, swatch in COLOR_SPECTRUM
        }
        has_color_count = 0
        for r, hsl in rows:
            if hsl is None:
                continue
            has_color_count += 1
            gid = _classify_paint_color(*hsl)
            grp = color_map[gid]
            grp["paints"] += 1
            grp["pots"] += r["pots"]
            if len(grp["samples"]) < 30:
                grp["samples"].append({
                    "id": r["id"], "name": r["name"], "code": r["code"],
                    "hex": r["hex"], "manufacturer": r["manufacturer"], "pots": r["pots"],
                    "_l": hsl[2],
                })
        color_groups = [g for g in color_map.values() if g["paints"] > 0]
        for g in color_groups:
            g["samples"].sort(key=lambda x: x["_l"])
            for s in g["samples"]:
                del s["_l"]
        return {
            "total_with_color": has_color_count,
            "without_color": len(rows) - has_color_count,
            "groups": color_groups,
        }

    base_rows = []
    met_rows = []
    types = _paint_types(conn)
    matrix: dict[str, dict[str, dict[str, int]]] = {gid: {} for gid, *_ in COLOR_SPECTRUM}
    shades = []
    for r in conn.execute(
        f"""SELECT p.id, p.name, p.code, p.hex, m.name AS manufacturer,
                   {_TOTAL} AS pots, {_IS_METALLIC} AS metallic
           FROM paint p JOIN manufacturer m ON m.id = p.manufacturer_id
           ORDER BY p.name"""
    ):
        hsl = _hex_to_hsl(r["hex"])
        (met_rows if r["metallic"] else base_rows).append((r, hsl))
        if hsl is None:
            continue
        hue, saturation, lightness = hsl
        group = _classify_paint_color(*hsl)
        paint_type = types.get(r["id"], "unspecified")
        cell = matrix[group].setdefault(paint_type, {"paints": 0, "in_stock": 0})
        cell["paints"] += 1
        cell["in_stock"] += int(r["pots"] > 0)
        shades.append({
            "id": r["id"], "name": r["name"], "manufacturer": r["manufacturer"], "hex": r["hex"],
            "hue": round(hue, 2) if saturation >= 14 else None, "lightness": round(lightness, 2),
        })

    base_palette = _build_palette(base_rows)
    met_palette = _build_palette(met_rows)

    return {
        "totals": {
            "paints": paints, "pots": pots, "in_stock": in_stock, "out_of_stock": paints - in_stock,
            "storages": len(storages), "manufacturers": one("SELECT count(DISTINCT manufacturer_id) FROM paint"),
        },
        "storages": storages,
        "empty_storages": sum(1 for x in storages if x["pots"] == 0),
        "without_storage": {"paints": loose["paints"], "pots": loose["pots"]},
        "without_storage_manufacturers": storage_makers.get(None, []),
        "without_storage_colors": storage_colors.get(None, {}),
        "repeated": {
            "paints": rep_paints, "extra_pots": rep_extra, "top": repeated,
            "spread": len(spread_paints), "spread_paints": list(spread_paints.values()),
        },
        "possible_duplicates": twins[:20],
        "possible_duplicates_total": len(twins),
        "series": list_series(conn),
        "manufacturers": makers,
        "tags": tags,
        "colors": {
            "total_with_color": base_palette["total_with_color"],
            "without_color": base_palette["without_color"],
            "groups": base_palette["groups"],
            "base": base_palette,
            "metallic": met_palette,
            "matrix": {
                "types": PAINT_TYPES,
                "groups": [{"id": gid, "name": ru, "color": color, "cells": matrix[gid]}
                           for gid, ru, _, color in COLOR_SPECTRUM],
            },
            "shades": shades,
        },
        "tidy": {
            "no_tag": one("SELECT count(*) FROM paint p WHERE NOT EXISTS (SELECT 1 FROM paint_tag WHERE paint_id = p.id)"),
            "no_color": base_palette["without_color"] + met_palette["without_color"],
            "no_barcode": one("SELECT count(*) FROM paint WHERE barcode IS NULL"),
        },
    }


def delete_paint(conn: sqlite3.Connection, paint_id: int) -> None:
    with conn:
        if conn.execute("DELETE FROM paint WHERE id = ?", (paint_id,)).rowcount == 0:
            raise NotFound(f"paint {paint_id} not found")
