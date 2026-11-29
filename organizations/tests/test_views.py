import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from organizations.models import Edition, Membership, Organization, Role
from organizations.services import create_edition

pytestmark = pytest.mark.django_db

COORDINATOR = Role.Name.COORDINATOR
RECRUITER = Role.Name.RECRUITER
OBSERVER = Role.Name.OBSERVER


@pytest.fixture
def login_as(api_client, make_member):
    def login(role_name):
        membership = make_member(role_name)
        api_client.force_authenticate(membership.user)
        return membership

    return login


def url(edition, path=""):
    return f"/api/editions/{edition.id}/{path}"


def logo():
    return SimpleUploadedFile("logo.png", b"x", content_type="image/png")


def test_create_organization(api_client, user):
    api_client.force_authenticate(user)

    response = api_client.post(
        "/api/organizations/", {"name": "Nowe Koło"}, format="json"
    )

    assert response.status_code == 201
    assert response.data["slug"] == "nowe-kolo"
    assert response.data["contact_email"] == user.email
    edition = Edition.objects.get(pk=response.data["edition_id"])
    assert edition.memberships.get().user == user


def test_create_organization_requires_login(api_client):
    response = api_client.post(
        "/api/organizations/", {"name": "Nowe Koło"}, format="json"
    )

    assert response.status_code == 403


def test_outsider_gets_404(api_client, user, edition):
    api_client.force_authenticate(user)

    response = api_client.get(url(edition, "organization/"))

    assert response.status_code == 404


