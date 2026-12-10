import pytest
from fastapi.testclient import TestClient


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


class TestCreateBook:
    def test_creates_book_and_returns_201_with_all_fields(self, client):
        response = client.post("/books", json={"title": "Dune", "author": "Frank Herbert"})
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": None,
            "copies": 1,
        }

    def test_accepts_isbn_and_copies(self, client):
        response = client.post(
            "/books",
            json={"title": "Neuromancer", "author": "William Gibson",
                  "isbn": "9780441569595", "copies": 3},
        )
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "title": "Neuromancer",
            "author": "William Gibson",
            "isbn": "9780441569595",
            "copies": 3,
        }

    def test_strips_title_and_author(self, client):
        response = client.post("/books", json={"title": "  Dune  ", "author": "  Frank Herbert  "})
        assert response.status_code == 201
        assert response.json()["title"] == "Dune"
        assert response.json()["author"] == "Frank Herbert"

    def test_missing_title_is_422(self, client):
        response = client.post("/books", json={"author": "Frank Herbert"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_missing_author_is_422(self, client):
        response = client.post("/books", json={"title": "Dune"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_body_is_422(self, client):
        response = client.post("/books", json={})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_blank_title_is_422_with_message(self, client):
        response = client.post("/books", json={"title": "   ", "author": "Frank Herbert"})
        assert response.status_code == 422
        assert response.json() == {"detail": "title must not be blank"}

    def test_blank_author_is_422_with_message(self, client):
        response = client.post("/books", json={"title": "Dune", "author": "  "})
        assert response.status_code == 422
        assert response.json() == {"detail": "author must not be blank"}

    @pytest.mark.parametrize("bad_copies", [0, -1, "3", 1.5, 3.0, True])
    def test_invalid_copies_is_422(self, client, bad_copies):
        response = client.post(
            "/books",
            json={"title": "Dune", "author": "Frank Herbert", "copies": bad_copies},
        )
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_copies_is_422_naming_copies(self, client):
        response = client.post(
            "/books",
            json={"title": "Dune", "author": "Frank Herbert", "copies": 1.5},
        )
        assert response.status_code == 422
        assert "copies" in response.json()["detail"]

    def test_non_string_title_is_422(self, client):
        response = client.post("/books", json={"title": 42, "author": "Frank Herbert"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_string_isbn_is_accepted(self, client):
        response = client.post("/books", json={"title": "Dune", "author": "Frank Herbert",
                                               "isbn": "9780441172719"})
        assert response.status_code == 201
        assert response.json()["isbn"] == "9780441172719"

    def test_blank_isbn_is_normalized_to_null(self, client):
        response = client.post("/books", json={"title": "Dune", "author": "Frank Herbert",
                                               "isbn": "   "})
        assert response.status_code == 201
        assert response.json()["isbn"] is None

    def test_duplicate_isbn_is_409_with_message(self, client):
        add_book(client, isbn="9780441172719")
        response = client.post("/books", json={"title": "Other", "author": "Someone",
                                               "isbn": "9780441172719"})
        assert response.status_code == 409
        assert response.json() == {"detail": "isbn already exists"}
        assert [book["title"] for book in client.get("/books").json()] == ["Dune"]

    def test_books_without_isbn_do_not_conflict(self, client):
        first = add_book(client, title="One")
        second = add_book(client, title="Two")
        assert first["id"] != second["id"]
        assert [book["id"] for book in client.get("/books").json()] == [first["id"], second["id"]]


class TestListBooks:
    def test_empty_list(self, client):
        response = client.get("/books")
        assert response.status_code == 200
        assert response.json() == []

    def test_returns_books_ordered_by_title_then_id(self, client):
        zeta = add_book(client, title="Zeta", author="A")
        alpha_a = add_book(client, title="Alpha", author="A", isbn="111")
        alpha_b = add_book(client, title="Alpha", author="B", isbn="222")
        response = client.get("/books")
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [
            alpha_a["id"], alpha_b["id"], zeta["id"],
        ]

    def test_books_have_all_fields(self, client):
        created = add_book(client, isbn="9780441172719", copies=2)
        response = client.get("/books")
        assert response.json() == [{
            "id": created["id"],
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "9780441172719",
            "copies": 2,
            "available": 2,
            "rating": None,
            "ratings": 0,
        }]

    def test_author_filter_case_insensitive_exact_match(self, client):
        dune = add_book(client, title="Dune", author="Frank Herbert")
        other = add_book(client, title="Other", author="frank herbert")
        similar = add_book(client, title="Similar", author="Frank Herbert Jr")

        response = client.get("/books", params={"author": "frank herbert"})
        assert response.status_code == 200
        assert [book["id"] for book in response.json()] == [dune["id"], other["id"]]

        response = client.get("/books", params={"author": "FRANK HERBERT"})
        assert [book["id"] for book in response.json()] == [dune["id"], other["id"]]

        response = client.get("/books", params={"author": "Frank Herbert Jr"})
        assert [book["id"] for book in response.json()] == [similar["id"]]

    def test_author_filter_with_no_match_is_empty(self, client):
        add_book(client, title="Dune", author="Frank Herbert")
        response = client.get("/books", params={"author": "No one"})
        assert response.status_code == 200
        assert response.json() == []


class TestListBooksPagination:
    def test_default_limit_is_fifty(self, client):
        for index in range(53):
            add_book(client, title=f"Book {index:03d}", author="A")
        response = client.get("/books")
        assert response.status_code == 200
        assert len(response.json()) == 50
        assert response.json()[0]["title"] == "Book 000"

    def test_limit_returns_at_most_limit_books(self, client):
        for index in range(5):
            add_book(client, title=f"Book {index:03d}", author="A")
        response = client.get("/books", params={"limit": 2})
        assert response.status_code == 200
        assert [book["title"] for book in response.json()] == ["Book 000", "Book 001"]

    def test_limit_boundary_values_one_and_hundred(self, client):
        for index in range(3):
            add_book(client, title=f"Book {index:03d}", author="A")
        assert len(client.get("/books", params={"limit": 1}).json()) == 1
        assert len(client.get("/books", params={"limit": 100}).json()) == 3

    def test_limit_of_one_with_offset_walks_every_book(self, client):
        ids = [add_book(client, title=f"Book {index:03d}")["id"] for index in range(3)]
        for offset, expected_id in enumerate(ids):
            response = client.get("/books", params={"limit": 1, "offset": offset})
            assert response.status_code == 200
            assert [book["id"] for book in response.json()] == [expected_id]

    def test_offset_beyond_the_list_is_empty(self, client):
        add_book(client)
        response = client.get("/books", params={"offset": 1})
        assert response.status_code == 200
        assert response.json() == []

    def test_offset_zero_is_explicit_start(self, client):
        for index in range(3):
            add_book(client, title=f"Book {index:03d}", author="A")
        response = client.get("/books", params={"limit": 2, "offset": 0})
        assert [book["title"] for book in response.json()] == ["Book 000", "Book 001"]

    def test_pagination_combines_with_author_filter(self, client):
        kept_a = add_book(client, title="Keep A", author="Frank Herbert")
        kept_b = add_book(client, title="Keep B", author="Frank Herbert")
        add_book(client, title="Skip", author="Other")
        response = client.get("/books", params={"author": "frank herbert", "limit": 1})
        assert [book["id"] for book in response.json()] == [kept_a["id"]]
        response = client.get("/books", params={"author": "FRANK HERBERT", "offset": 1})
        assert [book["id"] for book in response.json()] == [kept_b["id"]]

    @pytest.mark.parametrize("bad_limit", [0, 101, -1, 2.5, "abc"])
    def test_limit_out_of_range_is_422(self, client, bad_limit):
        response = client.get("/books", params={"limit": bad_limit})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    @pytest.mark.parametrize("bad_offset", [-1, 1.5, "abc"])
    def test_offset_out_of_range_is_422(self, client, bad_offset):
        response = client.get("/books", params={"offset": bad_offset})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_limit_zero_is_422(self, client):
        response = client.get("/books", params={"limit": 0})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_negative_offset_is_422(self, client):
        response = client.get("/books", params={"offset": -1})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestGetBook:
    def test_returns_existing_book(self, client):
        created = add_book(client, isbn="9780441172719", copies=2)
        response = client.get(f"/books/{created['id']}")
        assert response.status_code == 200
        assert response.json() == {
            "id": created["id"],
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "9780441172719",
            "copies": 2,
            "available": 2,
            "rating": None,
            "ratings": 0,
        }

    def test_unknown_id_is_404(self, client):
        response = client.get("/books/999")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.get("/books/abc")
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestPatchBook:
    def test_update_title(self, client):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={"title": "Dune Messiah"})
        assert response.status_code == 200
        assert response.json() == {
            "id": book["id"],
            "title": "Dune Messiah",
            "author": "Frank Herbert",
            "isbn": None,
            "copies": 1,
            "available": 1,
            "rating": None,
            "ratings": 0,
        }

    def test_update_author_isbn_and_copies(self, client):
        book = add_book(client, isbn="111", copies=1)
        response = client.patch(
            f"/books/{book['id']}",
            json={"author": "Brian Herbert", "isbn": "222", "copies": 5},
        )
        assert response.status_code == 200
        assert response.json() == {
            "id": book["id"],
            "title": "Dune",
            "author": "Brian Herbert",
            "isbn": "222",
            "copies": 5,
            "available": 5,
            "rating": None,
            "ratings": 0,
        }

    def test_update_to_own_isbn_is_not_a_conflict(self, client):
        book = add_book(client, isbn="9780441172719")
        response = client.patch(f"/books/{book['id']}", json={"isbn": "9780441172719"})
        assert response.status_code == 200
        assert response.json()["isbn"] == "9780441172719"
        assert len(client.get("/books").json()) == 1

    def test_clear_isbn_by_sending_null(self, client):
        book = add_book(client, isbn="9780441172719")
        response = client.patch(f"/books/{book['id']}", json={"isbn": None})
        assert response.status_code == 200
        assert response.json()["isbn"] is None

    def test_isbn_of_another_book_is_409_with_message(self, client):
        add_book(client, title="First", author="A", isbn="9780441172719")
        second = add_book(client, title="Second", author="B")
        response = client.patch(f"/books/{second['id']}", json={"isbn": "9780441172719"})
        assert response.status_code == 409
        assert response.json() == {"detail": "isbn already exists"}
        assert client.get(f"/books/{second['id']}").json()["isbn"] is None
        assert len(client.get("/books").json()) == 2

    def test_blank_isbn_patch_is_normalized_to_null(self, client):
        book = add_book(client, isbn="9780441172719")
        response = client.patch(f"/books/{book['id']}", json={"isbn": "   "})
        assert response.status_code == 200
        assert response.json()["isbn"] is None
        assert client.get(f"/books/{book['id']}").json()["isbn"] is None

    def test_blank_isbn_patch_does_not_conflict_with_other_blank_isbn(self, client):
        add_book(client, title="First", author="A", isbn="9780441172719")
        second = add_book(client, title="Second", author="B")
        third = add_book(client, title="Third", author="C", isbn="978111222333")
        assert client.patch(f"/books/{second['id']}", json={"isbn": "   "}).status_code == 200
        response = client.patch(f"/books/{third['id']}", json={"isbn": "   "})
        assert response.status_code == 200
        assert response.json()["isbn"] is None
        assert client.get(f"/books/{second['id']}").json()["isbn"] is None
        assert client.get(f"/books/{third['id']}").json()["isbn"] is None

    def test_failed_blank_isbn_patch_keeps_original_isbn(self, client):
        add_book(client, title="First", author="A", isbn="9780441172719")
        second = add_book(client, title="Second", author="B")
        third = add_book(client, title="Third", author="C", isbn="978111222333")
        assert client.patch(f"/books/{second['id']}", json={"isbn": "   "}).status_code == 200
        response = client.patch(f"/books/{third['id']}", json={"title": "   "})
        assert response.status_code == 422
        assert response.json() == {"detail": "title must not be blank"}
        assert client.get(f"/books/{third['id']}").json() == {
            "id": third["id"],
            "title": "Third",
            "author": "C",
            "isbn": "978111222333",
            "copies": 1,
            "available": 1,
            "rating": None,
            "ratings": 0,
        }
        assert client.get(f"/books/{second['id']}").json()["isbn"] is None
        assert len(client.get("/books").json()) == 3

    def test_blank_title_is_422_with_message(self, client):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={"title": "   "})
        assert response.status_code == 422
        assert response.json() == {"detail": "title must not be blank"}

    def test_blank_author_is_422_with_message(self, client):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={"author": ""})
        assert response.status_code == 422
        assert response.json() == {"detail": "author must not be blank"}

    def test_invalid_copies_is_422(self, client):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={"copies": 0})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert client.get(f"/books/{book['id']}").json()["copies"] == 1

    @pytest.mark.parametrize("bad_copies", [-3, "4", 2.5, True])
    def test_non_positive_copies_is_422(self, client, bad_copies):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={"copies": bad_copies})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_unknown_id_is_404(self, client):
        response = client.patch("/books/999", json={"title": "Ghost"})
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.patch("/books/abc", json={"title": "Ghost"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_body_is_422(self, client):
        book = add_book(client)
        response = client.patch(f"/books/{book['id']}", json={})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_patch_returns_available_like_get(self, client):
        book = add_book(client, copies=3)
        member = add_member(client)
        assert (
            client.post(
                "/loans", json={"book_id": book["id"], "member_id": member["id"]}
            ).status_code
            == 201
        )
        response = client.patch(f"/books/{book['id']}", json={"title": "New"})
        assert response.status_code == 200
        assert response.json()["available"] == 2
        assert response.json() == client.get(f"/books/{book['id']}").json()

    def test_undecremented_book_survives_failed_patch(self, client):
        book = add_book(client, isbn="111", copies=1)
        response = client.patch(f"/books/{book['id']}", json={"title": "   "})
        assert response.status_code == 422
        assert client.get(f"/books/{book['id']}").json() == {
            "id": book["id"],
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "111",
            "copies": 1,
            "available": 1,
            "rating": None,
            "ratings": 0,
        }


class TestDeleteBook:
    def test_delete_returns_204_and_removes_book(self, client):
        book = add_book(client)
        response = client.delete(f"/books/{book['id']}")
        assert response.status_code == 204
        assert response.content == b""
        assert client.get(f"/books/{book['id']}").status_code == 404
        assert client.get("/books").json() == []

    def test_delete_unknown_id_is_404(self, client):
        response = client.delete("/books/999")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.delete("/books/abc")
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_deleted_id_can_be_reused(self, client):
        first = add_book(client)
        assert client.delete(f"/books/{first['id']}").status_code == 204
        second = add_book(client, title="Second")
        assert second["id"] == first["id"]
