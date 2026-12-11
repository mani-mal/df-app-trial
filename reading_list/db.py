import sqlite3
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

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
    renewals INTEGER NOT NULL DEFAULT 0,
    fine_cents INTEGER,
    fine_paid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    placed_on TEXT NOT NULL,
    ready_on TEXT NULL,
    expires_on TEXT NULL,
    state TEXT NOT NULL CHECK (state IN ('waiting','ready','fulfilled','cancelled','expired'))
);
CREATE TABLE IF NOT EXISTS ratings (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    stars INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    rated_on TEXT NOT NULL,
    UNIQUE (book_id, member_id)
);
"""

_STALE_READY_HOLD = "expires_on IS NOT NULL AND expires_on <= ?"

UNPAID_FINES_LIMIT_CENTS = 500


def connect(path: str, check_same_thread: bool = True, uri: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(
        path, check_same_thread=check_same_thread, uri=uri
    )
    conn.create_function(
        "casefold", 1, lambda value: None if value is None else str(value).casefold()
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    loan_columns = {row[1] for row in conn.execute("PRAGMA table_info(loans)")}
    if "renewals" not in loan_columns:
        conn.execute("ALTER TABLE loans ADD COLUMN renewals INTEGER NOT NULL DEFAULT 0")
    if "fine_cents" not in loan_columns:
        conn.execute("ALTER TABLE loans ADD COLUMN fine_cents INTEGER")
    if "fine_paid" not in loan_columns:
        conn.execute("ALTER TABLE loans ADD COLUMN fine_paid INTEGER NOT NULL DEFAULT 0")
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


def add_books(conn, books):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        book_ids = []
        for book in books:
            title = str(book["title"]).strip()
            if not title:
                raise ValueError("title must not be blank")
            author = str(book["author"]).strip()
            if not author:
                raise ValueError("author must not be blank")
            copies = book["copies"]
            if isinstance(copies, bool) or not isinstance(copies, int) or copies < 1:
                raise ValueError("copies must be an int >= 1")
            isbn = book["isbn"]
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
            book_ids.append(cur.lastrowid)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return book_ids


def list_isbns(conn):
    rows = conn.execute("SELECT isbn FROM books WHERE isbn IS NOT NULL").fetchall()
    return [row[0] for row in rows]


def get_book(conn, book_id):
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    return dict(row) if row is not None else None


def _escape_like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_q(q):
    if q is None:
        return None
    needle = q.strip()
    return needle if needle else None


def search_books(conn, q=None, author=None, limit=50, offset=0):
    clauses = []
    params = []
    if author is not None:
        clauses.append("casefold(author) = casefold(?)")
        params.append(author)
    needle = _search_q(q)
    if needle is not None:
        pattern = "%" + _escape_like(needle.casefold()) + "%"
        clauses.append(
            "(casefold(title) LIKE ? ESCAPE '\\' "
            "OR casefold(author) LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(f"SELECT COUNT(*) FROM books{where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM books{where} ORDER BY title, id LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    return [dict(row) for row in rows], total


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


def search_members(conn, q=None):
    needle = _search_q(q)
    if needle is None:
        return list_members(conn)
    pattern = "%" + _escape_like(needle.casefold()) + "%"
    rows = conn.execute(
        "SELECT * FROM members "
        "WHERE casefold(name) LIKE ? ESCAPE '\\' "
        "OR casefold(email) LIKE ? ESCAPE '\\' "
        "ORDER BY name, id",
        (pattern, pattern),
    ).fetchall()
    return [dict(row) for row in rows]


def _round_rating(total, count):
    average = Decimal(total) / Decimal(count)
    return float(average.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def rating_stats(conn, book_id):
    row = conn.execute(
        "SELECT SUM(stars), COUNT(*) FROM ratings WHERE book_id = ?", (book_id,)
    ).fetchone()
    total = row[0]
    count = row[1]
    return (_round_rating(total, count) if total is not None else None), count


def rating_stats_for(conn, book_ids):
    book_ids = list(book_ids)
    if not book_ids:
        return {}
    placeholders = ",".join("?" for _ in book_ids)
    rows = conn.execute(
        f"SELECT book_id, SUM(stars), COUNT(*) FROM ratings "
        f"WHERE book_id IN ({placeholders}) GROUP BY book_id",
        book_ids,
    ).fetchall()
    stats = {book_id: (None, 0) for book_id in book_ids}
    for row in rows:
        stats[row[0]] = (
            _round_rating(row[1], row[2]) if row[1] is not None else None,
            row[2],
        )
    return stats


def set_rating(conn, book_id, member_id, stars, rated_on):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if get_book(conn, book_id) is None:
            conn.rollback()
            return "no_book"
        if get_member(conn, member_id) is None:
            conn.rollback()
            return "no_member"
        if conn.execute(
            "SELECT 1 FROM loans WHERE book_id = ? AND member_id = ? "
            "AND returned_on IS NOT NULL LIMIT 1",
            (book_id, member_id),
        ).fetchone() is None:
            conn.rollback()
            return "not_read"
        row = conn.execute(
            "SELECT id FROM ratings WHERE book_id = ? AND member_id = ?",
            (book_id, member_id),
        ).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO ratings (book_id, member_id, stars, rated_on) "
                "VALUES (?, ?, ?, ?)",
                (book_id, member_id, stars, rated_on),
            )
            rating_id = cur.lastrowid
            outcome = "created"
        else:
            rating_id = row["id"]
            conn.execute(
                "UPDATE ratings SET stars = ?, rated_on = ? WHERE id = ?",
                (stars, rated_on, rating_id),
            )
            outcome = "updated"
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return outcome, rating_id


def add_loan(conn, book_id, member_id, loaned_on, due_on):
    cur = conn.execute(
        "INSERT INTO loans (book_id, member_id, loaned_on, due_on) VALUES (?, ?, ?, ?)",
        (book_id, member_id, loaned_on, due_on),
    )
    conn.commit()
    return cur.lastrowid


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


def list_due_soon_open_loans(conn, today_iso, until_iso):
    rows = conn.execute(
        "SELECT loans.id AS loan_id, loans.book_id, books.title, loans.member_id, "
        "members.name, members.email, loans.due_on "
        "FROM loans "
        "JOIN books ON books.id = loans.book_id "
        "JOIN members ON members.id = loans.member_id "
        "WHERE loans.returned_on IS NULL AND loans.due_on >= ? AND loans.due_on <= ? "
        "ORDER BY loans.due_on, loans.id",
        (today_iso, until_iso),
    ).fetchall()
    return [dict(row) for row in rows]


def popular_books(conn, since_iso, limit):
    rows = conn.execute(
        "SELECT loans.book_id AS book_id, books.title, books.author, "
        "COUNT(loans.id) AS loans "
        "FROM loans "
        "JOIN books ON books.id = loans.book_id "
        "WHERE loans.loaned_on >= ? "
        "GROUP BY loans.book_id, books.title, books.author "
        "ORDER BY loans DESC, books.title, loans.book_id "
        "LIMIT ?",
        (since_iso, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def count_overdue_open_loans_for_member(conn, member_id, today_iso):
    row = conn.execute(
        "SELECT COUNT(*) FROM loans "
        "WHERE member_id = ? AND returned_on IS NULL AND due_on < ?",
        (member_id, today_iso),
    ).fetchone()
    return row[0]


def sum_unpaid_fines_for_member(conn, member_id):
    row = conn.execute(
        "SELECT COALESCE(SUM(fine_cents), 0) FROM loans "
        "WHERE member_id = ? AND fine_cents IS NOT NULL AND fine_cents > 0 "
        "AND fine_paid = 0",
        (member_id,),
    ).fetchone()
    return row[0]


def member_summary_counts(conn, member_id, today_iso):
    loans = conn.execute(
        "SELECT COUNT(*), "
        "COALESCE(SUM(CASE WHEN returned_on IS NULL THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN returned_on IS NULL AND due_on < ? THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN fine_cents IS NOT NULL AND fine_cents > 0 "
        "AND fine_paid = 0 THEN fine_cents ELSE 0 END), 0) "
        "FROM loans WHERE member_id = ?",
        (today_iso, member_id),
    ).fetchone()
    holds = conn.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN state = 'waiting' THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN state = 'ready' "
        f"AND NOT ({_STALE_READY_HOLD}) THEN 1 ELSE 0 END), 0) "
        "FROM holds WHERE member_id = ?",
        (today_iso, member_id),
    ).fetchone()
    ratings = conn.execute(
        "SELECT COUNT(*) FROM ratings WHERE member_id = ?", (member_id,)
    ).fetchone()
    return {
        "loans_total": loans[0],
        "loans_open": loans[1],
        "loans_overdue": loans[2],
        "unpaid_fines_cents": loans[3],
        "holds_waiting": holds[0],
        "holds_ready": holds[1],
        "ratings": ratings[0],
    }


def member_may_borrow(conn, member_id):
    return sum_unpaid_fines_for_member(conn, member_id) < UNPAID_FINES_LIMIT_CENTS


def pay_fines_for_member(conn, member_id):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE loans SET fine_paid = 1 "
            "WHERE member_id = ? AND fine_cents IS NOT NULL AND fine_cents > 0 "
            "AND fine_paid = 0",
            (member_id,),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return None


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


def list_active_holds_for_book(conn, book_id):
    rows = conn.execute(
        "SELECT * FROM holds WHERE book_id = ? AND state IN ('waiting', 'ready') "
        "ORDER BY (state = 'ready') DESC, placed_on, id",
        (book_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_holds_for_member(conn, member_id, state="active"):
    if state == "active":
        query = (
            "SELECT * FROM holds WHERE member_id = ? AND state IN ('waiting', 'ready') "
            "ORDER BY placed_on, id"
        )
    else:
        query = "SELECT * FROM holds WHERE member_id = ? ORDER BY placed_on, id"
    rows = conn.execute(query, (member_id,)).fetchall()
    return [dict(row) for row in rows]


def member_has_active_hold(conn, book_id, member_id):
    row = conn.execute(
        "SELECT 1 FROM holds WHERE book_id = ? AND member_id = ? "
        "AND state IN ('waiting', 'ready') LIMIT 1",
        (book_id, member_id),
    ).fetchone()
    return row is not None


def get_hold(conn, hold_id):
    row = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
    return dict(row) if row is not None else None


def count_ready_holds_for_book(conn, book_id):
    row = conn.execute(
        "SELECT COUNT(*) FROM holds WHERE book_id = ? AND state = 'ready'",
        (book_id,),
    ).fetchone()
    return row[0]


def _available_expressions_sql():
    return (
        "SELECT b.id, b.copies - "
        "(SELECT COUNT(*) FROM loans l WHERE l.book_id = b.id AND l.returned_on IS NULL) - "
        "(SELECT COUNT(*) FROM holds h WHERE h.book_id = b.id AND h.state = 'ready' "
        f"AND NOT ({_STALE_READY_HOLD})) - "
        "MIN("
        f"(SELECT COUNT(*) FROM holds h2 WHERE h2.book_id = b.id AND h2.state = 'ready' "
        f"AND ({_STALE_READY_HOLD})), "
        "(SELECT COUNT(*) FROM holds h3 WHERE h3.book_id = b.id AND h3.state = 'waiting')"
        ") FROM books b"
    )


def count_available_copies(conn, book_id, today_iso):
    if isinstance(book_id, (list, tuple, set)):
        book_ids = list(book_id)
        if not book_ids:
            return {}
        placeholders = ",".join("?" for _ in book_ids)
        rows = conn.execute(
            _available_expressions_sql()
            + f" WHERE b.id IN ({placeholders})",
            [today_iso, today_iso] + book_ids,
        ).fetchall()
        return {row[0]: row[1] for row in rows}
    return count_available_copies(conn, [book_id], today_iso).get(book_id)


def _promote_oldest_waiting(conn, book_id, ready_on, expires_on):
    row = conn.execute(
        "SELECT id FROM holds WHERE book_id = ? AND state = 'waiting' "
        "ORDER BY placed_on, id LIMIT 1",
        (book_id,),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE holds SET state = 'ready', ready_on = ?, expires_on = ? WHERE id = ?",
        (ready_on, expires_on, row["id"]),
    )
    return row["id"]


def _expire_stale_ready_holds(conn, book_id, today_iso, ready_expires_on):
    stale = conn.execute(
        f"SELECT id FROM holds WHERE book_id = ? AND state = 'ready' "
        f"AND ({_STALE_READY_HOLD})",
        (book_id, today_iso),
    ).fetchall()
    for row in stale:
        conn.execute("UPDATE holds SET state = 'expired' WHERE id = ?", (row["id"],))
        _promote_oldest_waiting(conn, book_id, today_iso, ready_expires_on)


def place_hold(conn, book_id, member_id, placed_on, today_iso=None, ready_expires_on=None):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if today_iso is not None:
            _expire_stale_ready_holds(conn, book_id, today_iso, ready_expires_on)
        book = conn.execute(
            "SELECT copies FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        if book is None:
            conn.commit()
            return "no_book"
        open_loans = conn.execute(
            "SELECT COUNT(*) FROM loans WHERE book_id = ? AND returned_on IS NULL",
            (book_id,),
        ).fetchone()[0]
        ready_holds = _ready_holds_for_book(conn, book_id)
        if open_loans + len(ready_holds) < book["copies"]:
            conn.commit()
            return "copy_available"
        if member_has_active_hold(conn, book_id, member_id):
            conn.commit()
            return "already_holds"
        if today_iso is not None and (
            conn.execute(
                "SELECT COUNT(*) FROM loans "
                "WHERE member_id = ? AND returned_on IS NULL AND due_on < ?",
                (member_id, today_iso),
            ).fetchone()[0]
            > 0
        ):
            conn.commit()
            return "overdue"
        active = conn.execute(
            "SELECT state, placed_on FROM holds WHERE book_id = ? "
            "AND state IN ('waiting', 'ready')",
            (book_id,),
        ).fetchall()
        position = 1 + sum(
            1
            for row in active
            if row["state"] == "ready" or row["placed_on"] <= placed_on
        )
        cur = conn.execute(
            "INSERT INTO holds (book_id, member_id, placed_on, state) "
            "VALUES (?, ?, ?, 'waiting')",
            (book_id, member_id, placed_on),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cur.lastrowid, position


def cancel_hold(conn, hold_id, ready_on=None, expires_on=None):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
        if row is None or row["state"] not in ("waiting", "ready"):
            conn.rollback()
            return False
        conn.execute("UPDATE holds SET state = 'cancelled' WHERE id = ?", (hold_id,))
        if row["state"] == "ready":
            _promote_oldest_waiting(conn, row["book_id"], ready_on, expires_on)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return True


def delete_member(conn, member_id, ready_on=None, expires_on=None):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        ready_holds = conn.execute(
            "SELECT id, book_id FROM holds WHERE member_id = ? AND state = 'ready' "
            "ORDER BY ready_on, id",
            (member_id,),
        ).fetchall()
        for hold in ready_holds:
            conn.execute("UPDATE holds SET state = 'cancelled' WHERE id = ?", (hold["id"],))
            _promote_oldest_waiting(conn, hold["book_id"], ready_on, expires_on)
        conn.execute("DELETE FROM holds WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM loans WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM ratings WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM members WHERE id = ?", (member_id,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return None


def delete_book(conn, book_id):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM holds WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM loans WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM ratings WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return None


def update_book(
    conn,
    book_id,
    title,
    author,
    isbn,
    copies,
    today_iso=None,
    ready_expires_on=None,
):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        book = conn.execute(
            "SELECT * FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        if book is None:
            conn.rollback()
            return "no_book"
        if today_iso is not None:
            _expire_stale_ready_holds(conn, book_id, today_iso, ready_expires_on)
        open_loans = count_open_loans_for_book(conn, book_id)
        ready_holds = count_ready_holds_for_book(conn, book_id)
        if copies < open_loans + ready_holds:
            conn.rollback()
            if open_loans > 0 and ready_holds == 0:
                return "blocked_loans"
            return "blocked_holds"
        title = str(title).strip()
        if not title:
            raise ValueError("title must not be blank")
        author = str(author).strip()
        if not author:
            raise ValueError("author must not be blank")
        if isbn is not None:
            isbn = str(isbn).strip() or None
        if isbn is not None:
            row = conn.execute(
                "SELECT 1 FROM books WHERE isbn = ? AND id != ?",
                (isbn, book_id),
            ).fetchone()
            if row is not None:
                raise ValueError("isbn already exists")
        conn.execute(
            "UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? "
            "WHERE id = ?",
            (title, author, isbn, copies, book_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return get_book(conn, book_id)


def _ready_holds_for_book(conn, book_id):
    rows = conn.execute(
        "SELECT * FROM holds WHERE book_id = ? AND state = 'ready' "
        "ORDER BY ready_on, id",
        (book_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def borrow_copy(
    conn, book_id, member_id, loaned_on, due_on, today_iso=None, ready_expires_on=None
):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        book_row = conn.execute(
            "SELECT copies FROM books WHERE id = ?", (book_id,)
        ).fetchone()
        if book_row is None:
            conn.rollback()
            return "no_book"
        copies = book_row["copies"]
        ready = None
        if today_iso is not None:
            _expire_stale_ready_holds(conn, book_id, today_iso, ready_expires_on)
            ready = next(
                (
                    hold
                    for hold in _ready_holds_for_book(conn, book_id)
                    if hold["member_id"] == member_id
                ),
                None,
            )
            open_loans = conn.execute(
                "SELECT COUNT(*) FROM loans "
                "WHERE book_id = ? AND returned_on IS NULL",
                (book_id,),
            ).fetchone()[0]
            ready_count = len(_ready_holds_for_book(conn, book_id))
            if ready is None:
                if open_loans + ready_count >= copies:
                    conn.commit()
                    return "held" if ready_count > 0 else "no_copies"
            elif open_loans >= copies:
                conn.commit()
                return "no_copies"
            overdue = conn.execute(
                "SELECT COUNT(*) FROM loans "
                "WHERE member_id = ? AND returned_on IS NULL AND due_on < ?",
                (member_id, today_iso),
            ).fetchone()[0]
            if overdue > 0:
                conn.commit()
                return "overdue"
            if not member_may_borrow(conn, member_id):
                conn.commit()
                return "unpaid_fines"
            cur = conn.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on) "
                "VALUES (?, ?, ?, ?)",
                (book_id, member_id, loaned_on, due_on),
            )
        else:
            cur = conn.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on) "
                "SELECT ?, ?, ?, ? FROM books "
                "WHERE id = ? AND (SELECT COUNT(*) FROM loans "
                "WHERE book_id = ? AND returned_on IS NULL) < copies",
                (book_id, member_id, loaned_on, due_on, book_id, book_id),
            )
            if cur.rowcount == 0:
                conn.rollback()
                return "no_copies"
            overdue = conn.execute(
                "SELECT COUNT(*) FROM loans "
                "WHERE member_id = ? AND returned_on IS NULL AND due_on < ?",
                (member_id, today_iso),
            ).fetchone()[0]
            if overdue > 0:
                conn.rollback()
                return "overdue"
        if ready is not None:
            conn.execute("UPDATE holds SET state = 'fulfilled' WHERE id = ?", (ready["id"],))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return cur.lastrowid


def return_loan(conn, loan_id, returned_on, today_iso=None, ready_expires_on=None):
    conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT book_id FROM loans WHERE id = ? AND returned_on IS NULL",
            (loan_id,),
        ).fetchone()
        if row is None:
            conn.rollback()
            return False
        due_on = conn.execute(
            "SELECT due_on FROM loans WHERE id = ?", (loan_id,)
        ).fetchone()["due_on"]
        days_late = max(
            0, (date.fromisoformat(returned_on) - date.fromisoformat(due_on)).days
        )
        conn.execute(
            "UPDATE loans SET returned_on = ?, fine_cents = ?, fine_paid = 0 WHERE id = ?",
            (returned_on, days_late * 25, loan_id),
        )
        if today_iso is not None:
            _expire_stale_ready_holds(conn, row["book_id"], today_iso, ready_expires_on)
            if not _ready_holds_for_book(conn, row["book_id"]):
                _promote_oldest_waiting(conn, row["book_id"], today_iso, ready_expires_on)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return True