def test_coordinator_reads_organization(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.get(url(edition, "organization/"))

    assert response.status_code == 200
    assert response.data["name"] == "Koło Testowe"
    assert response.data["logo_url"] is None


def test_coordinator_updates_organization(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.patch(
        url(edition, "organization/"), {"name": "Nowa nazwa"}, format="json"
    )

    assert response.status_code == 200
    edition.organization.refresh_from_db()
    assert edition.organization.name == "Nowa nazwa"


def test_organization_slug_must_be_unique(api_client, login_as, edition):
    Organization.objects.create(
        name="Inne", contact_email="inne@example.com", slug="zajety"
    )
    login_as(COORDINATOR)

    response = api_client.patch(
        url(edition, "organization/"), {"slug": "zajety"}, format="json"
    )

    assert response.status_code == 400
    assert response.data["slug"] == ["Ten adres jest już zajęty."]


def test_observer_cannot_update_organization(api_client, login_as, edition):
    login_as(OBSERVER)

    response = api_client.patch(
        url(edition, "organization/"), {"name": "Nowa nazwa"}, format="json"
    )

    assert response.status_code == 403


def test_recruiter_cannot_read_organization(api_client, login_as, edition):
    login_as(RECRUITER)

    response = api_client.get(url(edition, "organization/"))

    assert response.status_code == 403


def test_coordinator_deletes_organization(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.delete(url(edition, "organization/"))

    assert response.status_code == 204
    assert not Organization.objects.exists()


def test_coordinator_uploads_and_deletes_logo(api_client, login_as, edition):
    login_as(COORDINATOR)

    uploaded = api_client.post(
        url(edition, "organization/logo/"), {"logo": logo()}, format="multipart"
    )
    deleted = api_client.delete(url(edition, "organization/logo/"))

    assert uploaded.status_code == 200
    assert uploaded.data["logo_url"] is not None
    assert deleted.status_code == 200
    assert deleted.data["logo_url"] is None


def test_list_editions_newest_first(api_client, login_as, edition):
    membership = login_as(COORDINATOR)
    newer = create_edition(edition.organization, membership.user, "Nabór 2027")

    response = api_client.get(url(edition, "organization/editions/"))

    assert response.status_code == 200
    assert [item["id"] for item in response.data] == [newer.id, edition.id]


def test_create_edition(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.post(
        url(edition, "organization/editions/"), {"name": "Nabór 2027"}, format="json"
    )

    assert response.status_code == 201
    assert response.data["is_active"] is True
    edition.refresh_from_db()
    assert edition.is_active is False


def test_edition_detail_and_rename(api_client, login_as, edition):
    login_as(COORDINATOR)

    read = api_client.get(url(edition))
    renamed = api_client.patch(url(edition), {"name": "Jesień 2026"}, format="json")

    assert read.data["name"] == "Nabór 2026"
    assert renamed.status_code == 200
    assert renamed.data["name"] == "Jesień 2026"


def test_delete_only_edition_fails(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.delete(url(edition))

    assert response.status_code == 400
    assert response.data["detail"] == "Nie można usunąć jedynej edycji organizacji."


def test_delete_edition(api_client, login_as, edition):
    membership = login_as(COORDINATOR)
    create_edition(edition.organization, membership.user, "Nabór 2027")

    response = api_client.delete(url(edition))

    assert response.status_code == 204
    assert not Edition.objects.filter(pk=edition.pk).exists()


def test_delete_other_edition_of_organization(api_client, login_as, edition):
    login_as(COORDINATOR)
    other = Edition.objects.create(organization=edition.organization, name="Stara")

    response = api_client.delete(url(edition, f"organization/editions/{other.id}/"))

    assert response.status_code == 204
    assert not Edition.objects.filter(pk=other.pk).exists()


def test_cannot_delete_edition_of_other_organization(api_client, login_as, edition):
    login_as(COORDINATOR)
    stranger = Organization.objects.create(
        name="Obce", contact_email="obce@example.com", slug="obce"
    )
    other = Edition.objects.create(organization=stranger, name="Obca")

    response = api_client.delete(url(edition, f"organization/editions/{other.id}/"))

    assert response.status_code == 404
    assert Edition.objects.filter(pk=other.pk).exists()


def test_role_list_in_fixed_order(api_client, user):
    api_client.force_authenticate(user)

    response = api_client.get("/api/roles/")

    assert [role["name"] for role in response.data] == Role.Name.values
    assert response.data[0]["label"] == "Koordynator"


def test_every_member_sees_team(api_client, login_as, make_member, edition):
    make_member(COORDINATOR)
    login_as(OBSERVER)

    response = api_client.get(url(edition, "members/"))

    assert response.status_code == 200
    assert {member["role"] for member in response.data} == {COORDINATOR, OBSERVER}


def test_coordinator_adds_member(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.post(
        url(edition, "members/"),
        {"email": "nowa@example.com", "role": RECRUITER},
        format="json",
    )

    assert response.status_code == 201
    assert response.data["email"] == "nowa@example.com"
    assert response.data["role"] == RECRUITER


def test_add_member_with_unknown_role_fails(api_client, login_as, edition):
    login_as(COORDINATOR)

    response = api_client.post(
        url(edition, "members/"),
        {"email": "nowa@example.com", "role": "szef"},
        format="json",
    )

    assert response.status_code == 400
    assert response.data["role"] == ["Nie ma takiej roli."]


def test_recruiter_cannot_add_member(api_client, login_as, edition):
    login_as(RECRUITER)

    response = api_client.post(
        url(edition, "members/"),
        {"email": "nowa@example.com", "role": RECRUITER},
        format="json",
    )

    assert response.status_code == 403


def test_coordinator_changes_role(api_client, login_as, make_member, edition):
    login_as(COORDINATOR)
    member = make_member(RECRUITER)

    response = api_client.patch(
        url(edition, f"members/{member.id}/"), {"role": OBSERVER}, format="json"
    )

    assert response.status_code == 200
    assert response.data["role"] == OBSERVER


def test_last_coordinator_cannot_change_own_role(api_client, login_as, edition):
    membership = login_as(COORDINATOR)

    response = api_client.patch(
        url(edition, f"members/{membership.id}/"), {"role": RECRUITER}, format="json"
    )

    assert response.status_code == 400


def test_coordinator_removes_member(api_client, login_as, make_member, edition):
    login_as(COORDINATOR)
    member = make_member(RECRUITER)

    response = api_client.delete(url(edition, f"members/{member.id}/"))

    assert response.status_code == 204
    assert not Membership.objects.filter(pk=member.pk).exists()


def test_member_from_other_edition_is_not_found(api_client, login_as, edition):
    membership = login_as(COORDINATOR)
    other = create_edition(edition.organization, membership.user, "Nabór 2027")
    other_member = other.memberships.get()

    response = api_client.delete(url(edition, f"members/{other_member.id}/"))

    assert response.status_code == 404
