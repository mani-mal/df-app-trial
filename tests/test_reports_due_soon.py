import csv
import datetime
import io

import pytest
from fastapi.testclient import TestClient

from reading_list import clock


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def add_book(client, title="Dune", author="Frank Herbert", copies=5):
    response = client.post(
        "/books", json={"title": title, "author": author, "copies": copies}
    )
    assert response.status_code == 201
    return response.json()


def add_member(client, name, email):
    response = client.post("/members", json={"name": name, "email": email})
    assert response.status_code == 201
    return response.json()


def create_loan(client, book_id, member_id, days):
    response = client.post(
        "/loans", json={"book_id": book_id, "member_id": member_id, "days": days}
    )
    assert response.status_code == 201
    return response.json()


def build_due_soon_scenario(client, monkeypatch):
    # At report time (2026-01-20), default window today..today+3:
    #   loan 1: due 2026-01-20 -> due today, days_left 0
    #   loan 2: due 2026-01-23 -> at the window edge, days_left 3
    #   loan 3: due 2026-01-24 -> a day past the window
    #   loan 4: due 2026-01-18 -> overdue
    #   loan 5: due 2026-01-21 -> returned
    today = [datetime.date(2025, 12, 29)]
    monkeypatch.setattr(clock, "today", lambda: today[0])
    book = add_book(client, copies=5)
    members = [
        add_member(client, name=f"M{i}", email=f"m{i}@example.com") for i in range(5)
    ]
    loan_1 = create_loan(client, book["id"], members[0]["id"], days=22)
    today[0] = datetime.date(2025, 12, 30)
    loan_2 = create_loan(client, book["id"], members[1]["id"], days=24)
    today[0] = datetime.date(2026, 1, 1)
    loan_3 = create_loan(client, book["id"], members[2]["id"], days=23)
    today[0] = datetime.date(2025, 12, 31)
    loan_4 = create_loan(client, book["id"], members[3]["id"], days=18)
    loan_5 = create_loan(client, book["id"], members[4]["id"], days=21)
    today[0] = datetime.date(2026, 1, 15)
    assert client.post(f"/loans/{loan_5['id']}/return").status_code == 200
    today[0] = datetime.date(2026, 1, 20)
    return book, members, {
        "due_today": loan_1,
        "edge": loan_2,
        "past_window": loan_3,
        "overdue": loan_4,
        "returned": loan_5,
    }


class TestDueSoonReportJson:
    def test_default_window_lists_due_today_and_window_edge(self, client, monkeypatch):
        build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon")
        assert response.status_code == 200
        assert response.json() == [
            {
                "loan_id": 1,
                "book_id": 1,
                "title": "Dune",
                "member_id": 1,
                "name": "M0",
                "email": "m0@example.com",
                "due_on": "2026-01-20",
                "days_left": 0,
            },
            {
                "loan_id": 2,
                "book_id": 1,
                "title": "Dune",
                "member_id": 2,
                "name": "M1",
                "email": "m1@example.com",
                "due_on": "2026-01-23",
                "days_left": 3,
            },
        ]

    def test_window_includes_today_plus_days_and_excludes_a_day_later(
        self, client, monkeypatch
    ):
        build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon", params={"days": 3})
        assert [entry["loan_id"] for entry in response.json()] == [1, 2]
        response = client.get("/reports/due-soon", params={"days": 4})
        assert [entry["loan_id"] for entry in response.json()] == [1, 2, 3]
        response = client.get("/reports/due-soon", params={"days": 2})
        assert [entry["loan_id"] for entry in response.json()] == [1]

    def test_days_zero_lists_only_loans_due_today(self, client, monkeypatch):
        build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon", params={"days": 0})
        assert response.status_code == 200
        assert response.json() == [
            {
                "loan_id": 1,
                "book_id": 1,
                "title": "Dune",
                "member_id": 1,
                "name": "M0",
                "email": "m0@example.com",
                "due_on": "2026-01-20",
                "days_left": 0,
            }
        ]

    def test_overdue_and_returned_loans_are_excluded(self, client, monkeypatch):
        _, _, loans = build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon")
        listed = {entry["loan_id"] for entry in response.json()}
        assert listed == {1, 2}
        assert loans["overdue"]["id"] not in listed
        assert loans["past_window"]["id"] not in listed
        assert loans["returned"]["id"] not in listed

    def test_orders_by_due_on_then_loan_id(self, client, monkeypatch):
        today = [datetime.date(2026, 2, 1)]
        monkeypatch.setattr(clock, "today", lambda: today[0])
        book = add_book(client, copies=3)
        members = [
            add_member(client, name=f"O{i}", email=f"o{i}@example.com") for i in range(3)
        ]
        # loan 1: due 2026-02-12, loan 2: due 2026-02-11, loan 3: due 2026-02-12
        create_loan(client, book["id"], members[0]["id"], days=11)
        today[0] = datetime.date(2026, 2, 2)
        create_loan(client, book["id"], members[1]["id"], days=9)
        today[0] = datetime.date(2026, 2, 5)
        create_loan(client, book["id"], members[2]["id"], days=7)
        today[0] = datetime.date(2026, 2, 10)
        response = client.get("/reports/due-soon", params={"days": 5})
        assert response.status_code == 200
        assert [entry["loan_id"] for entry in response.json()] == [2, 1, 3]
        assert [entry["days_left"] for entry in response.json()] == [1, 2, 2]

    @pytest.mark.parametrize("days", ["-1", "31", "abc"])
    def test_invalid_days_is_422(self, client, monkeypatch, days):
        build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon", params={"days": days})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_report_is_empty_list(self, client):
        response = client.get("/reports/due-soon")
        assert response.status_code == 200
        assert response.json() == []

    @pytest.mark.parametrize("format", ["xml", "CSV"])
    def test_invalid_format_is_422(self, client, format):
        response = client.get("/reports/due-soon", params={"format": format})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestDueSoonReportCsv:
    def test_csv_header_and_row_match_json_entry(self, client, monkeypatch):
        build_due_soon_scenario(client, monkeypatch)
        response = client.get("/reports/due-soon", params={"format": "csv"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(response.text)))
        assert rows[0] == [
            "loan_id",
            "book_id",
            "title",
            "member_id",
            "name",
            "email",
            "due_on",
            "days_left",
        ]
        assert [row[0] for row in rows[1:]] == ["1", "2"]
        assert rows[1] == ["1", "1", "Dune", "1", "M0", "m0@example.com", "2026-01-20", "0"]

    def test_empty_report_csv_is_header_only(self, client):
        response = client.get("/reports/due-soon", params={"format": "csv"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert response.text == "loan_id,book_id,title,member_id,name,email,due_on,days_left\r\n"

    def test_csv_quotes_title_and_name_with_comma_and_quote(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 13))
        book = add_book(client, title='Smile, "Joy" Life', copies=2)
        member = add_member(client, name='Ada, "Ada"', email="ada@example.com")
        create_loan(client, book["id"], member["id"], days=7)
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 20))
        response = client.get("/reports/due-soon", params={"format": "csv"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        lines = response.text.splitlines()
        assert lines[0] == "loan_id,book_id,title,member_id,name,email,due_on,days_left"
        assert lines[1] == '1,1,"Smile, ""Joy"" Life",1,"Ada, ""Ada""",ada@example.com,2026-01-20,0'
        rows = list(csv.reader(io.StringIO(response.text)))
        assert rows[1] == [
            "1",
            "1",
            'Smile, "Joy" Life',
            "1",
            'Ada, "Ada"',
            "ada@example.com",
            "2026-01-20",
            "0",
        ]
