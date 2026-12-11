import datetime

import pytest
from fastapi.testclient import TestClient

from reading_list import clock

TODAY = datetime.date(2026, 1, 20)


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def add_book(client, title="Dune", author="Frank Herbert", isbn=None, copies=None):
    payload = {"title": title, "author": author}
    if isbn is not None:
        payload["isbn"] = isbn
    if copies is not None:
        payload["copies"] = copies
    response = client.post("/books", json=payload)
    assert response.status_code == 201
    return response.json()


def add_member(client, name="Ada Lovelace", email="ada@example.com"):
    response = client.post("/members", json={"name": name, "email": email})
    assert response.status_code == 201
    return response.json()


def loan_on(client, monkeypatch, book_id, member_id, day):
    monkeypatch.setattr(clock, "today", lambda: day)
    response = client.post(
        "/loans", json={"book_id": book_id, "member_id": member_id}
    )
    assert response.status_code == 201
    return response.json()


def return_on(client, monkeypatch, loan_id, day):
    monkeypatch.setattr(clock, "today", lambda: day)
    response = client.post(f"/loans/{loan_id}/return")
    assert response.status_code == 200
    return response.json()


def loan_and_return(client, monkeypatch, book_id, member_id, day):
    loan = loan_on(client, monkeypatch, book_id, member_id, day)
    return_on(client, monkeypatch, loan["id"], day)
    return loan


class TestPopularWindow:
    def test_loans_on_first_and_last_day_count_one_day_before_does_not(
        self, client, monkeypatch
    ):
        first_day = TODAY - datetime.timedelta(days=19)
        alpha = add_book(client, title="Alpha")
        beta = add_book(client, title="Beta")
        gamma = add_book(client, title="Gamma")
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        carol = add_member(client, name="Carol", email="carol@example.com")
        loan_and_return(client, monkeypatch, alpha["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, beta["id"], bob["id"], first_day)
        loan_and_return(
            client, monkeypatch, gamma["id"], carol["id"], first_day - datetime.timedelta(days=1)
        )
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular", params={"days": 20})
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": alpha["id"],
                "title": "Alpha",
                "author": "Frank Herbert",
                "loans": 1,
                "rating": None,
            },
            {
                "book_id": beta["id"],
                "title": "Beta",
                "author": "Frank Herbert",
                "loans": 1,
                "rating": None,
            },
        ]

    def test_loaned_returned_and_loaned_again_counts_two(self, client, monkeypatch):
        book = add_book(client)
        ada = add_member(client, email="ada@example.com")
        loan_1 = loan_on(client, monkeypatch, book["id"], ada["id"], TODAY)
        return_on(client, monkeypatch, loan_1["id"], TODAY)
        loan_2 = loan_on(client, monkeypatch, book["id"], ada["id"], TODAY)
        assert loan_2["loaned_on"] == TODAY.isoformat()
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular", params={"days": 7})
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": book["id"],
                "title": "Dune",
                "author": "Frank Herbert",
                "loans": 2,
                "rating": None,
            }
        ]


class TestPopularReturnedAndRenewed:
    def test_returned_and_renewed_loans_count(self, client, monkeypatch):
        returned = add_book(client, title="Returned Book")
        renewed = add_book(client, title="Renewed Book")
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        loan_and_return(client, monkeypatch, returned["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, returned["id"], ada["id"], TODAY)
        loan_1 = loan_on(client, monkeypatch, renewed["id"], bob["id"], TODAY)
        assert (
            client.post(f"/loans/{loan_1['id']}/renew", json={"days": 14}).status_code
            == 200
        )
        assert (
            client.post(f"/loans/{loan_1['id']}/renew", json={"days": 14}).status_code
            == 200
        )
        assert client.post(f"/loans/{loan_1['id']}/renew").status_code == 409
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": returned["id"],
                "title": "Returned Book",
                "author": "Frank Herbert",
                "loans": 2,
                "rating": None,
            },
            {
                "book_id": renewed["id"],
                "title": "Renewed Book",
                "author": "Frank Herbert",
                "loans": 1,
                "rating": None,
            },
        ]

    def test_returned_loans_count_like_open_loans(self, client, monkeypatch):
        book = add_book(client, copies=2)
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        loan_and_return(client, monkeypatch, book["id"], ada["id"], TODAY)
        open_loan = loan_on(client, monkeypatch, book["id"], bob["id"], TODAY)
        assert open_loan["returned_on"] is None
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": book["id"],
                "title": "Dune",
                "author": "Frank Herbert",
                "loans": 2,
                "rating": None,
            }
        ]


