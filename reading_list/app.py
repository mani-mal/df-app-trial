from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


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


class _ApiError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(status_code, message)
        self.status_code = status_code
        self.message = message


def create_app(db_path: str = "reading_list.db") -> FastAPI:
    from reading_list import db

    conn = db.connect(db_path, check_same_thread=False)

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
        return books[offset : offset + limit]

    @app.get("/books/{book_id}")
    def get_book(book_id: int):
        book = db.get_book(conn, book_id)
        if book is None:
            raise _ApiError(404, "book not found")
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
        new_copies = payload.copies if payload.copies is not None else book["copies"]
        try:
            # Mask this book's own isbn so the duplicate check in db.add_book
            # does not flag the book itself, then validate via a scratch row.
            if book["isbn"] is not None:
                conn.execute("UPDATE books SET isbn = NULL WHERE id = ?", (book_id,))
            scratch_id = db.add_book(
                conn, new_title, new_author, isbn=new_isbn, copies=new_copies
            )
            conn.execute("DELETE FROM books WHERE id = ?", (scratch_id,))
            conn.execute(
                "UPDATE books SET title = ?, author = ?, isbn = ?, copies = ? WHERE id = ?",
                (new_title, new_author, new_isbn, new_copies, book_id),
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
        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()
        return None

    return app
