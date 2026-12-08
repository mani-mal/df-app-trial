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


def test_whole_flow(client, monkeypatch):
    today = [datetime.date(2026, 1, 10)]
    monkeypatch.setattr(clock, "today", lambda: today[0])

    dune = client.post(
        "/books", json={"title": "Dune", "author": "Frank Herbert", "copies": 2}
    )
    assert dune.status_code == 201
    neuromancer = client.post(
        "/books", json={"title": "Neuromancer", "author": "William Gibson"}
    )
    assert neuromancer.status_code == 201
    dune_id = dune.json()["id"]
    neuromancer_id = neuromancer.json()["id"]

    member = client.post(
        "/members", json={"name": "Ada Lovelace", "email": "ada@example.com"}
    )
    assert member.status_code == 201
    member_id = member.json()["id"]

    loan = client.post(
        "/loans", json={"book_id": dune_id, "member_id": member_id, "days": 5}
    )
    assert loan.status_code == 201
    loan = loan.json()
    assert loan == {
        "id": 1,
        "book_id": dune_id,
        "member_id": member_id,
        "loaned_on": "2026-01-10",
        "due_on": "2026-01-15",
        "returned_on": None,
        "renewals": 0,
    }

    books = client.get("/books").json()
    assert [book["title"] for book in books] == ["Dune", "Neuromancer"]
    assert [book["available"] for book in books] == [1, 1]
    loans = client.get("/loans").json()
    assert [item["id"] for item in loans] == [1]
    assert client.get("/loans", params={"member_id": member_id, "open": "true"}).json() == [loan]

    today[0] = datetime.date(2026, 1, 20)

    report = client.get("/reports/overdue")
    assert report.status_code == 200
    assert report.json() == [
        {
            "loan_id": 1,
            "book_id": dune_id,
            "title": "Dune",
            "member_id": member_id,
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "due_on": "2026-01-15",
            "days_overdue": 5,
        }
    ]

    csv_response = client.get("/reports/overdue", params={"format": "csv"})
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(csv_response.text)))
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
    assert rows[1] == [
        "1",
        str(dune_id),
        "Dune",
        str(member_id),
        "Ada Lovelace",
        "ada@example.com",
        "2026-01-15",
        "5",
    ]

    returned = client.post(f"/loans/{loan['id']}/return")
    assert returned.status_code == 200
    assert returned.json()["returned_on"] == "2026-01-20"

    assert client.get("/reports/overdue").json() == []
    assert client.get("/books").json()[0]["available"] == 2
