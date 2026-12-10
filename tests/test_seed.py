import json
from pathlib import Path

from reading_list import db, seed

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class TestSeed:
    def test_seed_loads_fixture_data(self, tmp_path):
        db_path = str(tmp_path / "seeded.db")
        summary = seed.seed(db_path, fixtures_dir=FIXTURES_DIR)
        assert summary == {"books_added": 4, "members_added": 3}

        conn = db.connect(db_path)
        try:
            books, total = db.search_books(conn)
            assert total == 4
            titles = {book["title"] for book in books}
            assert "Dune" in titles
            copies = {book["title"]: book["copies"] for book in books}
            assert copies["The Mythical Man-Month"] == 3

            members = db.list_members(conn)
            assert {member["email"] for member in members} == {
                "ada@example.com",
                "grace@example.com",
                "alan@example.com",
            }
        finally:
            conn.close()

    def test_seed_is_idempotent(self, tmp_path):
        db_path = str(tmp_path / "seeded.db")
        first = seed.seed(db_path, fixtures_dir=FIXTURES_DIR)
        second = seed.seed(db_path, fixtures_dir=FIXTURES_DIR)
        assert first == {"books_added": 4, "members_added": 3}
        assert second == {"books_added": 0, "members_added": 0}

    def test_fixture_files_match_the_db_helpers(self, tmp_path):
        books = json.loads((FIXTURES_DIR / "books.json").read_text(encoding="utf-8"))
        members = json.loads((FIXTURES_DIR / "members.json").read_text(encoding="utf-8"))
        for book in books:
            assert book["title"] and book["author"]
            assert isinstance(book["copies"], int) and book["copies"] >= 1
        for member in members:
            assert member["name"]
            assert member["email"].count("@") == 1
