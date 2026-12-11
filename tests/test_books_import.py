import pytest
from fastapi.testclient import TestClient

CSV_HEADERS = "title,author,isbn,copies\n"


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def import_csv(client, text):
    return client.post(
        "/books/import", content=text, headers={"Content-Type": "text/csv"}
    )


def add_book(client, title="Dune", author="Frank Herbert", isbn=None, copies=None):
    payload = {"title": title, "author": author}
    if isbn is not None:
        payload["isbn"] = isbn
    if copies is not None:
        payload["copies"] = copies
    response = client.post("/books", json=payload)
    assert response.status_code == 201
    return response.json()


class TestImportBooks:
    def test_imports_three_valid_rows_and_returns_their_ids(self, client):
        response = import_csv(
            client,
            CSV_HEADERS
            + "Dune,Frank Herbert,9780441172719,2\n"
            + "Neuromancer,William Gibson,9780441569595,\n"
            + "Hyperion,Dan Simmons,,\n",
        )
        assert response.status_code == 201
        body = response.json()
        assert body["imported"] == 3
        ids = body["ids"]
        assert len(ids) == 3
        assert ids == sorted(ids)
        assert [client.get(f"/books/{ids[0]}").json()["title"]] == ["Dune"]
        assert client.get(f"/books/{ids[0]}").json() == {
            "id": ids[0],
            "title": "Dune",
            "author": "Frank Herbert",
            "isbn": "9780441172719",
            "copies": 2,
            "available": 2,
            "rating": None,
            "ratings": 0,
        }
        assert client.get(f"/books/{ids[1]}").json() == {
            "id": ids[1],
            "title": "Neuromancer",
            "author": "William Gibson",
            "isbn": "9780441569595",
            "copies": 1,
            "available": 1,
            "rating": None,
            "ratings": 0,
        }
        assert client.get(f"/books/{ids[2]}").json() == {
            "id": ids[2],
            "title": "Hyperion",
            "author": "Dan Simmons",
            "isbn": None,
            "copies": 1,
            "available": 1,
            "rating": None,
            "ratings": 0,
        }

    def test_empty_copies_means_one(self, client):
        response = import_csv(client, CSV_HEADERS + "Dune,Frank Herbert,,\n")
        assert response.status_code == 201
        book = client.get(f"/books/{response.json()['ids'][0]}").json()
        assert book["copies"] == 1

    @pytest.mark.parametrize(
        "text",
        [
            "title,author,copies\nDune,Frank Herbert,2\n",
            "author,title,isbn,copies\nFrank Herbert,Dune,9780441172719,2\n",
            "title,author,isbn,copies,notes\nDune,Frank Herbert,9780441172719,2,\n",
            "",
        ],
    )
    def test_bad_header_is_422(self, client, text):
        add_book(client)
        response = import_csv(client, text)
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert client.get("/books").json() == [
            {"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": None,
             "copies": 1, "available": 1, "rating": None, "ratings": 0}
        ]

    def test_non_utf8_body_is_422(self, client):
        add_book(client)
        response = client.post(
            "/books/import",
            content=b"title,author,isbn,copies\nDune,\xff\xfe,9780441172719,2\n",
            headers={"Content-Type": "text/csv"},
        )
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert client.get("/books").json() != []

    def test_body_over_one_mib_is_422(self, client):
        add_book(client)
        filler = "T" * 1024 * 1024
        body = CSV_HEADERS + f"{filler},A,,\n"
        assert len(body) > 1024 * 1024
        response = client.post(
            "/books/import", content=body, headers={"Content-Type": "text/csv"}
        )
        assert response.status_code == 422
        assert response.json() == {"detail": "body must not exceed 1 MiB"}
        assert client.get("/books").json() != []

    def test_invalid_rows_are_listed_and_nothing_is_imported(self, client):
        add_book(client, isbn="9780441172719")
        response = import_csv(
            client,
            CSV_HEADERS
            + "   ,Frank Herbert,,\n"
            + "Neuromancer,William Gibson,9780441569595,0\n"
            + "Hyperion,Dan Simmons,,two\n"
            + "Dune Messiah,Frank Herbert,9780441172719,1\n",
        )
        assert response.status_code == 422
        assert response.json() == {
            "detail": "invalid rows",
            "errors": [
                {"row": 1, "detail": "title must not be blank"},
                {"row": 2, "detail": "copies must be from 1 to 1000000"},
                {"row": 3, "detail": "copies must be from 1 to 1000000"},
                {"row": 4, "detail": "isbn already exists"},
            ],
        }
        books = client.get("/books").json()
        assert [book["title"] for book in books] == ["Dune"]
        assert books[0]["isbn"] == "9780441172719"

    def test_two_rows_with_the_same_isbn_both_rejected(self, client):
        response = import_csv(
            client,
            CSV_HEADERS
            + "Dune,Frank Herbert,9780441172719,1\n"
            + "Dune Again,Someone Else,9780441172719,1\n",
        )
        assert response.status_code == 422
        assert response.json() == {
            "detail": "invalid rows",
            "errors": [
                {"row": 2, "detail": "isbn already exists"},
            ],
        }
        assert client.get("/books").json() == []

    def test_quoted_fields_with_commas_and_quotes_are_imported_exactly(self, client):
        response = import_csv(
            client,
            CSV_HEADERS
            + '"A ""Tragedy"", in Three Acts, Revisited","Smith, Jane",,2\n',
        )
        assert response.status_code == 201
        body = response.json()
        assert body["imported"] == 1
        book = client.get(f"/books/{body['ids'][0]}").json()
        assert book["title"] == 'A "Tragedy", in Three Acts, Revisited'
        assert book["author"] == "Smith, Jane"
        assert book["isbn"] is None
        assert book["copies"] == 2

    @pytest.mark.parametrize(
        "copies, detail",
        [
            ("99999999999999999999", "copies must be from 1 to 1000000"),
            ("1_0", "copies must be from 1 to 1000000"),
            ("+3", "copies must be from 1 to 1000000"),
            (" 3", "copies must be from 1 to 1000000"),
            ("\uFF15", "copies must be from 1 to 1000000"),  # full-width five
        ],
    )
    def test_bad_copies_values_are_row_errors_and_import_nothing(
        self, client, copies, detail
    ):
        add_book(client)
        response = import_csv(
            client, f"{CSV_HEADERS}Dune,Frank Herbert,,{copies}\n"
        )
        assert response.status_code == 422
        assert response.json() == {
            "detail": "invalid rows",
            "errors": [{"row": 1, "detail": detail}],
        }
        assert client.get("/books").json() == [
            {"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": None,
             "copies": 1, "available": 1, "rating": None, "ratings": 0}
        ]

    def test_copies_of_one_million_is_accepted(self, client):
        response = import_csv(
            client, CSV_HEADERS + "Dune,Frank Herbert,,1000000\n"
        )
        assert response.status_code == 201
        book = client.get(f"/books/{response.json()['ids'][0]}").json()
        assert book["copies"] == 1000000

    def test_copies_of_eight_digits_with_leading_zeros_is_imported_as_five(
        self, client
    ):
        response = import_csv(
            client, CSV_HEADERS + "Dune,Frank Herbert,,00000005\n"
        )
        assert response.status_code == 201
        book = client.get(f"/books/{response.json()['ids'][0]}").json()
        assert book["copies"] == 5
        assert book["available"] == 5

    @pytest.mark.parametrize(
        "copies",
        ["0", "9999999", "1000001", "9" * 4301],
        ids=["zero", "seven nines", "one over the cap", "4301 digits"],
    )
    def test_copies_out_of_the_import_range_answer_422_and_import_nothing(
        self, client, copies
    ):
        add_book(client)
        response = import_csv(
            client, f"{CSV_HEADERS}Dune,Frank Herbert,,{copies}\n"
        )
        assert response.status_code == 422
        assert response.json() == {
            "detail": "invalid rows",
            "errors": [{"row": 1, "detail": "copies must be from 1 to 1000000"}],
        }
        assert client.get("/books").json() == [
            {"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": None,
             "copies": 1, "available": 1, "rating": None, "ratings": 0}
        ]

    @pytest.mark.parametrize(
        "copies",
        ["1" + "9" * 4300, "9" * 10000],
        ids=["4301-digits", "10000-digits"],
    )
    def test_long_copies_values_are_row_errors_and_import_nothing(self, client, copies):
        assert len(copies) > 7
        add_book(client)
        response = import_csv(
            client, f"{CSV_HEADERS}Dune,Frank Herbert,,{copies}\n"
        )
        assert response.status_code == 422
        assert response.json() == {
            "detail": "invalid rows",
            "errors": [{"row": 1, "detail": "copies must be from 1 to 1000000"}],
        }
        assert client.get("/books").json() == [
            {"id": 1, "title": "Dune", "author": "Frank Herbert", "isbn": None,
             "copies": 1, "available": 1, "rating": None, "ratings": 0}
        ]

    def test_copies_with_leading_zeros_up_to_seven_characters_is_accepted(self, client):
        response = import_csv(
            client, CSV_HEADERS + "Dune,Frank Herbert,,0001000\n"
        )
        assert response.status_code == 201
        book = client.get(f"/books/{response.json()['ids'][0]}").json()
        assert book["copies"] == 1000

    def test_isbn_inserted_after_precheck_is_422(self, client, monkeypatch):
        from reading_list import db

        def failing_add_books(conn, books):
            raise ValueError("isbn already exists")

        monkeypatch.setattr(db, "add_books", failing_add_books)
        response = import_csv(
            client, CSV_HEADERS + "Dune,Frank Herbert,9780441172719,1\n"
        )
        assert response.status_code == 422
        assert response.json() == {"detail": "isbn already exists"}
        assert client.get("/books").json() == []
