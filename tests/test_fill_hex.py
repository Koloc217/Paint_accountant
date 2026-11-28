from contextlib import closing
import sqlite3

from paint_accountant import db, repository
from scripts.fill_hex import process_database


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
