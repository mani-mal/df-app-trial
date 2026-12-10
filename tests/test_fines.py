import datetime
import sqlite3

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
    return client.post("/loans", json=payload)


class TestLateReturnFine:
    def test_return_three_days_late_gets_75_cents_fine(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14).json()
        assert (
            client.get(f"/members/{member['id']}").json()["unpaid_fines_cents"] == 0
        )
        today[0] = datetime.date(2026, 1, 27)
        response = client.post(f"/loans/{loan['id']}/return")
        assert response.status_code == 200
        assert response.json()["returned_on"] == "2026-01-27"
        member = client.get(f"/members/{member['id']}").json()
        assert member["unpaid_fines_cents"] == 75

    def test_return_on_due_date_gets_no_fine(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14).json()
        today[0] = datetime.date(2026, 1, 24)
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        member = client.get(f"/members/{member['id']}").json()
        assert member["unpaid_fines_cents"] == 0

    def test_fine_cents_column_values(self, monkeypatch, tmp_path):
        from reading_list.app import create_app

        db_path = str(tmp_path / "library.db")
        app = create_app(db_path)
        with TestClient(app) as test_client:
            today = [datetime.date(2026, 1, 10)]
            monkeypatch.setattr(clock, "today", lambda: today[0])
            book = add_book(test_client, copies=2)
            ada = add_member(test_client, name="Ada", email="ada@example.com")
            grace = add_member(test_client, name="Grace", email="grace@example.com")
            ada_loan = create_loan(test_client, book["id"], ada["id"], days=7).json()
            grace_loan = create_loan(
                test_client, book["id"], grace["id"], days=7
            ).json()
            raw = sqlite3.connect(db_path)
            try:
                assert raw.execute(
                    "SELECT fine_cents FROM loans WHERE id = ?", (ada_loan["id"],)
                ).fetchone()[0] is None
            finally:
                raw.close()
            today[0] = datetime.date(2026, 1, 17)
            assert test_client.post(f"/loans/{grace_loan['id']}/return").status_code == 200
            today[0] = datetime.date(2026, 1, 20)
            assert test_client.post(f"/loans/{ada_loan['id']}/return").status_code == 200
            raw = sqlite3.connect(db_path)
            try:
                fines = dict(
                    raw.execute("SELECT id, fine_cents FROM loans").fetchall()
                )
            finally:
                raw.close()
            assert fines[ada_loan["id"]] == 75
            assert fines[grace_loan["id"]] == 0


class TestUnpaidFinesBlockNewLoans:
    def test_member_with_500_unpaid_cents_is_refused_then_allowed_after_paying(
        self, client, monkeypatch
    ):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14).json()
        today[0] = datetime.date(2026, 2, 13)
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert (
            client.get(f"/members/{member['id']}").json()["unpaid_fines_cents"] == 500
        )
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member has unpaid fines"}
        loans = client.get("/loans", params={"member_id": member["id"]}).json()
        assert len(loans) == 1
        assert loans[0]["id"] == loan["id"]
        assert loans[0]["returned_on"] == "2026-02-13"
        assert client.get("/loans", params={"open": "true"}).json() == []
        response = client.post(f"/members/{member['id']}/fines/pay")
        assert response.status_code == 200
        assert response.json()["unpaid_fines_cents"] == 0
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201

    def test_member_under_500_unpaid_cents_can_still_borrow(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14).json()
        today[0] = datetime.date(2026, 2, 12)
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert (
            client.get(f"/members/{member['id']}").json()["unpaid_fines_cents"] == 475
        )
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 201

    def test_ready_hold_with_500_unpaid_cents_is_refused_hold_stays_ready(
        self, client, monkeypatch
    ):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client, copies=1)
        member = add_member(client)
        loan = create_loan(client, book["id"], member["id"], days=14).json()
        assert client.post(
            f"/books/{book['id']}/holds", json={"member_id": member["id"]}
        ).status_code == 201
        today[0] = datetime.date(2026, 2, 13)
        assert client.post(f"/loans/{loan['id']}/return").status_code == 200
        assert (
            client.get(f"/members/{member['id']}").json()["unpaid_fines_cents"] == 500
        )
        assert client.get(f"/books/{book['id']}/holds").json()[0]["state"] == "ready"
        response = create_loan(client, book["id"], member["id"])
        assert response.status_code == 409
        assert response.json() == {"detail": "member has unpaid fines"}
        assert client.get("/loans", params={"open": "true"}).json() == []
        loans = client.get("/loans", params={"member_id": member["id"]}).json()
        assert len(loans) == 1
        assert loans[0]["id"] == loan["id"]
        assert loans[0]["returned_on"] == "2026-02-13"
        assert client.get(f"/books/{book['id']}/holds").json()[0]["state"] == "ready"


