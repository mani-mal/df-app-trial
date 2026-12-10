import datetime
import sqlite3

import pytest

from reading_list import clock, db


@pytest.fixture()
def conn():
    conn = db.connect(":memory:")
    try:
        yield conn
    finally:
        conn.close()


class TestClock:
    def test_today_returns_date_equal_to_date_today(self):
        result = clock.today()
        assert isinstance(result, datetime.date)
        assert result == datetime.date.today()

    def test_today_is_replaceable(self, monkeypatch):
        stub = datetime.date(2030, 1, 2)
        monkeypatch.setattr(clock, "today", lambda: stub)
        assert clock.today() is stub


class TestConnect:
    def test_returns_connection_with_foreign_keys_and_row_factory(self):
        conn = db.connect(":memory:")
        try:
            assert isinstance(conn, sqlite3.Connection)
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert conn.row_factory is sqlite3.Row
        finally:
            conn.close()

    def test_tables_exist_with_expected_schema(self, conn):
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        assert {row["name"] for row in rows} >= {"books", "members", "loans"}

        books_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'books'"
        ).fetchone()[0].upper()
        assert "TITLE TEXT NOT NULL" in books_sql
        assert "AUTHOR TEXT NOT NULL" in books_sql
        assert "ISBN TEXT UNIQUE" in books_sql
        assert "CHECK (COPIES >= 1)" in books_sql

        members_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'members'"
        ).fetchone()[0].upper()
        assert "NAME TEXT NOT NULL" in members_sql
        assert "EMAIL TEXT NOT NULL UNIQUE" in members_sql

        loans_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'loans'"
        ).fetchone()[0].upper()
        assert "BOOK_ID INTEGER NOT NULL REFERENCES BOOKS(ID)" in loans_sql
        assert "MEMBER_ID INTEGER NOT NULL REFERENCES MEMBERS(ID)" in loans_sql
        assert "LOANED_ON TEXT NOT NULL" in loans_sql
        assert "DUE_ON TEXT NOT NULL" in loans_sql

    def test_connect_migrates_old_loans_table_and_keeps_loans(self, tmp_path):
        path = str(tmp_path / "library.db")
        raw = sqlite3.connect(path)
        try:
            raw.execute(
                "CREATE TABLE loans ("
                " id INTEGER PRIMARY KEY,"
                " book_id INTEGER NOT NULL REFERENCES books(id),"
                " member_id INTEGER NOT NULL REFERENCES members(id),"
                " loaned_on TEXT NOT NULL,"
                " due_on TEXT NOT NULL,"
                " returned_on TEXT)"
            )
            raw.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on, returned_on) "
                "VALUES (1, 1, '2026-01-01', '2026-01-15', NULL)"
            )
            raw.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on, returned_on) "
                "VALUES (1, 1, '2026-01-02', '2026-01-16', '2026-01-10')"
            )
            raw.commit()
        finally:
            raw.close()

        conn = db.connect(path)
        try:
            loans = conn.execute(
                "SELECT * FROM loans ORDER BY id"
            ).fetchall()
            assert len(loans) == 2
            assert loans[0]["renewals"] == 0
            assert loans[1]["renewals"] == 0
            assert loans[0]["returned_on"] is None
            assert loans[1]["returned_on"] == "2026-01-10"
        finally:
            conn.close()

    def test_connect_creates_missing_holds_and_ratings_on_old_database(self, tmp_path):
        path = str(tmp_path / "library.db")
        raw = sqlite3.connect(path)
        try:
            raw.execute(
                "CREATE TABLE books ("
                " id INTEGER PRIMARY KEY,"
                " title TEXT NOT NULL,"
                " author TEXT NOT NULL,"
                " isbn TEXT UNIQUE,"
                " copies INTEGER NOT NULL CHECK (copies >= 1)"
                ")"
            )
            raw.execute(
                "CREATE TABLE members ("
                " id INTEGER PRIMARY KEY,"
                " name TEXT NOT NULL,"
                " email TEXT NOT NULL UNIQUE"
                ")"
            )
            raw.execute(
                "CREATE TABLE loans ("
                " id INTEGER PRIMARY KEY,"
                " book_id INTEGER NOT NULL REFERENCES books(id),"
                " member_id INTEGER NOT NULL REFERENCES members(id),"
                " loaned_on TEXT NOT NULL,"
                " due_on TEXT NOT NULL,"
                " returned_on TEXT)"
            )
            raw.execute(
                "INSERT INTO books (id, title, author, isbn, copies) "
                "VALUES (1, 'Dune', 'Frank Herbert', NULL, 1)"
            )
            raw.execute(
                "INSERT INTO members (id, name, email) VALUES (1, 'Ada', 'ada@example.com')"
            )
            raw.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on, returned_on) "
                "VALUES (1, 1, '2026-01-01', '2026-01-15', NULL)"
            )
            raw.commit()
        finally:
            raw.close()

        conn = db.connect(path)
        try:
            tables = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            assert "holds" in tables
            assert "ratings" in tables
            assert conn.execute("SELECT * FROM holds").fetchall() == []
            assert conn.execute("SELECT * FROM ratings").fetchall() == []
            loan = conn.execute("SELECT * FROM loans WHERE id = 1").fetchone()
            assert loan["renewals"] == 0
            assert loan["loaned_on"] == "2026-01-01"
            assert loan["due_on"] == "2026-01-15"
            assert loan["returned_on"] is None
        finally:
            conn.close()

    def test_connect_twice_on_same_database_does_not_error(self, tmp_path):
        path = str(tmp_path / "library.db")
        first = db.connect(path)
        first.close()
        second = db.connect(path)
        try:
            assert second.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert second.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        finally:
            second.close()

    def test_foreign_keys_are_enforced(self, conn):
        book_id = db.add_book(conn, "Dune", "Frank Herbert")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on) "
                "VALUES (?, ?, '2026-01-01', '2026-01-15')",
                (9999, book_id),
            )


