import datetime

import pytest
from fastapi.testclient import TestClient

from reading_list import clock, db


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def file_client(tmp_path):
    from reading_list.app import create_app

    db_path = str(tmp_path / "library.db")
    app = create_app(db_path)
    with TestClient(app) as test_client:
        yield test_client, db_path


def add_book(client, title="Dune", author="Frank Herbert", copies=1):
    response = client.post(
        "/books", json={"title": title, "author": author, "copies": copies}
    )
    assert response.status_code == 201
    return response.json()


def add_member(client, name="Ada Lovelace", email="ada@example.com"):
    response = client.post("/members", json={"name": name, "email": email})
    assert response.status_code == 201
    return response.json()


def create_loan(client, book_id, member_id, **extra):
    return client.post(
        "/loans", json={"book_id": book_id, "member_id": member_id, **extra}
    )


def returned_loan(client, book, member):
    loan = create_loan(client, book["id"], member["id"]).json()
    response = client.post(f"/loans/{loan['id']}/return")
    assert response.status_code == 200
    return response.json()


def rate(client, book_id, member_id, stars):
    return client.post(
        f"/books/{book_id}/ratings", json={"member_id": member_id, "stars": stars}
    )


def rating_rows(db_path, book_id=None, member_id=None):
    from reading_list import db

    clauses = []
    params = []
    if book_id is not None:
        clauses.append("book_id = ?")
        params.append(book_id)
    if member_id is not None:
        clauses.append("member_id = ?")
        params.append(member_id)
    query = "SELECT * FROM ratings"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id"
    conn = db.connect(db_path, check_same_thread=False)
    try:
        return [dict(row) for row in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


class TestCreateRating:
    def test_rating_after_a_return_is_201(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 20))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        response = rate(client, book["id"], ada["id"], 4)
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "book_id": book["id"],
            "member_id": ada["id"],
            "stars": 4,
            "rated_on": "2026-01-20",
        }

    def test_rating_again_is_200_and_replaces(self, file_client, monkeypatch):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 20))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        first = rate(client, book["id"], ada["id"], 4)
        assert first.status_code == 201
        response = rate(client, book["id"], ada["id"], 5)
        assert response.status_code == 200
        assert response.json() == {
            "id": first.json()["id"],
            "book_id": book["id"],
            "member_id": ada["id"],
            "stars": 5,
            "rated_on": "2026-01-20",
        }
        rows = rating_rows(db_path, book_id=book["id"], member_id=ada["id"])
        assert len(rows) == 1
        assert rows[0]["stars"] == 5
        assert rows[0]["rated_on"] == "2026-01-20"

    def test_member_without_returned_loan_is_409_and_stores_nothing(
        self, file_client, monkeypatch
    ):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        returned_loan(client, book, ada)
        assert rate(client, book["id"], ada["id"], 4).status_code == 201
        response = rate(client, book["id"], grace["id"], 5)
        assert response.status_code == 409
        assert response.json() == {"detail": "member has not read this book"}
        assert rating_rows(db_path, book_id=book["id"], member_id=grace["id"]) == []
        assert len(rating_rows(db_path, book_id=book["id"])) == 1
        assert client.get(f"/books/{book['id']}").json()["ratings"] == 1

    def test_open_loan_does_not_count_as_read(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        assert create_loan(client, book["id"], ada["id"]).status_code == 201
        response = rate(client, book["id"], ada["id"], 4)
        assert response.status_code == 409
        assert response.json() == {"detail": "member has not read this book"}

    def test_returned_loan_of_another_book_does_not_count(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        dune = add_book(client, title="Dune", copies=2)
        other = add_book(client, title="Other", author="Other Author", copies=2)
        ada = add_member(client)
        returned_loan(client, dune, ada)
        response = rate(client, other["id"], ada["id"], 4)
        assert response.status_code == 409
        assert response.json() == {"detail": "member has not read this book"}

    @pytest.mark.parametrize("stars", [0, 6, "4", 4.5, True])
    def test_stars_outside_one_to_five_is_422(self, client, monkeypatch, stars):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        response = rate(client, book["id"], ada["id"], stars)
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_missing_fields_are_422(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        assert client.post(f"/books/{book['id']}/ratings", json={}).status_code == 422
        assert (
            client.post(f"/books/{book['id']}/ratings", json={"stars": 4}).status_code
            == 422
        )

    def test_unknown_book_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        ada = add_member(client)
        response = rate(client, 999, ada["id"], 4)
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_unknown_member_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        response = rate(client, book["id"], 999, 4)
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)


class TestDeletedAfterRouteChecks:
    def test_book_deleted_after_checks_is_404_and_stores_nothing(
        self, file_client, monkeypatch
    ):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        calls = []

        def fake_get_book(conn, book_id):
            calls.append(book_id)
            if len(calls) == 1:
                return db.get_book(conn, book_id)
            return None

        monkeypatch.setattr(db, "get_book", fake_get_book)
        response = rate(client, book["id"], ada["id"], 4)
        assert response.status_code == 404
        assert response.json() == {"detail": "book not found"}
        assert rating_rows(db_path, book_id=book["id"]) == []

    def test_member_deleted_after_checks_is_404_and_stores_nothing(
        self, file_client, monkeypatch
    ):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        ada = add_member(client)
        returned_loan(client, book, ada)
        calls = []

        def fake_get_member(conn, member_id):
            calls.append(member_id)
            if len(calls) == 1:
                return db.get_member(conn, member_id)
            return None

        monkeypatch.setattr(db, "get_member", fake_get_member)
        response = rate(client, book["id"], ada["id"], 4)
        assert response.status_code == 404
        assert response.json() == {"detail": "member not found"}
        assert rating_rows(db_path, book_id=book["id"]) == []


class TestRatingOnBook:
    def test_get_book_includes_rating_and_ratings(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] is None
        assert data["ratings"] == 0
        returned_loan(client, book, ada)
        assert rate(client, book["id"], ada["id"], 4).status_code == 201
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 4.0
        assert data["ratings"] == 1
        returned_loan(client, book, grace)
        assert rate(client, book["id"], grace["id"], 5).status_code == 201
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 4.5
        assert data["ratings"] == 2

    def test_get_books_includes_rating_and_ratings(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        dune = add_book(client, title="Dune", copies=2)
        other = add_book(client, title="Other", author="Other Author")
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        returned_loan(client, dune, ada)
        assert rate(client, dune["id"], ada["id"], 4).status_code == 201
        returned_loan(client, dune, grace)
        assert rate(client, dune["id"], grace["id"], 5).status_code == 201
        books = {book["id"]: book for book in client.get("/books").json()}
        assert books[dune["id"]]["rating"] == 4.5
        assert books[dune["id"]]["ratings"] == 2
        assert books[other["id"]]["rating"] is None
        assert books[other["id"]]["ratings"] == 0

    def test_average_rounds_to_one_decimal(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=4)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        linus = add_member(client, name="Linus", email="linus@example.com")
        margaret = add_member(client, name="Margaret", email="margaret@example.com")
        for member, stars in ((ada, 4), (grace, 4), (linus, 4), (margaret, 5)):
            returned_loan(client, book, member)
            assert rate(client, book["id"], member["id"], stars).status_code == 201
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 4.3
        assert data["ratings"] == 4
        books = {book["id"]: book for book in client.get("/books").json()}
        assert books[book["id"]]["rating"] == 4.3
        assert books[book["id"]]["ratings"] == 4

    def test_midpoint_average_rounds_half_up(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=20)
        members = []
        for index in range(20):
            members.append(
                add_member(
                    client,
                    name=f"Reader {index}",
                    email=f"reader{index}@example.com",
                )
            )
        for index, member in enumerate(members):
            returned_loan(client, book, member)
            stars = 5 if index < 11 else 4
            assert rate(client, book["id"], member["id"], stars).status_code == 201
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 4.6
        assert data["ratings"] == 20
        books = {entry["id"]: entry for entry in client.get("/books").json()}
        assert books[book["id"]]["rating"] == 4.6
        assert books[book["id"]]["ratings"] == 20

    def test_midpoint_average_405_rounds_to_41(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=20)
        members = []
        for index in range(20):
            members.append(
                add_member(
                    client,
                    name=f"Reader {index}",
                    email=f"reader{index}@example.com",
                )
            )
        for index, member in enumerate(members):
            returned_loan(client, book, member)
            stars = 5 if index == 0 else 4
            assert rate(client, book["id"], member["id"], stars).status_code == 201
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 4.1
        assert data["ratings"] == 20
        books = {entry["id"]: entry for entry in client.get("/books").json()}
        assert books[book["id"]]["rating"] == 4.1
        assert books[book["id"]]["ratings"] == 20

    def test_rerating_updates_the_average(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        returned_loan(client, book, ada)
        returned_loan(client, book, grace)
        assert rate(client, book["id"], ada["id"], 4).status_code == 201
        assert rate(client, book["id"], grace["id"], 5).status_code == 201
        assert client.get(f"/books/{book['id']}").json()["rating"] == 4.5
        response = rate(client, book["id"], ada["id"], 5)
        assert response.status_code == 200
        data = client.get(f"/books/{book['id']}").json()
        assert data["rating"] == 5.0
        assert data["ratings"] == 2


class TestDeletingRatings:
    def test_deleting_the_book_removes_its_ratings(self, file_client, monkeypatch):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        returned_loan(client, book, ada)
        returned_loan(client, book, grace)
        assert rate(client, book["id"], ada["id"], 4).status_code == 201
        assert rate(client, book["id"], grace["id"], 5).status_code == 201
        assert client.delete(f"/books/{book['id']}").status_code == 204
        assert rating_rows(db_path, book_id=book["id"]) == []

    def test_deleting_a_member_removes_their_ratings(self, file_client, monkeypatch):
        client, db_path = file_client
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        dune = add_book(client, title="Dune", copies=3)
        other = add_book(client, title="Other", author="Other Author", copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        returned_loan(client, dune, ada)
        returned_loan(client, dune, grace)
        returned_loan(client, other, ada)
        assert rate(client, dune["id"], ada["id"], 4).status_code == 201
        assert rate(client, dune["id"], grace["id"], 5).status_code == 201
        assert rate(client, other["id"], ada["id"], 3).status_code == 201
        assert client.delete(f"/members/{ada['id']}").status_code == 204
        assert rating_rows(db_path, member_id=ada["id"]) == []
        dune_data = client.get(f"/books/{dune['id']}").json()
        assert dune_data["rating"] == 5.0
        assert dune_data["ratings"] == 1
        other_data = client.get(f"/books/{other['id']}").json()
        assert other_data["rating"] is None
        assert other_data["ratings"] == 0
