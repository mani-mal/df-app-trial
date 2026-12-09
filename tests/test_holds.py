import datetime
import threading

import pytest
from fastapi.testclient import TestClient

from reading_list import clock


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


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


def create_hold(client, book_id, member_id):
    return client.post(f"/books/{book_id}/holds", json={"member_id": member_id})


def make_full_book(client, today=None):
    """A one-copy book whose only copy is on loan. Returns (book, borrower, loan_id)."""
    book = add_book(client, copies=1)
    borrower = add_member(client, name="Borrower", email="borrower@example.com")
    response = create_loan(client, book["id"], borrower["id"])
    assert response.status_code == 201
    return book, borrower, response.json()["id"]


class TestCreateHold:
    def test_creates_waiting_hold_with_position_one(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        holder = add_member(client, name="Holder", email="holder@example.com")
        response = create_hold(client, book["id"], holder["id"])
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "book_id": book["id"],
            "member_id": holder["id"],
            "placed_on": "2026-01-10",
            "ready_on": None,
            "expires_on": None,
            "state": "waiting",
            "position": 1,
        }

    def test_unknown_book_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        member = add_member(client)
        response = create_hold(client, 999, member["id"])
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_unknown_member_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        response = create_hold(client, book["id"], 999)
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_409_when_a_copy_is_available(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        response = create_hold(client, book["id"], member["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "a copy is available; borrow it"}

    def test_409_when_member_already_has_waiting_hold(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        assert create_hold(client, book["id"], ada["id"]).status_code == 201
        response = create_hold(client, book["id"], ada["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member already holds this book"}

    def test_409_when_member_already_has_ready_hold(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        first = create_hold(client, book["id"], ada["id"])
        assert first.status_code == 201
        assert client.post(f"/loans/{loan_id}/return").status_code == 200
        response = create_hold(client, book["id"], ada["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member already holds this book"}

    def test_409_when_member_has_overdue_loans(self, client, monkeypatch):
        book, borrower, loan_id = make_full_book(client)
        other = add_book(client, title="Other", author="Other Author", copies=1)
        overdue = add_member(client, name="Overdue", email="overdue@example.com")
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        assert create_loan(client, other["id"], overdue["id"], days=1).status_code == 201
        today[0] = datetime.date(2026, 1, 12)
        response = create_hold(client, book["id"], overdue["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member has overdue loans"}

    def test_positions_increases_with_each_waiting_hold(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        linus = add_member(client, name="Linus", email="linus@example.com")
        assert create_hold(client, book["id"], ada["id"]).json()["position"] == 1
        assert create_hold(client, book["id"], grace["id"]).json()["position"] == 2
        assert create_hold(client, book["id"], linus["id"]).json()["position"] == 3


class TestReturnPromotesOldestHold:
    def test_return_makes_oldest_waiting_hold_ready(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        grace_hold = create_hold(client, book["id"], grace["id"]).json()
        assert client.post(f"/loans/{loan_id}/return").status_code == 200
        holds = client.get(f"/books/{book['id']}/holds").json()
        assert holds == [
            {
                "id": ada_hold["id"],
                "book_id": book["id"],
                "member_id": ada["id"],
                "placed_on": "2026-01-10",
                "ready_on": "2026-01-10",
                "expires_on": "2026-01-13",
                "state": "ready",
                "position": 1,
            },
            {
                "id": grace_hold["id"],
                "book_id": book["id"],
                "member_id": grace["id"],
                "placed_on": "2026-01-10",
                "ready_on": None,
                "expires_on": None,
                "state": "waiting",
                "position": 2,
            },
        ]


class TestReadyHoldBorrow:
    def test_only_the_ready_member_may_borrow(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        grace_hold = create_hold(client, book["id"], grace["id"]).json()
        assert client.post(f"/loans/{loan_id}/return").status_code == 200
        response = create_loan(client, book["id"], grace["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "copy is held for another member"}
        response = create_loan(client, book["id"], ada["id"])
        assert response.status_code == 201
        all_holds = client.get(f"/members/{ada['id']}/holds", params={"state": "all"}).json()
        assert all_holds[0]["state"] == "fulfilled"
        still_waiting = client.get(f"/books/{book['id']}/holds").json()
        assert [hold["member_id"] for hold in still_waiting] == [grace["id"]]
        assert still_waiting[0]["state"] == "waiting"
        assert still_waiting[0]["position"] == 1


class TestExpiry:
    def test_expired_ready_hold_passes_copy_to_next(self, client, monkeypatch):
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        assert create_hold(client, book["id"], ada["id"]).status_code == 201
        assert create_hold(client, book["id"], grace["id"]).status_code == 201
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        assert client.post(f"/loans/{loan_id}/return").status_code == 200
        ada_hold = client.get(f"/members/{ada['id']}/holds").json()[0]
        assert ada_hold["state"] == "ready"
        assert ada_hold["expires_on"] == "2026-01-13"
        today[0] = datetime.date(2026, 1, 14)
        response = create_loan(client, book["id"], ada["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "copy is held for another member"}
        holds = client.get(f"/books/{book['id']}/holds").json()
        assert [
            (hold["member_id"], hold["state"], hold["ready_on"], hold["expires_on"])
            for hold in holds
        ] == [(grace["id"], "ready", "2026-01-14", "2026-01-17")]
        all_of_ada = client.get(
            f"/members/{ada['id']}/holds", params={"state": "all"}
        ).json()
        assert all_of_ada[0]["state"] == "expired"
        response = create_loan(client, book["id"], grace["id"])
        assert response.status_code == 201
        all_of_grace = client.get(
            f"/members/{grace['id']}/holds", params={"state": "all"}
        ).json()
        assert all_of_grace[0]["state"] == "fulfilled"


class TestCancelHold:
    def test_cancel_waiting_hold_is_204_and_removals(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        grace_hold = create_hold(client, book["id"], grace["id"]).json()
        response = client.delete(f"/holds/{ada_hold['id']}")
        assert response.status_code == 204
        holds = client.get(f"/books/{book['id']}/holds").json()
        assert [hold["id"] for hold in holds] == [grace_hold["id"]]
        assert holds[0]["position"] == 1
        assert holds[0]["state"] == "waiting"
        assert client.get(f"/members/{ada['id']}/holds").json() == []
        all_holds = client.get(
            f"/members/{ada['id']}/holds", params={"state": "all"}
        ).json()
        assert all_holds[0]["state"] == "cancelled"

    def test_unknown_hold_is_404(self, client):
        response = client.delete("/holds/999")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    @pytest.mark.parametrize("final_state", ["fulfilled", "cancelled", "expired"])
    def test_cancel_inactive_hold_is_409(self, client, monkeypatch, final_state):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        if final_state == "fulfilled":
            assert client.post(f"/loans/{loan_id}/return").status_code == 200
            assert create_loan(client, book["id"], ada["id"]).status_code == 201
        elif final_state == "cancelled":
            assert client.delete(f"/holds/{ada_hold['id']}").status_code == 204
        else:
            grace = add_member(client, name="Grace", email="grace@example.com")
            assert create_hold(client, book["id"], grace["id"]).status_code == 201
            assert client.post(f"/loans/{loan_id}/return").status_code == 200
            today_box = [datetime.date(2026, 1, 14)]
            monkeypatch.setattr(clock, "today", lambda: today_box[0])
            assert create_loan(client, book["id"], ada["id"]).status_code == 409
        response = client.delete(f"/holds/{ada_hold['id']}")
        assert response.status_code == 409
        assert response.json() == {"detail": "hold is not active"}

    def test_cancel_ready_hold_passes_copy_to_next(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        grace_hold = create_hold(client, book["id"], grace["id"]).json()
        assert client.post(f"/loans/{loan_id}/return").status_code == 200
        response = client.delete(f"/holds/{ada_hold['id']}")
        assert response.status_code == 204
        holds = client.get(f"/books/{book['id']}/holds").json()
        assert holds == [
            {
                "id": grace_hold["id"],
                "book_id": book["id"],
                "member_id": grace["id"],
                "placed_on": "2026-01-10",
                "ready_on": "2026-01-10",
                "expires_on": "2026-01-13",
                "state": "ready",
                "position": 1,
            }
        ]
        response = create_loan(client, book["id"], ada["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "copy is held for another member"}
        assert create_loan(client, book["id"], grace["id"]).status_code == 201


class TestListHolds:
    def test_book_holds_lists_active_in_queue_order(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        grace_hold = create_hold(client, book["id"], grace["id"]).json()
        response = client.get(f"/books/{book['id']}/holds")
        assert response.status_code == 200
        assert response.json() == [
            {
                "id": ada_hold["id"],
                "book_id": book["id"],
                "member_id": ada["id"],
                "placed_on": "2026-01-10",
                "ready_on": None,
                "expires_on": None,
                "state": "waiting",
                "position": 1,
            },
            {
                "id": grace_hold["id"],
                "book_id": book["id"],
                "member_id": grace["id"],
                "placed_on": "2026-01-10",
                "ready_on": None,
                "expires_on": None,
                "state": "waiting",
                "position": 2,
            },
        ]

    def test_book_holds_unknown_book_is_404(self, client):
        response = client.get("/books/999/holds")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_member_holds_default_is_active(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(client)
        ada = add_member(client, name="Ada", email="ada@example.com")
        ada_hold = create_hold(client, book["id"], ada["id"]).json()
        assert client.delete(f"/holds/{ada_hold['id']}").status_code == 204
        second = create_hold(client, book["id"], ada["id"]).json()
        active = client.get(f"/members/{ada['id']}/holds").json()
        assert [hold["id"] for hold in active] == [second["id"]]
        all_holds = client.get(
            f"/members/{ada['id']}/holds", params={"state": "all"}
        ).json()
        assert [hold["id"] for hold in all_holds] == [ada_hold["id"], second["id"]]
        assert [hold["state"] for hold in all_holds] == ["cancelled", "waiting"]

    def test_member_holds_unknown_member_is_404(self, client):
        response = client.get("/members/999/holds")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_member_holds_bad_state_is_422(self, client):
        member = add_member(client)
        response = client.get(f"/members/{member['id']}/holds", params={"state": "open"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestConcurrentHolds:
    @pytest.fixture()
    def file_client(self, tmp_path):
        from reading_list.app import create_app

        app = create_app(str(tmp_path / "library.db"))
        with TestClient(app) as test_client:
            yield test_client

    def test_two_threads_placing_holds_get_distinct_positions(
        self, file_client, monkeypatch
    ):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book, borrower, loan_id = make_full_book(file_client)
        ada = add_member(file_client, name="Ada", email="ada@example.com")
        grace = add_member(file_client, name="Grace", email="grace@example.com")
        barrier = threading.Barrier(2)
        results = {}

        def place(key, member_id):
            barrier.wait()
            results[key] = create_hold(file_client, book["id"], member_id)

        threads = [
            threading.Thread(target=place, args=(key, member["id"]))
            for key, member in (("ada", ada), ("grace", grace))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for thread in threads:
            assert not thread.is_alive()
        assert results["ada"].status_code == 201
        assert results["grace"].status_code == 201
        positions = sorted(
            results[key].json()["position"] for key in ("ada", "grace")
        )
        assert positions == [1, 2]
        assert results["ada"].json()["member_id"] == ada["id"]
        assert results["grace"].json()["member_id"] == grace["id"]
