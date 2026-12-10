import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from reading_list.app import create_app

    app = create_app(":memory:")
    with TestClient(app) as test_client:
        yield test_client


def add_member(client, name="Ada Lovelace", email="ada@example.com"):
    response = client.post("/members", json={"name": name, "email": email})
    assert response.status_code == 201
    return response.json()


class TestCreateMember:
    def test_creates_member_and_returns_201_with_all_fields(self, client):
        response = client.post(
            "/members", json={"name": "Ada Lovelace", "email": "ada@example.com"}
        )
        assert response.status_code == 201
        assert response.json() == {
            "id": 1,
            "name": "Ada Lovelace",
            "email": "ada@example.com",
        }

    def test_strips_name(self, client):
        response = client.post(
            "/members", json={"name": "  Ada Lovelace  ", "email": "ada@example.com"}
        )
        assert response.status_code == 201
        assert response.json()["name"] == "Ada Lovelace"

    def test_email_is_stored_lower_cased(self, client):
        response = client.post(
            "/members", json={"name": "Ada", "email": "Ada@Example.COM"}
        )
        assert response.status_code == 201
        assert response.json()["email"] == "ada@example.com"
        assert client.get("/members").json()[0]["email"] == "ada@example.com"

    def test_missing_name_is_422(self, client):
        response = client.post("/members", json={"email": "ada@example.com"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_missing_email_is_422(self, client):
        response = client.post("/members", json={"name": "Ada"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_body_is_422(self, client):
        response = client.post("/members", json={})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_blank_name_is_422_with_message(self, client):
        response = client.post("/members", json={"name": "   ", "email": "ada@example.com"})
        assert response.status_code == 422
        assert response.json() == {"detail": "name must not be blank"}

    @pytest.mark.parametrize(
        "bad_email", ["no-at-sign.com", "a@b@c.com", "a@@b.com"]
    )
    def test_invalid_email_is_422(self, client, bad_email):
        response = client.post("/members", json={"name": "Ada", "email": bad_email})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_non_string_name_is_422(self, client):
        response = client.post("/members", json={"name": 42, "email": "ada@example.com"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_non_string_email_is_422(self, client):
        response = client.post("/members", json={"name": "Ada", "email": 123})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_duplicate_email_is_409_with_message(self, client):
        add_member(client)
        response = client.post(
            "/members", json={"name": "Someone Else", "email": "ada@example.com"}
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "email already exists"}
        assert [member["name"] for member in client.get("/members").json()] == [
            "Ada Lovelace"
        ]

    def test_duplicate_email_case_insensitive_is_409(self, client):
        first = add_member(client, email="Ann@Example.com")
        assert first["email"] == "ann@example.com"
        response = client.post(
            "/members", json={"name": "Ann Twice", "email": "ann@example.com"}
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "email already exists"}
        assert client.get("/members").json() == [first]

    def test_members_with_different_emails_do_not_conflict(self, client):
        first = add_member(client, name="Ada", email="ada@example.com")
        second = add_member(client, name="Grace", email="grace@example.com")
        assert first["id"] != second["id"]
        assert [member["id"] for member in client.get("/members").json()] == [
            first["id"],
            second["id"],
        ]


class TestListMembers:
    def test_empty_list(self, client):
        response = client.get("/members")
        assert response.status_code == 200
        assert response.json() == []

    def test_returns_members_ordered_by_name_then_id(self, client):
        zeta = add_member(client, name="Zeta", email="zeta@example.com")
        alpha_a = add_member(client, name="Alpha", email="alpha.one@example.com")
        alpha_b = add_member(client, name="Alpha", email="alpha.two@example.com")
        response = client.get("/members")
        assert response.status_code == 200
        assert [member["id"] for member in response.json()] == [
            alpha_a["id"],
            alpha_b["id"],
            zeta["id"],
        ]

    def test_members_have_all_fields(self, client):
        created = add_member(client)
        response = client.get("/members")
        assert response.json() == [
            {
                "id": created["id"],
                "name": "Ada Lovelace",
                "email": "ada@example.com",
            }
        ]


class TestListMembersQuery:
    def test_q_matches_name_case_insensitive_substring(self, client):
        add_member(client, name="Ada Lovelace", email="ada@example.com")
        add_member(client, name="Grace Hopper", email="grace@example.com")
        response = client.get("/members", params={"q": "ada"})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == ["Ada Lovelace"]
        response = client.get("/members", params={"q": "ADA"})
        assert [member["name"] for member in response.json()] == ["Ada Lovelace"]
        response = client.get("/members", params={"q": "lace"})
        assert [member["name"] for member in response.json()] == ["Ada Lovelace"]

    def test_q_matches_email_case_insensitive_substring(self, client):
        add_member(client, name="Ada Lovelace", email="ada@example.com")
        add_member(client, name="Grace Hopper", email="grace@example.com")
        response = client.get("/members", params={"q": "example.com"})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == [
            "Ada Lovelace",
            "Grace Hopper",
        ]
        response = client.get("/members", params={"q": "grace@"})
        assert [member["name"] for member in response.json()] == ["Grace Hopper"]
        response = client.get("/members", params={"q": "GRACE@EXAMPLE.COM"})
        assert [member["name"] for member in response.json()] == ["Grace Hopper"]

    def test_q_matches_either_name_or_email(self, client):
        by_name = add_member(client, name="Ada Lovelace", email="x1@example.com")
        by_email = add_member(client, name="Grace Hopper", email="ada-hopper@example.com")
        response = client.get("/members", params={"q": "ada"})
        assert response.status_code == 200
        assert [member["id"] for member in response.json()] == [
            by_name["id"],
            by_email["id"],
        ]

    def test_q_matches_name_with_non_ascii_case(self, client):
        add_member(client, name="Jürgen", email="jurgen@example.com")
        add_member(client, name="Jurgen", email="jurgen2@example.com")
        response = client.get("/members", params={"q": "jürgen"})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == ["Jürgen"]
        response = client.get("/members", params={"q": "JÜRGEN"})
        assert [member["name"] for member in response.json()] == ["Jürgen"]

    def test_q_returns_members_still_ordered_by_name_then_id(self, client):
        zeta = add_member(client, name="Zeta Ada", email="zeta@example.com")
        alpha_a = add_member(client, name="Ada Alpha", email="alpha.one@example.com")
        alpha_b = add_member(client, name="Ada Alpha", email="alpha.two@example.com")
        add_member(client, name="No Match", email="nomatch@example.com")
        response = client.get("/members", params={"q": "ada"})
        assert response.status_code == 200
        assert [member["id"] for member in response.json()] == [
            alpha_a["id"],
            alpha_b["id"],
            zeta["id"],
        ]

    def test_q_with_no_match_is_empty(self, client):
        add_member(client)
        response = client.get("/members", params={"q": "no one"})
        assert response.status_code == 200
        assert response.json() == []

    def test_q_without_parameter_returns_everything(self, client):
        add_member(client, name="Ada Lovelace", email="ada@example.com")
        add_member(client, name="Grace Hopper", email="grace@example.com")
        response = client.get("/members")
        assert response.status_code == 200
        assert len(response.json()) == 2

    def test_q_is_trimmed_before_matching(self, client):
        add_member(client, name="Ada", email="ada@example.com")
        add_member(client, name="Grace", email="grace@example.com")
        response = client.get("/members", params={"q": " ada "})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == ["Ada"]

    def test_q_blank_after_trimming_answers_every_member(self, client):
        add_member(client, name="Ada", email="ada@example.com")
        add_member(client, name="Grace", email="grace@example.com")
        response = client.get("/members", params={"q": "  "})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == ["Ada", "Grace"]

    def test_q_empty_answers_every_member(self, client):
        add_member(client, name="Ada", email="ada@example.com")
        add_member(client, name="Grace", email="grace@example.com")
        response = client.get("/members", params={"q": ""})
        assert response.status_code == 200
        assert [member["name"] for member in response.json()] == ["Ada", "Grace"]


class TestGetMember:
    def test_returns_existing_member(self, client):
        created = add_member(client)
        response = client.get(f"/members/{created['id']}")
        assert response.status_code == 200
        assert response.json() == {
            "id": created["id"],
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "unpaid_fines_cents": 0,
        }

    def test_unknown_id_is_404(self, client):
        response = client.get("/members/999")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.get("/members/abc")
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)


class TestPatchMember:
    def test_update_name(self, client):
        member = add_member(client)
        response = client.patch(f"/members/{member['id']}", json={"name": "Ada King"})
        assert response.status_code == 200
        assert response.json() == {
            "id": member["id"],
            "name": "Ada King",
            "email": "ada@example.com",
        }

    def test_update_email(self, client):
        member = add_member(client)
        response = client.patch(
            f"/members/{member['id']}", json={"email": "ada.king@example.com"}
        )
        assert response.status_code == 200
        assert response.json() == {
            "id": member["id"],
            "name": "Ada Lovelace",
            "email": "ada.king@example.com",
        }

    def test_update_name_and_email(self, client):
        member = add_member(client)
        response = client.patch(
            f"/members/{member['id']}",
            json={"name": "Ada King", "email": "ada.king@example.com"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "id": member["id"],
            "name": "Ada King",
            "email": "ada.king@example.com",
        }

    def test_update_email_is_stored_lower_cased(self, client):
        member = add_member(client)
        response = client.patch(
            f"/members/{member['id']}", json={"email": "New-Case@Example.COM"}
        )
        assert response.status_code == 200
        assert response.json()["email"] == "new-case@example.com"

    def test_update_to_own_email_case_insensitively_is_not_a_conflict(self, client):
        member = add_member(client, email="Ann@Example.com")
        assert member["email"] == "ann@example.com"
        response = client.patch(f"/members/{member['id']}", json={"email": "ANN@example.com"})
        assert response.status_code == 200
        assert response.json()["email"] == "ann@example.com"
        assert len(client.get("/members").json()) == 1

    def test_email_of_another_member_is_409_with_message(self, client):
        add_member(client, name="First", email="first@example.com")
        second = add_member(client, name="Second", email="second@example.com")
        response = client.patch(
            f"/members/{second['id']}", json={"email": "first@example.com"}
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "email already exists"}
        assert client.get(f"/members/{second['id']}").json()["email"] == "second@example.com"
        assert len(client.get("/members").json()) == 2

    def test_duplicate_email_case_insensitive_on_patch_is_409(self, client):
        add_member(client, name="First", email="First@Example.com")
        second = add_member(client, name="Second", email="second@example.com")
        response = client.patch(
            f"/members/{second['id']}", json={"email": "FIRST@example.com"}
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "email already exists"}

    def test_blank_name_is_422_with_message(self, client):
        member = add_member(client)
        response = client.patch(f"/members/{member['id']}", json={"name": "   "})
        assert response.status_code == 422
        assert response.json() == {"detail": "name must not be blank"}

    def test_invalid_email_is_422(self, client):
        member = add_member(client)
        response = client.patch(f"/members/{member['id']}", json={"email": "no-at.com"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
        assert client.get(f"/members/{member['id']}").json()["email"] == "ada@example.com"

    def test_unknown_id_is_404(self, client):
        response = client.patch("/members/999", json={"name": "Ghost"})
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.patch("/members/abc", json={"name": "Ghost"})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_empty_body_is_422(self, client):
        member = add_member(client)
        response = client.patch(f"/members/{member['id']}", json={})
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_member_survives_failed_patch(self, client):
        member = add_member(client)
        response = client.patch(f"/members/{member['id']}", json={"name": "   "})
        assert response.status_code == 422
        assert client.get(f"/members/{member['id']}").json() == {
            "id": member["id"],
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "unpaid_fines_cents": 0,
        }


class TestDeleteMember:
    def test_delete_returns_204_and_removes_member(self, client):
        member = add_member(client)
        response = client.delete(f"/members/{member['id']}")
        assert response.status_code == 204
        assert response.content == b""
        assert client.get(f"/members/{member['id']}").status_code == 404
        assert client.get("/members").json() == []

    def test_delete_unknown_id_is_404(self, client):
        response = client.delete("/members/999")
        assert response.status_code == 404
        assert isinstance(response.json()["detail"], str)

    def test_non_integer_id_is_422(self, client):
        response = client.delete("/members/abc")
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)

    def test_freed_email_can_be_reused(self, client):
        first = add_member(client, email="gone@example.com")
        assert client.delete(f"/members/{first['id']}").status_code == 204
        second = add_member(client, name="Second", email="gone@example.com")
        assert second["email"] == "gone@example.com"
        assert len(client.get("/members").json()) == 1
