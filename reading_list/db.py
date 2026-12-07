import sqlite3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    isbn TEXT UNIQUE,
    copies INTEGER NOT NULL CHECK (copies >= 1)
);
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS loans (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    loaned_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    returned_on TEXT
);
"""


def connect(path: str, check_same_thread: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


def add_book(conn, title, author, isbn=None, copies=1):
    title = str(title).strip()
    if not title:
        raise ValueError("title must not be blank")
    author = str(author).strip()
    if not author:
        raise ValueError("author must not be blank")
    if isinstance(copies, bool) or not isinstance(copies, int) or copies < 1:
        raise ValueError("copies must be an int >= 1")
    if isbn is not None:
        isbn = str(isbn).strip()
        if not isbn:
            isbn = None
    if isbn is not None:
        row = conn.execute(
            "SELECT 1 FROM books WHERE isbn IS ?", (isbn,)
        ).fetchone()
        if row is not None:
            raise ValueError("isbn already exists")
    cur = conn.execute(
        "INSERT INTO books (title, author, isbn, copies) VALUES (?, ?, ?, ?)",
        (title, author, isbn, copies),
    )
    conn.commit()
    return cur.lastrowid


def get_book(conn, book_id):
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    return dict(row) if row is not None else None


def list_books(conn):
    rows = conn.execute("SELECT * FROM books ORDER BY title, id").fetchall()
    return [dict(row) for row in rows]


def add_member(conn, name, email):
    name = str(name).strip()
    if not name:
        raise ValueError("name must not be blank")
    email = str(email).lower()
    if email.count("@") != 1:
        raise ValueError("email must contain exactly one '@'")
    row = conn.execute("SELECT 1 FROM members WHERE email = ?", (email,)).fetchone()
    if row is not None:
        raise ValueError("email already exists")
    cur = conn.execute(
        "INSERT INTO members (name, email) VALUES (?, ?)", (name, email)
    )
    conn.commit()
    return cur.lastrowid


def get_member(conn, member_id):
    row = conn.execute(
        "SELECT * FROM members WHERE id = ?", (member_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def list_members(conn):
    rows = conn.execute("SELECT * FROM members ORDER BY name, id").fetchall()
    return [dict(row) for row in rows]