class TestPayFines:
    def test_unknown_member_is_404(self, client):
        response = client.post("/members/999/fines/pay")
        assert response.status_code == 404
        assert response.json() == {"detail": "member not found"}

    def test_member_without_fines_is_200_with_zero(self, client):
        member = add_member(client)
        response = client.post(f"/members/{member['id']}/fines/pay")
        assert response.status_code == 200
        assert response.json() == {
            "id": member["id"],
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "unpaid_fines_cents": 0,
        }

    def test_pay_marks_all_fines_paid(self, client, monkeypatch):
        today = [datetime.date(2026, 1, 10)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client, copies=2)
        member = add_member(client)
        first = create_loan(client, book["id"], member["id"], days=14).json()
        today[0] = datetime.date(2026, 1, 27)
        assert client.post(f"/loans/{first['id']}/return").status_code == 200
        second = create_loan(client, book["id"], member["id"], days=14).json()
        today[0] = datetime.date(2026, 2, 12)
        assert client.post(f"/loans/{second['id']}/return").status_code == 200
        member = client.get(f"/members/{member['id']}").json()
        assert member["unpaid_fines_cents"] == 125
        response = client.post(f"/members/{member['id']}/fines/pay")
        assert response.status_code == 200
        assert response.json() == {
            "id": member["id"],
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "unpaid_fines_cents": 0,
        }
        member = client.get(f"/members/{member['id']}").json()
        assert member["unpaid_fines_cents"] == 0

    def test_member_deleted_during_payment_is_404_not_500(self, client, monkeypatch):
        from reading_list import db

        member = add_member(client)
        original_pay = db.pay_fines_for_member

        def pay_and_delete(conn, member_id):
            original_pay(conn, member_id)
            db.delete_member(conn, member_id)

        monkeypatch.setattr(db, "pay_fines_for_member", pay_and_delete)
        response = client.post(f"/members/{member['id']}/fines/pay")
        assert response.status_code == 404
        assert response.json() == {"detail": "member not found"}


class TestMigration:
    def test_connect_migrates_loans_table_with_renewals(self, tmp_path):
        from reading_list import db

        path = str(tmp_path / "library.db")
        raw = sqlite3.connect(path)
        try:
            raw.execute(
                "CREATE TABLE loans ("
                " id INTEGER PRIMARY KEY,"
                " book_id INTEGER NOT NULL REFERENCES books(id),"
                " member_id INTEGER NOT NULL REFERENCES members(id),"
                " loaned_on TEXT NOT NULL,"
                " due_on TEXT NOT NULL,"
                " returned_on TEXT,"
                " renewals INTEGER NOT NULL DEFAULT 0)"
            )
            raw.execute(
                "INSERT INTO loans "
                "(book_id, member_id, loaned_on, due_on, returned_on, renewals) "
                "VALUES (1, 1, '2026-01-01', '2026-01-15', '2026-01-20', 0)"
            )
            raw.commit()
        finally:
            raw.close()

        conn = db.connect(path)
        try:
            loan = conn.execute("SELECT * FROM loans WHERE id = 1").fetchone()
            assert loan["returned_on"] == "2026-01-20"
            assert loan["fine_cents"] is None
            assert loan["fine_paid"] == 0
        finally:
            conn.close()

    def test_connect_migrates_older_loans_table_without_renewals(self, tmp_path):
        from reading_list import db

        path = str(tmp_path / "library.db")
        raw = sqlite3.connect(path)
        try:
            raw.execute(
                "CREATE TABLE loans ("
                " id INTEGER PRIMARY KEY,"
                " book_id INTEGER NOT NULL REFERENCES books(id),"
                " member_id INTEGER NOT NULL REFERENCES members(id),"
                " loaned_on TEXT NOT NULL,"
                " due_on TEXT NOT NULL,"
                " returned_on TEXT)"
            )
            raw.execute(
                "INSERT INTO loans (book_id, member_id, loaned_on, due_on, returned_on) "
                "VALUES (1, 1, '2026-01-01', '2026-01-15', NULL)"
            )
            raw.commit()
        finally:
            raw.close()

        conn = db.connect(path)
        try:
            loan = conn.execute("SELECT * FROM loans WHERE id = 1").fetchone()
            assert loan["renewals"] == 0
            assert loan["fine_cents"] is None
            assert loan["fine_paid"] == 0
        finally:
            conn.close()
