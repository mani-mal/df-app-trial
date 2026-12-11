import csv
import io
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from reading_list import clock

_BUSY_TIMEOUT_MS = 100
_BUSY_MAX_WAIT_SECONDS = 0.3
_BUSY_RETRY_DELAY_SECONDS = 0.02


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


class RenewLoan(BaseModel):
    model_config = ConfigDict(extra="allow")

    days: Optional[int] = Field(default=None, ge=1, le=30, strict=True)


class HoldCreate(BaseModel):
    model_config = ConfigDict(extra="allow")

    member_id: int


class RatingCreate(BaseModel):
    model_config = ConfigDict(extra="allow")

    member_id: int
    stars: int = Field(ge=1, le=5, strict=True)


class _ApiError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(status_code, message)
        self.status_code = status_code
        self.message = message


def _is_database_busy(exc: sqlite3.Error) -> bool:
    message = str(exc)
    return message == "database is locked" or message.startswith(
        "database table is locked"
    )


def _retry_on_locked(conn, operation):
    deadline = time.monotonic() + _BUSY_MAX_WAIT_SECONDS
    while True:
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            if not _is_database_busy(exc) or time.monotonic() >= deadline:
                raise
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            time.sleep(_BUSY_RETRY_DELAY_SECONDS)


def _parse_import_copies(raw: str):
    if raw == "":
        return 1, None
    if not raw.isascii() or not raw.isdecimal():
        return None, "copies must be from 1 to 1000000"
    digits = raw.lstrip("0")
    if len(digits) > 7:
        return None, "copies must be from 1 to 1000000"
    count = int(digits) if digits else 0
    if count < 1 or count > 1000000:
        return None, "copies must be from 1 to 1000000"
    return count, None


async def _read_request_body(request: Request) -> bytes:
    return await request.body()


