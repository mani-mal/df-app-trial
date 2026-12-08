from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from threading import Lock
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from reading_list import clock


class BookCreate(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str
    author: str
    isbn: Optional[str] = None
    copies: Optional[int] = Field(default=None, ge=1, strict=True)


class BookUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: Optional[str] = None
    author: Optional[str] = None
    isbn: Optional[str] = None
    copies: Optional[int] = Field(default=None, ge=1, strict=True)


class MemberCreate(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    email: str


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: Optional[str] = None
    email: Optional[str] = None


class LoanCreate(BaseModel):
    model_config = ConfigDict(extra="allow")

    book_id: int
    member_id: int
    days: Optional[int] = Field(default=None, ge=1, le=60, strict=True)


class _ApiError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(status_code, message)
        self.status_code = status_code
        self.message = message


def create_app(db_path: str = "reading_list.db") -> FastAPI:
    from reading_list import db

    conn = db.connect(db_path, check_same_thread=False)
    write_lock = Lock()

    @asynccontextmanager
    async def lifespan(app):
        yield
        conn.close()

    app = FastAPI(title="M2 Books API", lifespan=lifespan)

    @app.exception_handler(_ApiError)
    async def api_error_handler(request, exc: _ApiError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request, exc: RequestValidationError):
        parts = []
        for error in exc.errors():
            location = ".".join(
                str(part) for part in error["loc"] if part not in ("body", "path", "query")
            )
            parts.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
        return JSONResponse(status_code=422, content={"detail": "; ".join(parts)})

    def _value_error_to_api_error(exc: ValueError) -> _ApiError:
        message = str(exc)
        status = 409 if "already exists" in message else 422
        return _ApiError(status, message)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(
            Path(__file__).resolve().parent / "static" / "index.html",
            media_type="text/html",
        )

    @app.post("/books", status_code=201)
    def create_book(payload: BookCreate):
        try:
            book_id = db.add_book(
                conn,
                payload.title,
                payload.author,
                isbn=payload.isbn,
                copies=payload.copies if payload.copies is not None else 1,
            )
        except ValueError as exc:
            raise _value_error_to_api_error(exc)
        return db.get_book(conn, book_id)

    @app.get("/books")
    def list_books(
        author: Optional[str] = Query(None),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        books = db.list_books(conn)
        if author is not None:
            needle = author.lower()
            books = [book for book in books if book["author"].lower() == needle]
        page = books[offset : offset + limit]
        for book in page:
            book["available"] = book["copies"] - db.count_open_loans_for_book(conn, book["id"])
        return page

    @app.get("/books/{book_id}")
    def get_book(book_id: int):
        book = db.get_book(conn, book_id)
        if book is None:
            raise _ApiError(404, "book not found")
        book["available"] = book["copies"] - db.count_open_loans_for_book(conn, book_id)
        return book

    @app.patch("/books/{book_id}")
    def update_book(book_id: int, payload: BookUpdate):
        declared = set(BookUpdate.model_fields)
        if not payload.model_fields_set & declared:
            raise _ApiError(422, "no fields to update")
        book = db.get_book(conn, book_id)
        if book is None:
            raise _ApiError(404, "book not found")
        new_title = payload.title if payload.title is not None else book["title"]
        new_author = payload.author if payload.author is not None else book["author"]
        new_isbn = (
            payload.isbn if "isbn" in (payload.model_fields_set & declared) else book["isbn"]
        )
        if new_isbn is not None:
            new_isbn = str(new_isbn).strip() or None
        new_copies = payload.copies if payload.copies is not None else book["copies"]
        open_loans = db.count_open_loans_for_book(conn, book_id)
        if new_copies < open_loans:
            raise _ApiError(409, "cannot lower copies below open loans")
        try:
            if str(new_title).strip() == "":
                raise ValueError("title must not be blank")
            if str(new_author).strip() == "":
                raise ValueError("author must not be blank")
            if new_isbn is not None:
                row = conn.execute(
                    "SELECT 1 FROM books WHERE isbn = ? AND id != ?",
                    (new_isbn, book_id),
                ).fetchone()
                if row is not None:
                    raise ValueError("isbn already exists")
            conn.execute(
                "UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                (str(new_title).strip(), str(new_author).strip(), new_isbn, new_copies, book_id),
            )
        except ValueError as exc:
            conn.rollback()
            raise _value_error_to_api_error(exc)
        conn.commit()
        return db.get_book(conn, book_id)

    @app.delete("/books/{book_id}", status_code=204)
    def delete_book(book_id: int):
        book = db.get_book(conn, book_id)
        if book is None:
            raise _ApiError(404, "book not found")
        if db.count_open_loans_for_book(conn, book_id) > 0:
            raise _ApiError(409, "book has open loans")
        conn.execute("DELETE FROM loans WHERE book_id = ?", (book_id,))
        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()
        return None

    @app.post("/members", status_code=201)
    def create_member(payload: MemberCreate):
        try:
            member_id = db.add_member(conn, payload.name, payload.email)
        except ValueError as exc:
            raise _value_error_to_api_error(exc)
        return db.get_member(conn, member_id)

    @app.get("/members")
    def list_members(q: Optional[str] = Query(None)):
        members = db.list_members(conn)
        if q is not None:
            needle = q.lower()
            members = [
                member
                for member in members
                if needle in member["name"].lower() or needle in member["email"].lower()
            ]
        return members

    @app.get("/members/{member_id}")
    def get_member(member_id: int):
        member = db.get_member(conn, member_id)
        if member is None:
            raise _ApiError(404, "member not found")
        return member

    @app.patch("/members/{member_id}")
    def update_member(member_id: int, payload: MemberUpdate):
        declared = set(MemberUpdate.model_fields)
        if not payload.model_fields_set & declared:
            raise _ApiError(422, "no fields to update")
        member = db.get_member(conn, member_id)
        if member is None:
            raise _ApiError(404, "member not found")
        new_name = payload.name if payload.name is not None else member["name"]
        new_email = payload.email if payload.email is not None else member["email"]
        name = str(new_name).strip()
        if not name:
            raise _ApiError(422, "name must not be blank")
        email = str(new_email).lower()
        if email.count("@") != 1:
            raise _ApiError(422, "email must contain exactly one '@'")
        row = conn.execute(
            "SELECT 1 FROM members WHERE email = ? AND id != ?", (email, member_id)
        ).fetchone()
        if row is not None:
            raise _ApiError(409, "email already exists")
        conn.execute(
            "UPDATE members SET name = ?, email = ? WHERE id = ?",
            (name, email, member_id),
        )
        conn.commit()
        return db.get_member(conn, member_id)

    @app.delete("/members/{member_id}", status_code=204)
    def delete_member(member_id: int):
        member = db.get_member(conn, member_id)
        if member is None:
            raise _ApiError(404, "member not found")
        if db.count_open_loans_for_member(conn, member_id) > 0:
            raise _ApiError(409, "member has open loans")
        conn.execute("DELETE FROM loans WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM members WHERE id = ?", (member_id,))
        conn.commit()
        return None

    @app.post("/loans", status_code=201)
    def create_loan(payload: LoanCreate):
        with write_lock:
            return _create_loan(payload)

    def _create_loan(payload: LoanCreate):
        book = db.get_book(conn, payload.book_id)
        if book is None:
            raise _ApiError(404, "book not found")
        member = db.get_member(conn, payload.member_id)
        if member is None:
            raise _ApiError(404, "member not found")
        if db.count_open_loans_for_book(conn, payload.book_id) >= book["copies"]:
            raise _ApiError(409, "no copies available")
        today = clock.today()
        if (
            db.count_overdue_open_loans_for_member(conn, payload.member_id, today.isoformat())
            > 0
        ):
            raise _ApiError(409, "member has overdue loans")
        loaned_on = today.isoformat()
        days = payload.days if payload.days is not None else 14
        due_on = (today + timedelta(days=days)).isoformat()
        loan_id = db.borrow_copy(conn, payload.book_id, payload.member_id, loaned_on, due_on)
        if loan_id is None:
            raise _ApiError(409, "no copies available")
        return db.get_loan(conn, loan_id)

    @app.post("/loans/{loan_id}/return")
    def return_loan(loan_id: int):
        loan = db.get_loan(conn, loan_id)
        if loan is None:
            raise _ApiError(404, "loan not found")
        if loan["returned_on"] is not None:
            raise _ApiError(409, "loan already returned")
        if not db.return_loan(conn, loan_id, clock.today().isoformat()):
            raise _ApiError(409, "loan already returned")
        return db.get_loan(conn, loan_id)

    @app.get("/loans")
    def list_loans(
        member_id: Optional[int] = Query(None),
        open: Optional[bool] = Query(None),
    ):
        return db.list_loans(conn, member_id=member_id, open=open)

    @app.get("/reports/overdue")
    def overdue_report(
        format: Optional[str] = Query(None),
        min_days: Optional[int] = Query(None, ge=1),
    ):
        today = clock.today()
        rows = db.list_overdue_open_loans(conn, today.isoformat())
        entries = []
        for row in rows:
            days_overdue = (
                today - date.fromisoformat(row["due_on"])
            ).days
            if min_days is not None and days_overdue < min_days:
                continue
            entries.append(
                (
                    row["loan_id"],
                    row["book_id"],
                    row["title"],
                    row["member_id"],
                    row["name"],
                    row["email"],
                    row["due_on"],
                    days_overdue,
                )
            )
        entries.sort(key=lambda entry: (-entry[7], entry[0]))
        if format == "csv":
            return Response(
                content=_render_csv(entries),
                media_type="text/csv",
            )
        return [
            {
                "loan_id": entry[0],
                "book_id": entry[1],
                "title": entry[2],
                "member_id": entry[3],
                "name": entry[4],
                "email": entry[5],
                "due_on": entry[6],
                "days_overdue": entry[7],
            }
            for entry in entries
        ]

    return app


def _render_csv(entries) -> str:
    header = ",".join(
        _csv_field(name) for name in ("loan_id", "book_id", "title", "member_id", "name", "email", "due_on", "days_overdue")
    )
    lines = [header]
    for entry in entries:
        lines.append(",".join(_csv_field(value) for value in entry))
    return "\r\n".join(lines) + "\r\n"


def _csv_field(value) -> str:
    text = str(value)
    if any(ch in text for ch in ',"\r\n'):
        text = text.replace('"', '""')
        text = f'"{text}"'
    return text
