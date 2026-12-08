import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def test_index_is_200_with_html_content_type(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_index_contains_section_ids(client):
    body = client.get("/").text
    assert 'id="books"' in body
    assert 'id="borrow"' in body
    assert 'id="overdue"' in body


def test_index_does_not_use_inner_html(client):
    response = client.get("/")
    assert "innerHTML" not in response.text


def test_overdue_rendering_reads_entry_fields(client):
    body = client.get("/").text
    for field in ("entry.title", "entry.name", "entry.email", "entry.due_on"):
        assert field in body
    assert '["title", "name", "email", "due_on"' not in body