class TestPopularOrderingAndLimit:
    def test_orders_by_loans_desc_then_title_then_id(self, client, monkeypatch):
        zulu = add_book(client, title="Zulu")
        apple = add_book(client, title="Apple")
        banana = add_book(client, title="Banana")
        zeta = add_book(client, title="Zeta")
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        carol = add_member(client, name="Carol", email="carol@example.com")
        dave = add_member(client, name="Dave", email="dave@example.com")
        erin = add_member(client, name="Erin", email="erin@example.com")
        loan_and_return(client, monkeypatch, zulu["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, zulu["id"], bob["id"], TODAY)
        loan_and_return(client, monkeypatch, apple["id"], carol["id"], TODAY)
        loan_and_return(client, monkeypatch, apple["id"], dave["id"], TODAY)
        loan_and_return(client, monkeypatch, banana["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, zeta["id"], erin["id"], TODAY)
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert [
            (entry["book_id"], entry["title"], entry["loans"])
            for entry in response.json()
        ] == [
            (apple["id"], "Apple", 2),
            (zulu["id"], "Zulu", 2),
            (banana["id"], "Banana", 1),
            (zeta["id"], "Zeta", 1),
        ]

    def test_same_title_and_loans_list_by_id_ascending(self, client, monkeypatch):
        first = add_book(client, title="Twin Peaks")
        second = add_book(client, title="Twin Peaks")
        assert first["id"] < second["id"]
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        loan_and_return(client, monkeypatch, first["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, second["id"], bob["id"], TODAY)
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert [
            (entry["book_id"], entry["title"], entry["loans"])
            for entry in response.json()
        ] == [
            (first["id"], "Twin Peaks", 1),
            (second["id"], "Twin Peaks", 1),
        ]

    def test_limit_caps_the_list(self, client, monkeypatch):
        books = [add_book(client, title=title) for title in ("A", "B", "C", "D", "E")]
        members = [
            add_member(client, name=name, email=f"{name.lower()}@example.com")
            for name in ("Ada", "Bob", "Carol", "Dave", "Erin")
        ]
        for book, member in zip(books, members):
            loan_and_return(client, monkeypatch, book["id"], member["id"], TODAY)
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular", params={"limit": 2})
        assert response.status_code == 200
        assert [entry["title"] for entry in response.json()] == ["A", "B"]
        response = client.get("/reports/popular", params={"limit": 1})
        assert response.json() == [
            {
                "book_id": books[0]["id"],
                "title": "A",
                "author": "Frank Herbert",
                "loans": 1,
                "rating": None,
            }
        ]

    def test_book_without_counted_loan_is_absent(self, client, monkeypatch):
        popular = add_book(client, title="Popular")
        quiet = add_book(client, title="Quiet")
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        carol = add_member(client, name="Carol", email="carol@example.com")
        loan_and_return(client, monkeypatch, popular["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, popular["id"], bob["id"], TODAY)
        loan_on(
            client,
            monkeypatch,
            quiet["id"],
            carol["id"],
            TODAY - datetime.timedelta(days=40),
        )
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": popular["id"],
                "title": "Popular",
                "author": "Frank Herbert",
                "loans": 2,
                "rating": None,
            }
        ]


class TestPopularRating:
    def test_rating_matches_get_book(self, client, monkeypatch):
        rated = add_book(client, title="Rated", copies=2)
        unrated = add_book(client, title="Unrated")
        ada = add_member(client, email="ada@example.com")
        bob = add_member(client, name="Bob", email="bob@example.com")
        carol = add_member(client, name="Carol", email="carol@example.com")
        loan_and_return(client, monkeypatch, rated["id"], ada["id"], TODAY)
        loan_and_return(client, monkeypatch, rated["id"], bob["id"], TODAY)
        loan_and_return(client, monkeypatch, unrated["id"], carol["id"], TODAY)
        assert (
            client.post(
                f"/books/{rated['id']}/ratings", json={"member_id": ada["id"], "stars": 4}
            ).status_code
            == 201
        )
        assert (
            client.post(
                f"/books/{rated['id']}/ratings", json={"member_id": bob["id"], "stars": 5}
            ).status_code
            == 201
        )
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert response.json() == [
            {
                "book_id": rated["id"],
                "title": "Rated",
                "author": "Frank Herbert",
                "loans": 2,
                "rating": 4.5,
            },
            {
                "book_id": unrated["id"],
                "title": "Unrated",
                "author": "Frank Herbert",
                "loans": 1,
                "rating": None,
            },
        ]
        for entry in response.json():
            books = client.get("/books").json()
            book = next(item for item in books if item["id"] == entry["book_id"])
            detail = client.get(f"/books/{book['id']}").json()
            assert entry["rating"] == detail["rating"]


class TestPopularValidation:
    @pytest.mark.parametrize(
        "params",
        [
            {"days": 0},
            {"days": 366},
            {"days": "abc"},
            {"limit": 0},
            {"limit": 51},
            {"limit": "abc"},
        ],
    )
    def test_invalid_days_and_limit_are_422(self, client, params):
        response = client.get("/reports/popular", params=params)
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_no_loans_is_empty_list(self, client, monkeypatch):
        add_book(client)
        add_member(client)
        monkeypatch.setattr(clock, "today", lambda: TODAY)
        response = client.get("/reports/popular")
        assert response.status_code == 200
        assert response.json() == []