class TestAddBook:
    def test_returns_inserted_id_and_strips_fields(self, conn):
        book_id = db.add_book(conn, "  Dune  ", "  Frank Herbert  ", isbn=" 9780441172719 ")
        assert isinstance(book_id, int)
        book = db.get_book(conn, book_id)
        assert book["title"] == "Dune"
        assert book["author"] == "Frank Herbert"
        assert book["isbn"] == "9780441172719"
        assert book["copies"] == 1

    def test_accepts_isbn_and_copies(self, conn):
        book_id = db.add_book(conn, "Neuromancer", "William Gibson", isbn="123", copies=3)
        book = db.get_book(conn, book_id)
        assert book["isbn"] == "123"
        assert book["copies"] == 3

    def test_blank_title_raises_value_error_naming_title(self, conn):
        with pytest.raises(ValueError, match="title"):
            db.add_book(conn, "", "Author")
        with pytest.raises(ValueError, match="title"):
            db.add_book(conn, "   ", "Author")

    def test_blank_author_raises_value_error_naming_author(self, conn):
        with pytest.raises(ValueError, match="author"):
            db.add_book(conn, "Title", "")
        with pytest.raises(ValueError, match="author"):
            db.add_book(conn, "Title", "   ")

    @pytest.mark.parametrize("bad_copies", [0, -1, "3", 1.5, True])
    def test_invalid_copies_raise_value_error_naming_copies(self, conn, bad_copies):
        with pytest.raises(ValueError, match="copies"):
            db.add_book(conn, "Title", "Author", copies=bad_copies)

    def test_copies_one_accepted(self, conn):
        book_id = db.add_book(conn, "Title", "Author", copies=1)
        assert db.get_book(conn, book_id)["copies"] == 1

    def test_empty_and_whitespace_isbn_normalized_to_none(self, conn):
        first = db.add_book(conn, "One", "Author", isbn="")
        second = db.add_book(conn, "Two", "Author", isbn="   ")
        assert db.get_book(conn, first)["isbn"] is None
        assert db.get_book(conn, second)["isbn"] is None

    def test_duplicate_isbn_raises_and_leaves_no_extra_row(self, conn):
        first = db.add_book(conn, "One", "Author", isbn="978123")
        with pytest.raises(ValueError, match="isbn already exists"):
            db.add_book(conn, "Two", "Author", isbn="978123")
        assert len(db.search_books(conn)[0]) == 1
        assert db.get_book(conn, first) is not None

    def test_distinct_books_may_both_have_null_isbn(self, conn):
        db.add_book(conn, "One", "Author")
        db.add_book(conn, "Two", "Author")
        assert len(db.search_books(conn)[0]) == 2


