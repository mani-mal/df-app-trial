"""Load the sample data from tests/fixtures/ into a reading list database."""

import json
import os
import sys
from pathlib import Path

from reading_list import db

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def _load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _book_exists(conn, title, author):
    row = conn.execute(
        "SELECT 1 FROM books WHERE title = ? AND author = ?", (title, author)
    ).fetchone()
    return row is not None


def _isbn_taken(conn, isbn):
    row = conn.execute("SELECT 1 FROM books WHERE isbn = ?", (isbn,)).fetchone()
    return row is not None


def _email_taken(conn, email):
    row = conn.execute("SELECT 1 FROM members WHERE email = ?", (email,)).fetchone()
    return row is not None


def seed(db_path: str = "reading_list.db", fixtures_dir: Path = FIXTURES_DIR):
    conn = db.connect(db_path)
    try:
        books_added = 0
        for book in _load_json(fixtures_dir / "books.json"):
            isbn = book.get("isbn")
            if _book_exists(conn, book["title"], book["author"]):
                continue
            if isbn is not None and _isbn_taken(conn, isbn):
                continue
            db.add_book(
                conn,
                book["title"],
                book["author"],
                isbn=isbn,
                copies=book.get("copies", 1),
            )
            books_added += 1
        members_added = 0
        for member in _load_json(fixtures_dir / "members.json"):
            if _email_taken(conn, member["email"].lower()):
                continue
            db.add_member(conn, member["name"], member["email"])
            members_added += 1
    finally:
        conn.close()
    return {"books_added": books_added, "members_added": members_added}


def main() -> None:
    if len(sys.argv) > 1:
        db_path = sys.argv[1]
    else:
        db_path = os.environ.get("READING_LIST_DB", "reading_list.db")
    summary = seed(db_path)
    print(
        "added {books_added} books and {members_added} members to {path}".format(
            path=db_path, **summary
        )
    )


if __name__ == "__main__":
    main()
