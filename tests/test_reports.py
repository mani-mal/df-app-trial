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


def build_overdue_scenario(client, monkeypatch):
    # At report time (2026-01-20):
    #   loan 1: due 2026-01-16 -> 4 days overdue
    #   loan 2: due 2026-01-15 -> 5 days overdue
    #   loan 3: due 2026-01-16 -> 4 days overdue
    #   loan 4: due 2026-01-11 -> 9 days overdue
    #   loan 5: due 2026-01-24 -> not overdue
    #   loan 6: returned -> excluded
    today = [datetime.date(2026, 1, 2)]
    monkeypatch.setattr(clock, "today", lambda: today[0])
    book = add_book(client, copies=6)
    members = [
        add_member(client, name=f"M{i}", email=f"m{i}@example.com") for i in range(5)
    ]
    loan_1 = create_loan(client, book["id"], members[0]["id"], days=14).json()
    today[0] = datetime.date(2026, 1, 1)
    loan_2 = create_loan(client, book["id"], members[1]["id"], days=14).json()
    today[0] = datetime.date(2026, 1, 2)
    loan_3 = create_loan(client, book["id"], members[2]["id"], days=14).json()
    today[0] = datetime.date(2026, 1, 1)
    loan_4 = create_loan(client, book["id"], members[3]["id"], days=10).json()
    today[0] = datetime.date(2026, 1, 10)
    create_loan(client, book["id"], members[4]["id"], days=14)
    loan_6 = create_loan(client, book["id"], members[0]["id"], days=14).json()
    today[0] = datetime.date(2026, 1, 12)
    assert client.post(f"/loans/{loan_6['id']}/return").status_code == 200
    today[0] = datetime.date(2026, 1, 20)
    return book, members, [loan_1, loan_2, loan_3, loan_4]


class TestOverdueReportJson:
    def test_orders_by_days_overdue_desc_then_loan_id(self, client, monkeypatch):
        build_overdue_scenario(client, monkeypatch)
        response = client.get("/reports/overdue")
        assert response.status_code == 200
        assert response.json() == [
            {
                "loan_id": 4,
                "book_id": 1,
                "title": "Dune",
                "member_id": 4,
                "name": "M3",
                "email": "m3@example.com",
                "due_on": "2026-01-11",
                "days_overdue": 9,
            },
            {
                "loan_id": 2,
                "book_id": 1,
                "title": "Dune",
                "member_id": 2,
                "name": "M1",
                "email": "m1@example.com",
                "due_on": "2026-01-15",
                "days_overdue": 5,
            },
            {
                "loan_id": 1,
                "book_id": 1,
                "title": "Dune",
                "member_id": 1,
                "name": "M0",
                "email": "m0@example.com",
                "due_on": "2026-01-16",
                "days_overdue": 4,
            },
            {
                "loan_id": 3,
                "book_id": 1,
                "title": "Dune",
                "member_id": 3,
                "name": "M2",
                "email": "m2@example.com",
                "due_on": "2026-01-16",
                "days_overdue": 4,
            },
        ]

    def test_min_days_keeps_loans_at_least_n_days_overdue(self, client, monkeypatch):
        build_overdue_scenario(client, monkeypatch)
        response = client.get("/reports/overdue", params={"min_days": 5})
        assert response.status_code == 200
        assert [entry["loan_id"] for entry in response.json()] == [4, 2]
        response = client.get("/reports/overdue", params={"min_days": 4})
        assert [entry["loan_id"] for entry in response.json()] == [4, 2, 1, 3]
        response = client.get("/reports/overdue", params={"min_days": 10})
        assert response.json() == []

    @pytest.mark.parametrize("min_days", [0, -1, "abc"])
    def test_invalid_min_days_is_422(self, client, monkeypatch, min_days):
        build_overdue_scenario(client, monkeypatch)
        response = client.get("/reports/overdue", params={"min_days": min_days})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_report_is_empty_list(self, client):
        response = client.get("/reports/overdue")
        assert response.status_code == 200
        assert response.json() == []

    @pytest.mark.parametrize("format", ["xml", "CSV"])
    def test_invalid_format_is_422(self, client, format):
        response = client.get("/reports/overdue", params={"format": format})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestOverdueReportCsv:
    def test_csv_quotes_title_with_comma_and_quote(self, client, monkeypatch):
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 1))
        book = add_book(client, title='Smile, "Joy" Life')
        member = add_member(client)
        create_loan(client, book["id"], member["id"], days=14)
        monkeypatch.setattr(clock, "today", lambda: datetime.date(2026, 1, 20))
        response = client.get("/reports/overdue", params={"format": "csv"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        lines = response.text.splitlines()
        assert lines[0] == "loan_id,book_id,title,member_id,name,email,due_on,days_overdue"
        assert lines[1] == '1,1,"Smile, ""Joy"" Life",1,Ada Lovelace,ada@example.com,2026-01-15,5'
        rows = list(csv.reader(io.StringIO(response.text)))
        assert rows[1] == [
            "1",
            "1",
            'Smile, "Joy" Life',
            "1",
            "Ada Lovelace",
            "ada@example.com",
            "2026-01-15",
            "5",
        ]

    def test_csv_rows_match_json_report(self, client, monkeypatch):
        book, members, loans = build_overdue_scenario(client, monkeypatch)
        response = client.get("/reports/overdue", params={"format": "csv"})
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
            "days_overdue",
        ]
        assert [row[0] for row in rows[1:]] == ["4", "2", "1", "3"]
        assert rows[1] == [
            "4",
            str(book["id"]),
            "Dune",
            str(members[3]["id"]),
            "M3",
            "m3@example.com",
            "2026-01-11",
            "9",
        ]

    def test_empty_report_csv_is_header_only(self, client):
        response = client.get("/reports/overdue", params={"format": "csv"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert response.text == "loan_id,book_id,title,member_id,name,email,due_on,days_overdue\r\n"