class TestGetBook:
    def test_returns_dict_with_all_columns(self, conn):
        book_id = db.add_book(conn, "Dune", "Frank Herbert", isbn="9780441172719", copies=2)
        book = db.get_book(conn, book_id)
        assert book == {
            "id": book_id,
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "9780441172719",
            "copies": 2,
        }

    def test_unknown_id_returns_none(self, conn):
        assert db.get_book(conn, 999) is None


class TestSearchBooks:
    def test_returns_all_books_as_dicts(self, conn):
        beta = db.add_book(conn, "Beta", "Author")
        alpha = db.add_book(conn, "Alpha", "Author")
        books, total = db.search_books(conn)
        assert total == 2
        assert [book["id"] for book in books] == [alpha, beta]
        assert all(isinstance(book, dict) for book in books)

    def test_ordered_by_title_then_id(self, conn):
        zeta = db.add_book(conn, "Zeta", "Author")
        alpha = db.add_book(conn, "Alpha", "Author")
        duplicate_first = db.add_book(conn, "Alpha", "Author", isbn="111")
        duplicate_second = db.add_book(conn, "Alpha", "Author", isbn="222")
        titles, total = db.search_books(conn)
        assert total == 4
        assert [book["id"] for book in titles] == [alpha, duplicate_first, duplicate_second, zeta]

    def test_title_tie_broken_by_ascending_id(self, conn):
        first = db.add_book(conn, "Same", "A")
        second = db.add_book(conn, "Same", "B")
        third = db.add_book(conn, "Same", "C")
        books, total = db.search_books(conn)
        assert total == 3
        assert [book["id"] for book in books] == [first, second, third]


class TestAddMember:
    def test_returns_inserted_id_and_strips_name(self, conn):
        member_id = db.add_member(conn, "  Ada Lovelace  ", "ada@example.com")
        assert isinstance(member_id, int)
        member = db.get_member(conn, member_id)
        assert member["name"] == "Ada Lovelace"
        assert member["email"] == "ada@example.com"

    def test_blank_name_raises_value_error_naming_name(self, conn):
        with pytest.raises(ValueError, match="name"):
            db.add_member(conn, "", "a@b.com")
        with pytest.raises(ValueError, match="name"):
            db.add_member(conn, "   ", "a@b.com")

    @pytest.mark.parametrize("bad_email", ["no-at-sign.com", "a@b@c.com", "a@@b.com"])
    def test_email_without_exactly_one_at_raises_naming_email(self, conn, bad_email):
        with pytest.raises(ValueError, match="email"):
            db.add_member(conn, "Name", bad_email)

    def test_email_with_exactly_one_at_accepted(self, conn):
        member_id = db.add_member(conn, "Name", "a@b.com")
        assert db.get_member(conn, member_id) is not None

    def test_duplicate_email_raises_and_leaves_no_extra_row(self, conn):
        first = db.add_member(conn, "One", "shared@example.com")
        with pytest.raises(ValueError, match="email already exists"):
            db.add_member(conn, "Two", "shared@example.com")
        rows = conn.execute("SELECT id FROM members").fetchall()
        assert [row["id"] for row in rows] == [first]
        assert db.get_member(conn, first) is not None


class TestGetMember:
    def test_returns_dict_with_all_columns(self, conn):
        member_id = db.add_member(conn, "Grace Hopper", "grace@example.com")
        member = db.get_member(conn, member_id)
        assert member == {
            "id": member_id,
            "name": "Grace Hopper",
            "email": "grace@example.com",
        }

    def test_unknown_id_returns_none(self, conn):
        assert db.get_member(conn, 999) is None
