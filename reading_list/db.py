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
    returned_on TEXT,
    renewals INTEGER NOT NULL DEFAULT 0
);
"""


def connect(path: str, check_same_thread: bool = True, uri: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path, check_same_thread=check_same_thread, uri=uri
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    loan_columns = {row[1] for row in conn.execute("PRAGMA table_info(loans)")}
    if "renewals" not in loan_columns:
        conn.execute("ALTER TABLE loans ADD COLUMN renewals INTEGER NOT NULL DEFAULT 0")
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


def add_loan(conn, book_id, member_id, loaned_on, due_on):
    cur = conn.execute(
        "INSERT INTO loans (book_id, member_id, loaned_on, due_on) VALUES (?, ?, ?, ?)",
        (book_id, member_id, loaned_on, due_on),
    )
    conn.commit()
    return cur.lastrowid


def borrow_copy(conn, book_id, member_id, loaned_on, due_on):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO loans (book_id, member_id, loaned_on, due_on) "
            "SELECT ?, ?, ?, ? FROM books "
            "WHERE id = ? AND (SELECT COUNT(*) FROM loans "
            "WHERE book_id = ? AND returned_on IS NULL) < copies",
            (book_id, member_id, loaned_on, due_on, book_id, book_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cur.lastrowid if cur.rowcount > 0 else None


def get_loan(conn, loan_id):
    row = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    return dict(row) if row is not None else None


def list_loans(conn, member_id=None, open=None):
    query = "SELECT * FROM loans"
    clauses = []
    params = []
    if member_id is not None:
        clauses.append("member_id = ?")
        params.append(member_id)
    if open is True:
        clauses.append("returned_on IS NULL")
    if open is False:
        clauses.append("returned_on IS NOT NULL")
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY loaned_on, id"
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def count_open_loans_for_book(conn, book_id):
    row = conn.execute(
        "SELECT COUNT(*) FROM loans WHERE book_id = ? AND returned_on IS NULL",
        (book_id,),
    ).fetchone()
    return row[0]


def count_open_loans_for_member(conn, member_id):
    row = conn.execute(
        "SELECT COUNT(*) FROM loans WHERE member_id = ? AND returned_on IS NULL",
        (member_id,),
    ).fetchone()
    return row[0]


def list_overdue_open_loans(conn, today_iso):
    rows = conn.execute(
        "SELECT loans.id AS loan_id, loans.book_id, books.title, loans.member_id, "
        "members.name, members.email, loans.due_on "
        "FROM loans "
        "JOIN books ON books.id = loans.book_id "
        "JOIN members ON members.id = loans.member_id "
        "WHERE loans.returned_on IS NULL AND loans.due_on < ? "
        "ORDER BY loans.due_on, loans.id",
        (today_iso,),
    ).fetchall()
    return [dict(row) for row in rows]


def count_overdue_open_loans_for_member(conn, member_id, today_iso):
    row = conn.execute(
        "SELECT COUNT(*) FROM loans "
        "WHERE member_id = ? AND returned_on IS NULL AND due_on < ?",
        (member_id, today_iso),
    ).fetchone()
    return row[0]


def return_loan(conn, loan_id, returned_on):
    cur = conn.execute(
        "UPDATE loans SET returned_on = ? WHERE id = ? AND returned_on IS NULL",
        (returned_on, loan_id),
    )
    conn.commit()
    return cur.rowcount > 0


def renew_loan(conn, loan_id, days, today_iso):
    cur = conn.execute(
        "UPDATE loans SET due_on = date(due_on, '+' || ? || ' days'), "
        "renewals = renewals + 1 "
        "WHERE id = ? AND returned_on IS NULL AND renewals < 2 AND due_on >= ?",
        (str(days), loan_id, today_iso),
    )
    conn.commit()
    return cur.rowcount > 0


def list_loans_for_member(conn, member_id, status="all"):
    query = (
        "SELECT loans.id, loans.book_id, books.title, loans.loaned_on, loans.due_on, "
        "loans.returned_on, loans.renewals "
        "FROM loans JOIN books ON books.id = loans.book_id "
        "WHERE loans.member_id = ?"
    )
    params = [member_id]
    if status == "open":
        query += " AND loans.returned_on IS NULL"
    elif status == "returned":
        query += " AND loans.returned_on IS NOT NULL"
    query += " ORDER BY loans.loaned_on DESC, loans.id DESC"
    rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]
