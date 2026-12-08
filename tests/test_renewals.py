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


def add_book(client, title="Dune", author="Frank Herbert", copies=None):
    payload = {"title": title, "author": author}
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
    response = client.post("/loans", json=payload)
    assert response.status_code == 201
    return response.json()


class TestRenewLoan:
    def test_renews_with_default_fourteen_days(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14)
        response = client.post(f"/loans/{loan['id']}/renew")
        assert response.status_code == 200
        assert response.json() == {
            "id": loan["id"],
            "book_id": book["id"],
            "member_id": member["id"],
            "loaned_on": "2026-01-10",
            "due_on": "2026-02-07",
            "returned_on": None,
            "renewals": 1,
        }

    def test_renews_with_given_days(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14)
        response = client.post(f"/loans/{loan['id']}/renew", json={"days": 30})
        assert response.status_code == 200
        assert response.json()["due_on"] == "2026-02-23"
        assert response.json()["renewals"] == 1
        response = client.post(f"/loans/{loan['id']}/renew", json={"days": 1})
        assert response.status_code == 200
        assert response.json()["due_on"] == "2026-02-24"
        assert response.json()["renewals"] == 2

    @pytest.mark.parametrize("days", [1, 30])
    def test_days_boundaries_one_and_thirty(self, client, monkeypatch, days):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"])
        response = client.post(f"/loans/{loan['id']}/renew", json={"days": days})
        assert response.status_code == 200
        assert response.json()["due_on"] == (
            datetime.date(2026, 1, 24) + datetime.timedelta(days=days)
        ).isoformat()

    @pytest.mark.parametrize("days", [0, 31, -1, 14.5, "14", True])
    def test_days_outside_range_is_422(self, client, monkeypatch, days):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"])
        response = client.post(f"/loans/{loan['id']}/renew", json={"days": days})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_unknown_loan_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        response = client.post("/loans/999/renew")
        assert response.status_code == 404
        assert response.json() == {"detail": "loan not found"}

    def test_returned_loan_is_409(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"])
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        response = client.post(f"/loans/{loan['id']}/renew")
        assert response.status_code == 409
        assert response.json() == {"detail": "loan already returned"}

    def test_third_renewal_is_409(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"])
        assert client.post(f"/loans/{loan['id']}/renew").status_code == 200
        assert client.post(f"/loans/{loan['id']}/renew").status_code == 200
        response = client.post(f"/loans/{loan['id']}/renew")
        assert response.status_code == 409
        assert response.json() == {"detail": "loan renewed too many times"}

    def test_overdue_loan_is_409(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14)
        today[0] = datetime.date(2026, 1, 25)
        response = client.post(f"/loans/{loan['id']}/renew")
        assert response.status_code == 409
        assert response.json() == {"detail": "loan is overdue; return it instead"}
        stored = client.get("/loans").json()[0]
        assert stored["due_on"] == "2026-01-24"
        assert stored["renewals"] == 0

    def test_due_on_equal_to_today_is_not_overdue(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=5)
        today[0] = datetime.date(2026, 1, 15)
        response = client.post(f"/loans/{loan['id']}/renew", json={"days": 7})
        assert response.status_code == 200
        assert response.json()["due_on"] == "2026-01-22"

    def test_empty_json_body_renews_with_default_fourteen_days(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"])
        response = client.post(
            f"/loans/{loan['id']}/renew",
            content=b"",
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 200
        assert response.json()["due_on"] == "2026-02-07"
        assert response.json()["renewals"] == 1


class TestConcurrentRenewals:
    @pytest.fixture()
    def file_client(self, tmp_path):
        from reading_list.app import create_app

        app = create_app(str(tmp_path / "library.db"))
        with TestClient(app) as test_client:
            yield test_client

    def test_two_threads_renewing_by_seven_days_stack(self, file_client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(file_client, copies=2)
        member = add_member(file_client)
        loan = create_loan(file_client, book["id"], member["id"])
        barrier = threading.Barrier(2)
        results = {}

        def renew(key):
            barrier.wait()
            response = file_client.post(
                f"/loans/{loan['id']}/renew", json={"days": 7}
            )
            results[key] = response.status_code

        threads = [threading.Thread(target=renew, args=(key,)) for key in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for thread in threads:
            assert not thread.is_alive()
        assert sorted(results.values()) == [200, 200]
        stored = file_client.get("/loans").json()[0]
        assert stored["due_on"] == (
            datetime.date.fromisoformat(loan["due_on"]) + datetime.timedelta(days=14)
        ).isoformat()
        assert stored["renewals"] == 2

    def test_three_threads_renewing_give_two_200_and_one_409(
        self, file_client, monkeypatch
    ):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(file_client, copies=3)
        member = add_member(file_client)
        loan = create_loan(file_client, book["id"], member["id"])
        barrier = threading.Barrier(3)
        results = {}

        def renew(key):
            barrier.wait()
            response = file_client.post(
                f"/loans/{loan['id']}/renew", json={"days": 7}
            )
            results[key] = response.status_code

        threads = [
            threading.Thread(target=renew, args=(key,)) for key in ("a", "b", "c")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        for thread in threads:
            assert not thread.is_alive()
        assert sorted(results.values()) == [200, 200, 409]
        loan_after = file_client.get("/loans").json()[0]
        assert loan_after["renewals"] == 2
        assert loan_after["due_on"] == (
            datetime.date.fromisoformat(loan["due_on"]) + datetime.timedelta(days=14)
        ).isoformat()


class TestMemberLoanHistory:
    def test_returns_history_with_title_and_renewals(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=3)
        other = add_book(client, title="Neuromancer", author="William Gibson")
        ada = add_member(client, name="Ada", email="ada@example.com")
        grace = add_member(client, name="Grace", email="grace@example.com")
        ada_loan = create_loan(client, book["id"], ada["id"])
        other_loan = create_loan(client, other["id"], ada["id"])
        create_loan(client, book["id"], grace["id"])
        response = client.get(f"/members/{ada['id']}/loans")
        assert response.status_code == 200
        assert response.json() == [
            {
                "id": other_loan["id"],
                "book_id": other["id"],
                "title": "Neuromancer",
                "loaned_on": other_loan["loaned_on"],
                "due_on": other_loan["due_on"],
                "returned_on": None,
                "renewals": 0,
            },
            {
                "id": ada_loan["id"],
                "book_id": book["id"],
                "title": "Dune",
                "loaned_on": ada_loan["loaned_on"],
                "due_on": ada_loan["due_on"],
                "returned_on": None,
                "renewals": 0,
            },
        ]

    def test_orders_by_newest_loaned_on_then_id_descending(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 5)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client, copies=4)
        ada = add_member(client)
        loan_day5 = create_loan(client, book["id"], ada["id"])["id"]
        today[0] = datetime.date(2026, 1, 3)
        loan_day3_a = create_loan(client, book["id"], ada["id"])["id"]
        loan_day3_b = create_loan(client, book["id"], ada["id"])["id"]
        today[0] = datetime.date(2026, 1, 4)
        loan_day4 = create_loan(client, book["id"], ada["id"])["id"]
        response = client.get(f"/members/{ada['id']}/loans")
        assert response.status_code == 200
        assert [loan["id"] for loan in response.json()] == [
            loan_day5,
            loan_day4,
            loan_day3_b,
            loan_day3_a,
        ]

    def test_status_open_only(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client)
        open_loan = create_loan(client, book["id"], ada["id"])
        returned_loan = create_loan(client, book["id"], ada["id"])
        assert client.post(f"/loans/{returned_loan['id']}/return").status_code == 200
        response = client.get(
            f"/members/{ada['id']}/loans", params={"status": "open"}
        )
        assert response.status_code == 200
        assert [loan["id"] for loan in response.json()] == [open_loan["id"]]

    def test_status_returned_only(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client)
        open_loan = create_loan(client, book["id"], ada["id"])
        returned_loan = create_loan(client, book["id"], ada["id"])
        assert client.post(f"/loans/{returned_loan['id']}/return").status_code == 200
        response = client.get(
            f"/members/{ada['id']}/loans", params={"status": "returned"}
        )
        assert response.status_code == 200
        assert [loan["id"] for loan in response.json()] == [returned_loan["id"]]

    def test_default_status_is_all(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        book = add_book(client, copies=2)
        ada = add_member(client)
        create_loan(client, book["id"], ada["id"])
        second = create_loan(client, book["id"], ada["id"])
        assert client.post(f"/loans/{second['id']}/return").status_code == 200
        response = client.get(f"/members/{ada['id']}/loans")
        assert response.status_code == 200
        assert len(response.json()) == 2

    def test_unknown_member_is_404(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        response = client.get("/members/999/loans")
        assert response.status_code == 404
        assert response.json() == {"detail": "member not found"}

    @pytest.mark.parametrize("status", ["", "openly", "OPEN", "borrowed", "pending"])
    def test_unknown_status_is_422(self, client, monkeypatch, status):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        ada = add_member(client)
        response = client.get(
            f"/members/{ada['id']}/loans", params={"status": status}
        )
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
