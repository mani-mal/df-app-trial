import datetime
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from reading_list import clock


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


def create_loan(client, book_id, member_id, **extra):
    payload = {"book_id": book_id, "member_id": member_id, **extra}
    return client.post("/loans", json=payload)


class TestCreateLoan:
    def test_returns_201_with_all_fields(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "book_id": book["id"],
            "member_id": member["id"],
            "loaned_on": "2026-01-10",
            "due_on": "2026-01-24",
            "returned_on": None,
            "renewals": 0,
        }

    def test_default_days_is_fourteen(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 2, 1))
        book = add_book(client)
        member = add_member(client)
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201
        loan = response.json()
        loaned = datetime.date.fromisoformat(loan["loaned_on"])
        due = datetime.date.fromisoformat(loan["due_on"])
        assert (due - loaned).days == 14

    @pytest.mark.parametrize("days", [1, 60])
    def test_days_boundaries_one_and_sixty(self, client, monkeypatch, days):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        response = create_loan(client, book["id"], member["id"], days=days)
        assert response.status_code == 201
        loan = response.json()
        loaned = datetime.date.fromisoformat(loan["loaned_on"])
        due = datetime.date.fromisoformat(loan["due_on"])
        assert (due - loaned).days == days

    @pytest.mark.parametrize("days", [10, 30])
    def test_custom_days_in_range(self, client, monkeypatch, days):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        response = create_loan(client, book["id"], member["id"], days=days)
        assert response.status_code == 201
        loan = response.json()
        assert loan["due_on"] == (
            datetime.date(2026, 1, 10) + datetime.timedelta(days=days)
        ).isoformat()

    @pytest.mark.parametrize("bad_days", [0, 61, -1, -14, 14.5, "14", True])
    def test_invalid_days_is_422_with_string_detail(self, client, monkeypatch, bad_days):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        response = create_loan(client, book["id"], member["id"], days=bad_days)
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_missing_book_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        member = add_member(client)
        response = create_loan(client, 999, member["id"])
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_missing_member_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        response = create_loan(client, book["id"], 999)
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_no_copies_available_is_409_and_recovers_after_return(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=1)
        first = add_member(client, name="First", email="first@example.com")
        second = add_member(client, name="Second", email="second@example.com")
        response = create_loan(client, book["id"], first["id"])
        assert response.status_code == 201
        response = create_loan(client, book["id"], second["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "no copies available"}
        first_loan_id = client.get(f"/loans?member_id={first['id']}").json()[0]["id"]
        assert client.post(f"/loans/{first_loan_id}/return").status_code == 200
        response = create_loan(client, book["id"], second["id"])
        assert response.status_code == 201

    @pytest.mark.parametrize("copies", [2, 3])
    def test_n_copies_allow_n_open_loans_then_409(self, client, monkeypatch, copies):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=copies)
        for index in range(copies):
            member = add_member(client, name=f"Member {index}", email=f"m{index}@example.com")
            assert create_loan(client, book["id"], member["id"]).status_code == 201
        extra = add_member(client, name="Extra", email="extra@example.com")
        response = create_loan(client, book["id"], extra["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "no copies available"}

    def test_concurrent_borrows_of_last_copy_give_one_201_and_one_409(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=1)
        first = add_member(client, name="First", email="first@example.com")
        second = add_member(client, name="Second", email="second@example.com")
        barrier = threading.Barrier(2)
        results = {}

        def borrow(key, member_id):
            barrier.wait()
            response = client.post(
                "/loans", json={"book_id": book["id"], "member_id": member_id}
            )
            results[key] = response.status_code

        threads = [
            threading.Thread(target=borrow, args=(key, member["id"]))
            for key, member in (("first", first), ("second", second))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for thread in threads:
            assert not thread.is_alive()
        assert sorted(results.values()) == [201, 409]
        assert client.get(f"/books/{book['id']}").json()["available"] == 0
        assert len(client.get("/loans", params={"open": "true"}).json()) == 1

    def test_member_with_overdue_open_loan_cannot_borrow(self, client, monkeypatch):
        book = add_book(client, copies=2)
        overdue = add_member(client, name="Overdue", email="overdue@example.com")
        other = add_member(client, name="Other", email="other@example.com")
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        assert create_loan(client, book["id"], overdue["id"], days=1).status_code == 201
        today[0] = datetime.date(2026, 1, 12)
        response = create_loan(client, book["id"], overdue["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member has overdue loans"}
        assert create_loan(client, book["id"], other["id"]).status_code == 201

    def test_member_whose_loans_are_not_overdue_can_borrow(self, client, monkeypatch):
        book = add_book(client, copies=3)
        member = add_member(client)
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        assert create_loan(client, book["id"], member["id"], days=14).status_code == 201
        today[0] = datetime.date(2026, 1, 23)
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201

    def test_due_on_equal_to_today_is_not_overdue(self, client, monkeypatch):
        book = add_book(client, copies=2)
        member = add_member(client)
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        assert create_loan(client, book["id"], member["id"], days=5).status_code == 201
        today[0] = datetime.date(2026, 1, 15)
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201


class TestReturnLoan:
    def test_returns_200_with_returned_on_equal_to_today(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 3, 5))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"]).json()
        response = client.post(f"/loans/{loan['id']}/return")
        assert response.status_code == 200
        assert response.json() == {
            "id": loan["id"],
            "book_id": loan["book_id"],
            "member_id": loan["member_id"],
            "loaned_on": loan["loaned_on"],
            "due_on": loan["due_on"],
            "returned_on": "2026-03-05",
            "renewals": 0,
        }

    def test_unknown_loan_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 3, 5))
        response = client.post("/loans/999/return")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_already_returned_loan_is_409(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 3, 5))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"]).json()
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        response = client.post(f"/loans/{loan['id']}/return")
        assert response.status_code == 409
        assert response.json() == {"detail": "loan already returned"}
        assert client.get("/loans").json()[0]["returned_on"] == "2026-03-05"


class TestListLoans:
    def test_orders_by_loaned_on_then_id(self, client, monkeypatch):
        book = add_book(client, copies=4)
        members = [
            add_member(client, name=f"M{i}", email=f"m{i}@example.com") for i in range(4)
        ]
        today = [datetime.date(2026, 1, 5)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        loan_day5 = create_loan(client, book["id"], members[0]["id"]).json()["id"]
        today[0] = datetime.date(2026, 1, 3)
        loan_day3_a = create_loan(client, book["id"], members[1]["id"]).json()["id"]
        loan_day3_b = create_loan(client, book["id"], members[2]["id"]).json()["id"]
        today[0] = datetime.date(2026, 1, 4)
        loan_day4 = create_loan(client, book["id"], members[3]["id"]).json()["id"]
        response = client.get("/loans")
        assert response.status_code == 200
        assert [loan["id"] for loan in response.json()] == [
            loan_day3_a,
            loan_day3_b,
            loan_day4,
            loan_day5,
        ]

    def test_filters_by_member_id(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=3)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_loan = create_loan(client, book["id"], ada["id"]).json()
        grace_loan = create_loan(client, book["id"], grace["id"]).json()
        response = client.get("/loans", params={"member_id": ada["id"]})
        assert response.status_code == 200
        assert [loan["id"] for loan in response.json()] == [ada_loan["id"]]
        response = client.get("/loans", params={"member_id": grace["id"]})
        assert [loan["id"] for loan in response.json()] == [grace_loan["id"]]

    def test_filters_by_open(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_loan = create_loan(client, book["id"], ada["id"]).json()
        grace_loan = create_loan(client, book["id"], grace["id"]).json()
        assert client.post(f"/loans/{grace_loan['id']}/return").status_code == 200
        response = client.get("/loans", params={"open": "true"})
        assert [loan["id"] for loan in response.json()] == [ada_loan["id"]]
        response = client.get("/loans", params={"open": "false"})
        assert [loan["id"] for loan in response.json()] == [grace_loan["id"]]

    def test_filters_combine_member_id_and_open(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=3)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_open = create_loan(client, book["id"], ada["id"]).json()
        ada_closed = create_loan(client, book["id"], ada["id"]).json()
        grace_open = create_loan(client, book["id"], grace["id"]).json()
        assert client.post(f"/loans/{ada_closed['id']}/return").status_code == 200
        response = client.get("/loans", params={"member_id": ada["id"], "open": "true"})
        assert [loan["id"] for loan in response.json()] == [ada_open["id"]]
        response = client.get("/loans", params={"member_id": ada["id"], "open": "false"})
        assert [loan["id"] for loan in response.json()] == [ada_closed["id"]]
        response = client.get("/loans", params={"member_id": grace["id"], "open": "true"})
        assert [loan["id"] for loan in response.json()] == [grace_open["id"]]

    def test_unknown_member_returns_200_empty_list(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        create_loan(client, book["id"], member["id"])
        response = client.get("/loans", params={"member_id": 999})
        assert response.status_code == 200
        assert response.json() == []

    def test_empty_when_no_loans(self, client):
        response = client.get("/loans")
        assert response.status_code == 200
        assert response.json() == []


class TestAvailable:
    def test_get_books_and_get_book_include_available(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, title="Dune", copies=3)
        member = add_member(client)
        assert client.get("/books").json()[0]["available"] == 3
        assert client.get(f"/books/{book['id']}").json()["available"] == 3
        loan_a = create_loan(client, book["id"], member["id"]).json()
        assert client.get("/books").json()[0]["available"] == 2
        assert client.get(f"/books/{book['id']}").json()["available"] == 2
        loan_b = create_loan(client, book["id"], member["id"]).json()
        assert client.get(f"/books/{book['id']}").json()["available"] == 1
        assert client.post(f"/loans/{loan_a['id']}/return").status_code == 200
        assert client.get("/books").json()[0]["available"] == 2
        assert client.get(f"/books/{book['id']}").json()["available"] == 2
        create_loan(client, book["id"], member["id"])
        create_loan(client, book["id"], member["id"])
        assert client.get("/books").json()[0]["available"] == 0
        assert client.get(f"/books/{book['id']}").json()["available"] == 0


class TestDeleteGuards:
    def test_delete_book_with_open_loans_is_409_and_204_after_return(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"]).json()
        response = client.delete(f"/books/{book['id']}")
        assert response.status_code == 409
        assert response.json() == {"detail": "book has open loans"}
        assert client.get(f"/books/{book['id']}").status_code == 200
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert client.delete(f"/books/{book['id']}").status_code == 204

    def test_delete_member_with_open_loans_is_409_and_204_after_return(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"]).json()
        response = client.delete(f"/members/{member['id']}")
        assert response.status_code == 409
        assert response.json() == {"detail": "member has open loans"}
        assert client.get(f"/members/{member['id']}").status_code == 200
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert client.delete(f"/members/{member['id']}").status_code == 204

    def test_returned_loans_do_not_block_delete(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"]).json()
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert client.delete(f"/books/{book['id']}").status_code == 204
        assert client.delete(f"/members/{member['id']}").status_code == 204


class TestPatchBookCopiesGuard:
    def test_cannot_lower_copies_below_open_loans(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        create_loan(client, book["id"], ada["id"])
        create_loan(client, book["id"], grace["id"])
        response = client.patch(f"/books/{book['id']}", json={"copies": 1})
        assert response.status_code == 409
        assert response.json() == {"detail": "cannot lower copies below open loans"}
        updated = client.get(f"/books/{book['id']}").json()
        assert updated["copies"] == 2
        assert updated["available"] == 0

    def test_copies_equal_to_open_loans_is_allowed(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=3)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        create_loan(client, book["id"], ada["id"])
        create_loan(client, book["id"], grace["id"])
        response = client.patch(f"/books/{book['id']}", json={"copies": 2})
        assert response.status_code == 200
        assert response.json()["copies"] == 2
        assert client.get(f"/books/{book['id']}").json()["available"] == 0

    def test_copies_above_open_loans_is_allowed_and_other_fields_still_work(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        member = add_member(client)
        create_loan(client, book["id"], member["id"])
        response = client.patch(
            f"/books/{book['id']}", json={"title": "Dune Messiah", "copies": 5}
        )
        assert response.status_code == 200
        assert response.json()["title"] == "Dune Messiah"
        assert response.json()["copies"] == 5
        assert client.get(f"/books/{book['id']}").json()["available"] == 4


class TestConcurrency:
    def test_two_threads_writing_different_endpoints_keep_both_writes(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=3)
        ada = add_member(client, name="Ada", email="ada@example.com")
        barrier = threading.Barrier(2)
        results = {}

        def create_book():
            barrier.wait()
            results["book"] = client.post(
                "/books", json={"title": "Hyperion", "author": "Dan Simmons"}
            )

        def create_loan():
            barrier.wait()
            results["loan"] = client.post(
                "/loans", json={"book_id": book["id"], "member_id": ada["id"]}
            )

        threads = [
            threading.Thread(target=create_book),
            threading.Thread(target=create_loan),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for thread in threads:
            assert not thread.is_alive()
        assert results["book"].status_code == 201
        assert results["loan"].status_code == 201
        titles = [b["title"] for b in client.get("/books").json()]
        assert "Hyperion" in titles
        assert client.get(f"/books/{book['id']}").json()["available"] == 2
        assert len(client.get("/loans", params={"open": "true"}).json()) == 1

    def test_borrow_while_write_lock_held_is_503(self, monkeypatch, tmp_path):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        from reading_list.app import create_app

        db_path = str(tmp_path / "library.db")
        app = create_app(db_path)
        with TestClient(app) as file_client:
            book = add_book(file_client, copies=2)
            ada = add_member(file_client, name="Ada", email="ada@example.com")
            hold = sqlite3.connect(db_path)
            try:
                hold.execute("BEGIN IMMEDIATE")
                hold.execute(
                    "INSERT INTO books (title, author, copies) VALUES (?, ?, ?)",
                    ("Blocking", "Writer", 1),
                )
                time.sleep(0.05)
                response = file_client.post(
                    "/loans", json={"book_id": book["id"], "member_id": ada["id"]}
                )
                assert response.status_code == 503
                assert response.json() == {"detail": "the database is busy, try again"}
            finally:
                hold.rollback()
                hold.close()
            response = file_client.post(
                "/loans", json={"book_id": book["id"], "member_id": ada["id"]}
            )
            assert response.status_code == 201
