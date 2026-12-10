import pytest
from fastapi.testclient import TestClient

from reading_list import db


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


class TestSearchByQ:
    def test_q_matches_title_in_another_case(self, client):
        dune = add_book(client, title="Dune", author="Frank Herbert")
        add_book(client, title="Neuromancer", author="William Gibson")
        response = client.get("/books", params={"q": "dunE"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [dune["id"]]
        assert response.headers["x-total-count"] == "1"

    def test_q_matches_author_in_another_case(self, client):
        dune = add_book(client, title="Dune", author="Frank Herbert")
        add_book(client, title="Other", author="Anne Herbert")
        response = client.get("/books", params={"q": "FRANK hERBERT"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [dune["id"]]
        assert response.headers["x-total-count"] == "1"

    def test_q_finds_title_with_non_ascii_case(self, client):
        target = add_book(client, title="Über", author="A")
        add_book(client, title="Ueber", author="A")
        response = client.get("/books", params={"q": "über"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [target["id"]]
        assert response.headers["x-total-count"] == "1"

    def test_author_filter_finds_non_ascii_case(self, client):
        target = add_book(client, title="Dune", author="Jürgen")
        add_book(client, title="Other", author="Jurgen")
        response = client.get("/books", params={"author": "jürgen"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [target["id"]]
        response = client.get("/books", params={"author": "JÜRGEN"})
        assert [book["id"] for book in response.json()] == [target["id"]]

    def test_backslash_in_q_is_literal_not_escape(self, client):
        backslash = add_book(client, title="back\\slash", author="A")
        plain = add_book(client, title="backslash", author="A")
        response = client.get("/books", params={"q": "k\\s"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [backslash["id"]]
        response = client.get("/books", params={"q": "backslash"})
        assert [book["id"] for book in response.json()] == [plain["id"]]

    def test_q_is_trimmed_before_matching(self, client):
        dune = add_book(client, title="Dune", author="Frank Herbert")
        add_book(client, title="Neuromancer", author="William Gibson")
        response = client.get("/books", params={"q": "   dune   "})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [dune["id"]]

    def test_q_with_percent_and_underscore_matches_literally(self, client):
        target = add_book(client, title="100%_Guide", author="A")
        add_book(client, title="100x_Guide", author="A")
        add_book(client, title="100%AGuide", author="A")

        response = client.get("/books", params={"q": "100%_Guide"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [target["id"]]
        assert response.headers["x-total-count"] == "1"

    def test_percent_in_q_is_not_a_wildcard(self, client):
        add_book(client, title="100x_Guide", author="A")
        response = client.get("/books", params={"q": "100%_Guide"})
        assert response.status_code == 200
        assert response.json() == []
        assert response.headers["x-total-count"] == "0"

    def test_underscore_in_q_is_not_a_wildcard(self, client):
        add_book(client, title="100%AGuide", author="A")
        response = client.get("/books", params={"q": "100%_Guide"})
        assert response.status_code == 200
        assert response.json() == []
        assert response.headers["x-total-count"] == "0"

    def test_blank_q_answers_every_book(self, client):
        for index in range(5):
            add_book(client, title=f"Book {index:03d}", author="A")
        response = client.get("/books", params={"q": ""})
        assert response.status_code == 200
        assert len(response.json()) == 5
        assert response.headers["x-total-count"] == "5"

    def test_whitespace_only_q_answers_every_book(self, client):
        for index in range(5):
            add_book(client, title=f"Book {index:03d}", author="A")
        response = client.get("/books", params={"q": "   "})
        assert response.status_code == 200
        assert len(response.json()) == 5
        assert response.headers["x-total-count"] == "5"

    def test_q_combines_with_author_filter(self, client):
        kept = add_book(client, title="Dune", author="Frank Herbert")
        add_book(client, title="Dune Messiah", author="Brian Herbert")
        response = client.get(
            "/books", params={"q": "dune", "author": "frank herbert"}
        )
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [kept["id"]]
        assert response.headers["x-total-count"] == "1"

    def test_total_count_zero_when_nothing_matches(self, client):
        add_book(client, title="Dune", author="Frank Herbert")
        response = client.get("/books", params={"q": "nope"})
        assert response.status_code == 200
        assert response.json() == []
        assert response.headers["x-total-count"] == "0"


class TestSearchPaging:
    def test_three_pages_of_a_five_book_list(self, client):
        for index in range(5):
            add_book(client, title=f"Book {index:03d}", author="A")
        expected_pages = [
            ["Book 000", "Book 001"],
            ["Book 002", "Book 003"],
            ["Book 004"],
        ]
        for offset, expected in enumerate(expected_pages):
            response = client.get("/books", params={"limit": 2, "offset": offset * 2})
            assert response.status_code == 200
            assert [book["title"] for book in response.json()] == expected
            assert response.headers["x-total-count"] == "5"


class TestSearchValidation:
    def test_limit_zero_is_422(self, client):
        response = client.get("/books", params={"limit": 0})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_limit_101_is_422(self, client):
        response = client.get("/books", params={"limit": 101})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_offset_minus_one_is_422(self, client):
        response = client.get("/books", params={"offset": -1})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_limit_is_422(self, client):
        response = client.get("/books", params={"limit": "abc"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestResponseShape:
    def test_items_keep_all_fields(self, client):
        created = add_book(client, isbn="9780441172719", copies=2)
        response = client.get("/books", params={"q": "dune"})
        assert response.status_code == 200
        assert response.json() == [
            {
                "id": created["id"],
                "title": "Dune",
                "author": "Frank Herbert",
                "isbn": "9780441172719",
                "copies": 2,
                "available": 2,
                "rating": None,
                "ratings": 0,
            }
        ]

    def test_total_count_present_on_plain_list(self, client):
        add_book(client, title="Dune", author="Frank Herbert")
        add_book(client, title="Neuromancer", author="William Gibson")
        response = client.get("/books")
        assert response.status_code == 200
        assert isinstance(response.json(), list)
        assert response.headers["x-total-count"] == "2"


class TestBookListQueryBudget:
    def test_page_of_twenty_books_runs_at_most_six_statements(self, client, monkeypatch):
        books = [add_book(client, title=f"Book {index:03d}", author="A") for index in range(20)]
        per_book = [
            client.get(f"/books/{book['id']}").json() for book in books
        ]

        statements = []
        real_connect = db.connect

        def traced_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        monkeypatch.setattr(db, "connect", traced_connect)
        response = client.get("/books", params={"limit": 20})
        assert response.status_code == 200
        assert len(statements) <= 6
        assert response.json() == per_book