def create_app(db_path: str = "reading_list.db") -> FastAPI:
    from reading_list import db

    if db_path == ":memory:":
        db_path = f"file:reading-list-{uuid.uuid4().hex}?mode=memory&cache=shared"
        use_uri = True
    else:
        use_uri = False

    def open_request_db():
        return db.connect(db_path, check_same_thread=False, uri=use_uri)

    def release_request_db(conn):
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        conn.close()

    def request_db():
        conn = open_request_db()
        try:
            conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        except sqlite3.Error:
            release_request_db(conn)
            raise
        try:
            yield conn
        finally:
            release_request_db(conn)

    @asynccontextmanager
    async def lifespan(app):
        keeper = open_request_db()
        try:
            yield
        finally:
            release_request_db(keeper)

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

    @app.exception_handler(sqlite3.OperationalError)
    async def database_busy_handler(request, exc: sqlite3.OperationalError):
        if _is_database_busy(exc):
            return JSONResponse(
                status_code=503, content={"detail": "the database is busy, try again"}
            )
        raise exc

    def _value_error_to_api_error(exc: ValueError) -> _ApiError:
        message = str(exc)
        status = 409 if "already exists" in message else 422
        return _ApiError(status, message)

    def _loan_view(loan):
        return {
            "id": loan["id"],
            "book_id": loan["book_id"],
            "member_id": loan["member_id"],
            "loaned_on": loan["loaned_on"],
            "due_on": loan["due_on"],
            "returned_on": loan["returned_on"],
            "renewals": loan["renewals"],
        }

    def _hold_view(hold, position=None):
        view = {
            "id": hold["id"],
            "book_id": hold["book_id"],
            "member_id": hold["member_id"],
            "placed_on": hold["placed_on"],
            "ready_on": hold["ready_on"],
            "expires_on": hold["expires_on"],
            "state": hold["state"],
        }
        if position is not None:
            view["position"] = position
        return view

    def _require_book_or_404(conn, book_id):
        book = db.get_book(conn, book_id)
        if book is None:
            raise _ApiError(404, "book not found")
        return book

    def _available_copies(conn, book_id):
        return db.count_available_copies(conn, book_id, clock.today().isoformat())

    def _book_view(conn, book):
        view = dict(book)
        view["available"] = _available_copies(conn, book["id"])
        view["rating"], view["ratings"] = db.rating_stats(conn, book["id"])
        return view

    def _book_views(conn, books):
        today = clock.today().isoformat()
        book_ids = [book["id"] for book in books]
        if not book_ids:
            return []
        available = db.count_available_copies(conn, book_ids, today)
        ratings = db.rating_stats_for(conn, book_ids)
        views = []
        for book in books:
            view = dict(book)
            view["available"] = available.get(book["id"])
            view["rating"], view["ratings"] = ratings[book["id"]]
            views.append(view)
        return views

    def _require_member_or_404(conn, member_id):
        member = db.get_member(conn, member_id)
        if member is None:
            raise _ApiError(404, "member not found")
        return member

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(
            Path(__file__).resolve().parent / "static" / "index.html",
            media_type="text/html",
        )

    @app.post("/books", status_code=201)
    def create_book(payload: BookCreate, conn=Depends(request_db)):
        def add():
            return db.add_book(
                conn,
                payload.title,
                payload.author,
                isbn=payload.isbn,
                copies=payload.copies if payload.copies is not None else 1,
            )

        try:
            book_id = _retry_on_locked(conn, add)
        except ValueError as exc:
            raise _value_error_to_api_error(exc)
        return _retry_on_locked(conn, lambda: db.get_book(conn, book_id))

    @app.post("/books/import", status_code=201)
    def import_books(
        body: bytes = Depends(_read_request_body), conn=Depends(request_db)
    ):
        if len(body) > 1024 * 1024:
            raise _ApiError(422, "body must not exceed 1 MiB")
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise _ApiError(422, "body must be UTF-8")
        try:
            rows = list(csv.reader(io.StringIO(text)))
        except csv.Error:
            raise _ApiError(422, "body must be CSV")
        if not rows or rows[0] != ["title", "author", "isbn", "copies"]:
            raise _ApiError(422, "header must be title,author,isbn,copies")
        data_rows = rows[1:]
        books = []
        seen_isbns = set(_retry_on_locked(conn, lambda: db.list_isbns(conn)))
        errors = []
        for number, row in enumerate(data_rows, start=1):
            if len(row) != 4:
                errors.append({"row": number, "detail": "expected 4 fields"})
                continue
            title, author, isbn, copies = row
            error = None
            copies_int = 1
            if not title.strip():
                error = "title must not be blank"
            elif not author.strip():
                error = "author must not be blank"
            else:
                copies_int, error = _parse_import_copies(copies)
            if error is None:
                isbn_value = isbn.strip()
                if isbn_value != "":
                    if isbn_value in seen_isbns:
                        error = "isbn already exists"
                    else:
                        seen_isbns.add(isbn_value)
            if error is not None:
                errors.append({"row": number, "detail": error})
            else:
                books.append(
                    {
                        "title": title,
                        "author": author,
                        "isbn": isbn_value if isbn_value != "" else None,
                        "copies": copies_int,
                    }
                )
        if errors:
            return JSONResponse(
                status_code=422, content={"detail": "invalid rows", "errors": errors}
            )
        try:
            book_ids = _retry_on_locked(conn, lambda: db.add_books(conn, books))
        except ValueError as exc:
            raise _ApiError(422, str(exc))
        return {"imported": len(book_ids), "ids": book_ids}

    @app.get("/books")
    def list_books(
        q: Optional[str] = Query(None),
        author: Optional[str] = Query(None),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
        conn=Depends(request_db),
    ):
        def read():
            books, total = db.search_books(
                conn, q=q, author=author, limit=limit, offset=offset
            )
            return JSONResponse(
                content=_book_views(conn, books),
                headers={"X-Total-Count": str(total)},
            )

        return _retry_on_locked(conn, read)

    @app.get("/books/{book_id}")
    def get_book(book_id: int, conn=Depends(request_db)):
        def read():
            book = db.get_book(conn, book_id)
            if book is None:
                raise _ApiError(404, "book not found")
            return _book_view(conn, book)

        return _retry_on_locked(conn, read)

    @app.patch("/books/{book_id}")
    def update_book(book_id: int, payload: BookUpdate, conn=Depends(request_db)):
        declared = set(BookUpdate.model_fields)
        if not payload.model_fields_set & declared:
            raise _ApiError(422, "no fields to update")

        def update():
            book = db.get_book(conn, book_id)
            if book is None:
                raise _ApiError(404, "book not found")
            new_title = payload.title if payload.title is not None else book["title"]
            new_author = (
                payload.author if payload.author is not None else book["author"]
            )
            new_isbn = (
                payload.isbn
                if "isbn" in (payload.model_fields_set & declared)
                else book["isbn"]
            )
            new_copies = (
                payload.copies if payload.copies is not None else book["copies"]
            )
            today = clock.today()
            copies_included = payload.copies is not None
            result = db.update_book(
                conn,
                book_id,
                new_title,
                new_author,
                new_isbn,
                new_copies,
                today_iso=today.isoformat() if copies_included else None,
                ready_expires_on=(
                    (today + timedelta(days=3)).isoformat()
                    if copies_included
                    else None
                ),
            )
            if result == "no_book":
                raise _ApiError(404, "book not found")
            if result == "blocked_loans":
                raise _ApiError(409, "cannot lower copies below open loans")
            if result == "blocked_holds":
                raise _ApiError(
                    409, "cannot lower copies below open loans and ready holds"
                )
            result["available"] = _available_copies(conn, book_id)
            result["rating"], result["ratings"] = db.rating_stats(conn, book_id)
            return result

        try:
            return _retry_on_locked(conn, update)
        except ValueError as exc:
            raise _value_error_to_api_error(exc)

    @app.delete("/books/{book_id}", status_code=204)
    def delete_book(book_id: int, conn=Depends(request_db)):
        def delete():
            if db.get_book(conn, book_id) is None:
                raise _ApiError(404, "book not found")
            if db.count_open_loans_for_book(conn, book_id) > 0:
                raise _ApiError(409, "book has open loans")
            db.delete_book(conn, book_id)
            return None

        return _retry_on_locked(conn, delete)

    @app.post("/members", status_code=201)
    def create_member(payload: MemberCreate, conn=Depends(request_db)):
        try:
            member_id = _retry_on_locked(
                conn, lambda: db.add_member(conn, payload.name, payload.email)
            )
        except ValueError as exc:
            raise _value_error_to_api_error(exc)
        return _retry_on_locked(conn, lambda: db.get_member(conn, member_id))

    @app.get("/members")
    def list_members(q: Optional[str] = Query(None), conn=Depends(request_db)):
        return _retry_on_locked(conn, lambda: db.search_members(conn, q=q))

    def _member_view(conn, member):
        view = dict(member)
        view["unpaid_fines_cents"] = db.sum_unpaid_fines_for_member(conn, member["id"])
        return view

    @app.get("/members/{member_id}")
    def get_member(member_id: int, conn=Depends(request_db)):
        def read():
            member = db.get_member(conn, member_id)
            if member is None:
                raise _ApiError(404, "member not found")
            return _member_view(conn, member)

        return _retry_on_locked(conn, read)

    @app.get("/members/{member_id}/summary")
    def member_summary(member_id: int, conn=Depends(request_db)):
        def read():
            member = db.get_member(conn, member_id)
            if member is None:
                raise _ApiError(404, "member not found")
            today_iso = clock.today().isoformat()
            counts = db.member_summary_counts(conn, member_id, today_iso)
            return {"member_id": member["id"], "name": member["name"], **counts}

        return _retry_on_locked(conn, read)

    @app.patch("/members/{member_id}")
    def update_member(
        member_id: int, payload: MemberUpdate, conn=Depends(request_db)
    ):
        declared = set(MemberUpdate.model_fields)
        if not payload.model_fields_set & declared:
            raise _ApiError(422, "no fields to update")

        def update():
            member = db.get_member(conn, member_id)
            if member is None:
                raise _ApiError(404, "member not found")
            new_name = payload.name if payload.name is not None else member["name"]
            new_email = (
                payload.email if payload.email is not None else member["email"]
            )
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

        return _retry_on_locked(conn, update)

    @app.delete("/members/{member_id}", status_code=204)
    def delete_member(member_id: int, conn=Depends(request_db)):
        def delete():
            if db.get_member(conn, member_id) is None:
                raise _ApiError(404, "member not found")
            if db.count_open_loans_for_member(conn, member_id) > 0:
                raise _ApiError(409, "member has open loans")
            today = clock.today()
            db.delete_member(
                conn,
                member_id,
                ready_on=today.isoformat(),
                expires_on=(today + timedelta(days=3)).isoformat(),
            )
            return None

        return _retry_on_locked(conn, delete)

    @app.post("/members/{member_id}/fines/pay")
    def pay_fines(member_id: int, conn=Depends(request_db)):
        def pay():
            member = db.get_member(conn, member_id)
            if member is None:
                raise _ApiError(404, "member not found")
            db.pay_fines_for_member(conn, member_id)
            member = db.get_member(conn, member_id)
            if member is None:
                raise _ApiError(404, "member not found")
            return _member_view(conn, member)

        return _retry_on_locked(conn, pay)

    @app.post("/loans", status_code=201)
    def create_loan(payload: LoanCreate, conn=Depends(request_db)):
        def borrow():
            book = _require_book_or_404(conn, payload.book_id)
            _require_member_or_404(conn, payload.member_id)
            if not db.member_may_borrow(conn, payload.member_id):
                raise _ApiError(409, "member has unpaid fines")
            today = clock.today()
            if db.count_open_loans_for_book(conn, payload.book_id) >= book["copies"]:
                raise _ApiError(409, "no copies available")
            if (
                db.count_overdue_open_loans_for_member(
                    conn, payload.member_id, today.isoformat()
                )
                > 0
            ):
                raise _ApiError(409, "member has overdue loans")
            days = payload.days if payload.days is not None else 14
            due_on = (today + timedelta(days=days)).isoformat()
            result = db.borrow_copy(
                conn,
                payload.book_id,
                payload.member_id,
                today.isoformat(),
                due_on,
                today_iso=today.isoformat(),
                ready_expires_on=(today + timedelta(days=3)).isoformat(),
            )
            if result == "held":
                raise _ApiError(409, "copy is held for another member")
            if result == "overdue":
                raise _ApiError(409, "member has overdue loans")
            if result == "unpaid_fines":
                raise _ApiError(409, "member has unpaid fines")
            if result == "no_copies":
                raise _ApiError(409, "no copies available")
            if result == "no_book":
                raise _ApiError(404, "book not found")
            return result

        loan_id = _retry_on_locked(conn, borrow)
        return _retry_on_locked(
            conn, lambda: _loan_view(db.get_loan(conn, loan_id))
        )

    @app.post("/loans/{loan_id}/return")
    def return_loan(loan_id: int, conn=Depends(request_db)):
        def do_return():
            loan = db.get_loan(conn, loan_id)
            if loan is None:
                raise _ApiError(404, "loan not found")
            if loan["returned_on"] is not None:
                raise _ApiError(409, "loan already returned")
            today = clock.today()
            if not db.return_loan(
                conn,
                loan_id,
                today.isoformat(),
                today_iso=today.isoformat(),
                ready_expires_on=(today + timedelta(days=3)).isoformat(),
            ):
                raise _ApiError(409, "loan already returned")
            return True

        _retry_on_locked(conn, do_return)
        return _retry_on_locked(conn, lambda: _loan_view(db.get_loan(conn, loan_id)))

    def _current_loan_error(conn, loan):
        if loan is None:
            return _ApiError(404, "loan not found")
        if loan["returned_on"] is not None:
            return _ApiError(409, "loan already returned")
        if loan["renewals"] >= 2:
            return _ApiError(409, "loan renewed too many times")
        if loan["due_on"] < clock.today().isoformat():
            return _ApiError(409, "loan is overdue; return it instead")
        return None

    @app.post("/loans/{loan_id}/renew")
    def renew_loan(
        loan_id: int,
        payload: Optional[RenewLoan] = None,
        conn=Depends(request_db),
    ):
        def do_renew():
            error = _current_loan_error(conn, db.get_loan(conn, loan_id))
            if error is not None:
                raise error
            days = payload.days if payload is not None and payload.days is not None else 14
            if not db.renew_loan(conn, loan_id, days, clock.today().isoformat()):
                raise _current_loan_error(conn, db.get_loan(conn, loan_id))
            return True

        _retry_on_locked(conn, do_renew)
        return _retry_on_locked(conn, lambda: _loan_view(db.get_loan(conn, loan_id)))

    @app.post("/books/{book_id}/holds", status_code=201)
    def create_hold(book_id: int, payload: HoldCreate, conn=Depends(request_db)):
        def place():
            _require_book_or_404(conn, book_id)
            _require_member_or_404(conn, payload.member_id)
            today = clock.today()
            return db.place_hold(
                conn,
                book_id,
                payload.member_id,
                today.isoformat(),
                today_iso=today.isoformat(),
                ready_expires_on=(today + timedelta(days=3)).isoformat(),
            )

        result = _retry_on_locked(conn, place)
        if isinstance(result, str):
            if result == "no_book":
                raise _ApiError(404, "book not found")
            if result == "copy_available":
                raise _ApiError(409, "a copy is available; borrow it")
            if result == "already_holds":
                raise _ApiError(409, "member already holds this book")
            raise _ApiError(409, "member has overdue loans")
        hold_id, position = result
        return _retry_on_locked(
            conn,
            lambda: _hold_view(db.get_hold(conn, hold_id), position=position),
        )

    @app.post("/books/{book_id}/ratings")
    def create_rating(book_id: int, payload: RatingCreate, conn=Depends(request_db)):
        today = clock.today()

        def rate():
            _require_book_or_404(conn, book_id)
            _require_member_or_404(conn, payload.member_id)
            return db.set_rating(
                conn,
                book_id,
                payload.member_id,
                payload.stars,
                today.isoformat(),
            )

        result = _retry_on_locked(conn, rate)
        if result == "no_book":
            raise _ApiError(404, "book not found")
        if result == "no_member":
            raise _ApiError(404, "member not found")
        if result == "not_read":
            raise _ApiError(409, "member has not read this book")
        outcome, rating_id = result
        response = {
            "id": rating_id,
            "book_id": book_id,
            "member_id": payload.member_id,
            "stars": payload.stars,
            "rated_on": today.isoformat(),
        }
        if outcome == "updated":
            return JSONResponse(status_code=200, content=response)
        return JSONResponse(status_code=201, content=response)

    @app.delete("/holds/{hold_id}", status_code=204)
    def cancel_hold(hold_id: int, conn=Depends(request_db)):
        def cancel():
            hold = db.get_hold(conn, hold_id)
            if hold is None:
                raise _ApiError(404, "hold not found")
            today = clock.today()
            if not db.cancel_hold(
                conn,
                hold_id,
                ready_on=today.isoformat(),
                expires_on=(today + timedelta(days=3)).isoformat(),
            ):
                raise _ApiError(409, "hold is not active")
            return None

        return _retry_on_locked(conn, cancel)

    @app.get("/books/{book_id}/holds")
    def list_holds_for_book(book_id: int, conn=Depends(request_db)):
        def read():
            _require_book_or_404(conn, book_id)
            holds = db.list_active_holds_for_book(conn, book_id)
            return [
                _hold_view(hold, position=index)
                for index, hold in enumerate(holds, start=1)
            ]

        return _retry_on_locked(conn, read)

    @app.get("/members/{member_id}/holds")
    def list_holds_for_member(
        member_id: int,
        state: str = Query("active"),
        conn=Depends(request_db),
    ):
        def read():
            _require_member_or_404(conn, member_id)
            if state not in ("active", "all"):
                raise _ApiError(422, "state must be active or all")
            return [
                _hold_view(hold) for hold in db.list_holds_for_member(conn, member_id, state)
            ]

        return _retry_on_locked(conn, read)

    @app.get("/loans")
    def list_loans(
        member_id: Optional[int] = Query(None),
        open: Optional[bool] = Query(None),
        conn=Depends(request_db),
    ):
        return _retry_on_locked(
            conn,
            lambda: [
                _loan_view(loan)
                for loan in db.list_loans(conn, member_id=member_id, open=open)
            ],
        )

    @app.get("/members/{member_id}/loans")
    def member_loans(
        member_id: int,
        status: str = Query("all"),
        conn=Depends(request_db),
    ):
        _require_member_or_404(conn, member_id)
        if status not in ("open", "returned", "all"):
            raise _ApiError(422, "status must be open, returned or all")
        return _retry_on_locked(
            conn, lambda: db.list_loans_for_member(conn, member_id, status)
        )

    @app.get("/reports/overdue")
    def overdue_report(
        format: Optional[str] = Query(None),
        min_days: Optional[int] = Query(None, ge=1),
        conn=Depends(request_db),
    ):
        if format is not None and format != "csv":
            raise _ApiError(422, "format must be csv")

        def read():
            today = clock.today()
            rows = db.list_overdue_open_loans(conn, today.isoformat())
            entries = []
            for row in rows:
                days_overdue = (today - date.fromisoformat(row["due_on"])).days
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
                    content=_render_csv(
                        entries,
                        (
                            "loan_id",
                            "book_id",
                            "title",
                            "member_id",
                            "name",
                            "email",
                            "due_on",
                            "days_overdue",
                        ),
                    ),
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

        return _retry_on_locked(conn, read)

    @app.get("/reports/due-soon")
    def due_soon_report(
        days: int = Query(3, ge=0, le=30),
        format: Optional[str] = Query(None),
        conn=Depends(request_db),
    ):
        if format is not None and format != "csv":
            raise _ApiError(422, "format must be csv")

        def read():
            today = clock.today()
            rows = db.list_due_soon_open_loans(
                conn,
                today.isoformat(),
                (today + timedelta(days=days)).isoformat(),
            )
            entries = []
            for row in rows:
                days_left = (date.fromisoformat(row["due_on"]) - today).days
                entries.append(
                    (
                        row["loan_id"],
                        row["book_id"],
                        row["title"],
                        row["member_id"],
                        row["name"],
                        row["email"],
                        row["due_on"],
                        days_left,
                    )
                )
            if format == "csv":
                return Response(
                    content=_render_csv(
                        entries,
                        (
                            "loan_id",
                            "book_id",
                            "title",
                            "member_id",
                            "name",
                            "email",
                            "due_on",
                            "days_left",
                        ),
                    ),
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
                    "days_left": entry[7],
                }
                for entry in entries
            ]

        return _retry_on_locked(conn, read)

    @app.get("/reports/popular")
    def popular_report(
        days: int = Query(30, ge=1, le=365),
        limit: int = Query(10, ge=1, le=50),
        conn=Depends(request_db),
    ):
        def read():
            since = (clock.today() - timedelta(days=days - 1)).isoformat()
            rows = db.popular_books(conn, since, limit)
            if not rows:
                return []
            ratings = db.rating_stats_for(
                conn, [row["book_id"] for row in rows]
            )
            return [
                {
                    "book_id": row["book_id"],
                    "title": row["title"],
                    "author": row["author"],
                    "loans": row["loans"],
                    "rating": ratings[row["book_id"]][0],
                }
                for row in rows
            ]

        return _retry_on_locked(conn, read)

    return app


def _render_csv(entries, columns) -> str:
    lines = [",".join(_csv_field(name) for name in columns)]
    for entry in entries:
        lines.append(",".join(_csv_field(value) for value in entry))
    return "\r\n".join(lines) + "\r\n"


def _csv_field(value) -> str:
    text = str(value)
    if any(ch in text for ch in ',"\r\n'):
        text = text.replace('"', '""')
        text = f'"{text}"'
    return text
