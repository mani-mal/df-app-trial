import datetime

import pytest
from fastapi.testclient import TestClient

from reading_list import clock


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def add_book(client, title, author, copies=1):
    response = client.post("/books", json={"title": title, "author": author, "copies": copies})
    assert response.status_code == 201
    return response.json()


def add_member(client, name, email):
    response = client.post("/members", json={"name": name, "email": email})
    assert response.status_code == 201
    return response.json()


def create_loan(client, book_id, member_id, **extra):
    return client.post("/loans", json={"book_id": book_id, "member_id": member_id, **extra})


def create_hold(client, book_id, member_id):
    return client.post(f"/books/{book_id}/holds", json={"member_id": member_id})


def create_rating(client, book_id, member_id, stars):
    return client.post(f"/books/{book_id}/ratings", json={"member_id": member_id, "stars": stars})


def get_summary(client, member_id):
    return client.get(f"/members/{member_id}/summary")


class TestMemberSummary:
    def test_member_without_activity_answers_all_zeros(self, client, monkeypatch):
        today_box = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today_box[0])
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        response = get_summary(client, member["id"])
        assert response.status_code == 200
        assert response.json() == {
            "member_id": member["id"],
            "name": "Ada Lovelace",
            "loans_total": 0,
            "loans_open": 0,
            "loans_overdue": 0,
            "unpaid_fines_cents": 0,
            "holds_waiting": 0,
            "holds_ready": 0,
            "ratings": 0,
        }

    def test_returned_open_and_overdue_loans_count(self, client, monkeypatch):
        today_box = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today_box[0])
        first = add_book(client, "First", "First Author")
        second = add_book(client, "Second", "Second Author")
        third = add_book(client, "Third", "Third Author")
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        returned = create_loan(client, first["id"], member["id"])
        assert returned.status_code == 201
        assert client.post(f"/loans/{returned.json()['id']}/return").status_code == 200
        assert create_loan(client, second["id"], member["id"]).status_code == 201
        overdue = create_loan(client, third["id"], member["id"], days=1)
        assert overdue.status_code == 201
        assert overdue.json()["due_on"] == "2026-01-11"
        today_box[0] = datetime.date(2026, 1, 12)
        summary = get_summary(client, member["id"]).json()
        assert summary["loans_total"] == 3
        assert summary["loans_open"] == 2
        assert summary["loans_overdue"] == 1

    def test_loan_due_today_is_open_not_overdue(self, client, monkeypatch):
        today_box = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today_box[0])
        book = add_book(client, "Dune", "Frank Herbert")
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        loan = create_loan(client, book["id"], member["id"], days=14)
        assert loan.status_code == 201
        assert loan.json()["due_on"] == "2026-01-24"
        today_box[0] = datetime.date(2026, 1, 24)
        summary = get_summary(client, member["id"]).json()
        assert summary["loans_total"] == 1
        assert summary["loans_open"] == 1
        assert summary["loans_overdue"] == 0

    def test_unpaid_fines_count_only_the_unpaid(self, client, monkeypatch):
        today_box = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today_box[0])
        book = add_book(client, "Dune", "Frank Herbert")
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        first = create_loan(client, book["id"], member["id"], days=14)
        assert first.status_code == 201
        today_box[0] = datetime.date(2026, 1, 25)
        assert client.post(f"/loans/{first.json()['id']}/return").status_code == 200
        assert client.post(f"/members/{member['id']}/fines/pay").status_code == 200
        second = create_loan(client, book["id"], member["id"], days=14)
        assert second.status_code == 201
        today_box[0] = datetime.date(2026, 2, 10)
        assert client.post(f"/loans/{second.json()['id']}/return").status_code == 200
        summary = get_summary(client, member["id"]).json()
        assert summary["unpaid_fines_cents"] == 50
        assert (
            client.get(f"/members/{member['id']}").json()["unpaid_fines_cents"] == 50
        )

    def test_waiting_ready_and_stale_ready_holds_count(self, client, monkeypatch):
        today_box = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today_box[0])
        waiting_book = add_book(client, "Waiting", "Waiting Author")
        ready_book = add_book(client, "Ready", "Ready Author")
        stale_book = add_book(client, "Stale", "Stale Author")
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        other = add_member(client, "Borrower", "borrower@example.com")
        assert create_loan(client, waiting_book["id"], other["id"]).status_code == 201
        assert create_hold(client, waiting_book["id"], member["id"]).status_code == 201
        stale_loan = create_loan(client, stale_book["id"], other["id"])
        assert stale_loan.status_code == 201
        assert create_hold(client, stale_book["id"], member["id"]).status_code == 201
        assert client.post(f"/loans/{stale_loan.json()['id']}/return").status_code == 200
        today_box[0] = datetime.date(2026, 1, 12)
        ready_loan = create_loan(client, ready_book["id"], other["id"])
        assert ready_loan.status_code == 201
        assert create_hold(client, ready_book["id"], member["id"]).status_code == 201
        assert client.post(f"/loans/{ready_loan.json()['id']}/return").status_code == 200
        today_box[0] = datetime.date(2026, 1, 14)
        summary = get_summary(client, member["id"]).json()
        assert summary["holds_waiting"] == 1
        assert summary["holds_ready"] == 1
        all_holds = client.get(
            f"/members/{member['id']}/holds", params={"state": "all"}
        ).json()
        assert [(hold["book_id"], hold["state"]) for hold in all_holds] == [
            (waiting_book["id"], "waiting"),
            (stale_book["id"], "ready"),
            (ready_book["id"], "ready"),
        ]

    def test_ratings_count_books_the_member_rated(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        first = add_book(client, "First", "First Author")
        second = add_book(client, "Second", "Second Author")
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        first_loan = create_loan(client, first["id"], member["id"])
        assert first_loan.status_code == 201
        assert client.post(f"/loans/{first_loan.json()['id']}/return").status_code == 200
        second_loan = create_loan(client, second["id"], member["id"])
        assert second_loan.status_code == 201
        assert client.post(f"/loans/{second_loan.json()['id']}/return").status_code == 200
        assert create_rating(client, first["id"], member["id"], 4).status_code == 201
        assert create_rating(client, second["id"], member["id"], 5).status_code == 201
        summary = get_summary(client, member["id"]).json()
        assert summary["ratings"] == 2

    def test_other_members_activity_is_not_counted(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 10))
        member = add_member(client, "Ada Lovelace", "ada@example.com")
        other = add_member(client, "Grace Hopper", "grace@example.com")
        loaned = add_book(client, "Loaned", "Loaned Author")
        held = add_book(client, "Held", "Held Author")
        rated = add_book(client, "Rated", "Rated Author")
        borrower = add_member(client, "Borrower", "borrower@example.com")
        assert create_loan(client, loaned["id"], other["id"]).status_code == 201
        assert create_loan(client, held["id"], borrower["id"]).status_code == 201
        assert create_hold(client, held["id"], other["id"]).status_code == 201
        rated_loan = create_loan(client, rated["id"], other["id"])
        assert rated_loan.status_code == 201
        assert client.post(f"/loans/{rated_loan.json()['id']}/return").status_code == 200
        assert create_rating(client, rated["id"], other["id"], 4).status_code == 201
        summary = get_summary(client, member["id"]).json()
        assert summary == {
            "member_id": member["id"],
            "name": "Ada Lovelace",
            "loans_total": 0,
            "loans_open": 0,
            "loans_overdue": 0,
            "unpaid_fines_cents": 0,
            "holds_waiting": 0,
            "holds_ready": 0,
            "ratings": 0,
        }
        other_summary = get_summary(client, other["id"]).json()
        assert other_summary["loans_total"] == 2
        assert other_summary["loans_open"] == 1
        assert other_summary["loans_overdue"] == 0
        assert other_summary["unpaid_fines_cents"] == 0
        assert other_summary["holds_waiting"] == 1
        assert other_summary["holds_ready"] == 0
        assert other_summary["ratings"] == 1

    def test_unknown_member_is_404(self, client):
        response = client.get("/members/999/summary")
        assert response.status_code == 404
        assert response.json() == {"detail": "member not found"}
