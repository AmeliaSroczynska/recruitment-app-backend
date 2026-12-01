import pytest

from accounts.models import User
from organizations.models import Edition, Organization, Role
from recruitment.models import Application, ApplicationStatus, Form, Note
from recruitment.services import create_note, rate_application

pytestmark = pytest.mark.django_db

RECRUITER = Role.Name.RECRUITER
MENTOR = Role.Name.MENTOR
OBSERVER = Role.Name.OBSERVER


def make_candidate(email="ola@example.com", first_name="Ola", last_name="Zielińska"):
    return User.objects.create_user(
        email=email, first_name=first_name, last_name=last_name
    )


@pytest.fixture
def application(make_application):
    return make_application(make_candidate())


def applications_url(edition, application=None, suffix=""):
    url = f"/api/editions/{edition.id}/applications/"
    if application:
        url += f"{application.id}/"
    return url + suffix


def test_list_applications_shows_page_for_member(
    api_client, login_as, edition, make_application
):
    login_as(OBSERVER)
    for number in range(21):
        make_application(make_candidate(f"kandydat{number}@example.com"))

    response = api_client.get(applications_url(edition))

    assert response.status_code == 200
    assert response.data["count"] == 21
    assert len(response.data["results"]) == 20
    assert response.data["results"][0]["email"] == "kandydat0@example.com"


def test_list_applications_uses_search_and_status(
    api_client, login_as, edition, make_application
):
    login_as(RECRUITER)
    make_application(make_candidate("ola@example.com", "Ola", "Zielińska"))
    make_application(
        make_candidate("piotr@example.com", "Piotr", "Adamski"),
        ApplicationStatus.Name.INTERVIEW,
    )

    by_search = api_client.get(applications_url(edition), {"search": "zieli"})
    by_status = api_client.get(applications_url(edition), {"status": "interview"})

    assert [item["first_name"] for item in by_search.data["results"]] == ["Ola"]
    assert [item["first_name"] for item in by_status.data["results"]] == ["Piotr"]


def test_list_applications_requires_login(api_client, edition):
    assert api_client.get(applications_url(edition)).status_code in (401, 403)


def test_list_applications_hides_other_edition(api_client, login_as):
    login_as(RECRUITER)
    organization = Organization.objects.create(
        name="Inne Koło", contact_email="inne@example.com", slug="inne-kolo"
    )
    other = Edition.objects.create(organization=organization, name="Nabór")

    assert api_client.get(applications_url(other)).status_code == 404


def test_application_detail_shows_candidate_and_answers(
    api_client, login_as, edition, application
):
    login_as(OBSERVER)

    response = api_client.get(applications_url(edition, application))

    assert response.status_code == 200
    assert response.data["email"] == "ola@example.com"
    assert response.data["status"] == "new"
    assert response.data["answers"] == []
    assert response.data["mentor"] is None


def test_application_detail_unknown_id_gives_404(api_client, login_as, edition):
    login_as(RECRUITER)

    response = api_client.get(f"/api/editions/{edition.id}/applications/999/")

    assert response.status_code == 404


def test_mentor_changes_status(api_client, login_as, edition, application):
    login_as(MENTOR)

    response = api_client.patch(
        applications_url(edition, application), {"status": "accepted"}, format="json"
    )

    assert response.status_code == 200
    assert response.data["status"] == "accepted"
    assert response.data["accepted_at"] is not None


def test_change_status_rejects_unknown_status(
    api_client, login_as, edition, application
):
    login_as(RECRUITER)

    response = api_client.patch(
        applications_url(edition, application), {"status": "hired"}, format="json"
    )

    assert response.status_code == 400
    assert "status" in response.data


def test_observer_cannot_change_status(api_client, login_as, edition, application):
    login_as(OBSERVER)

    response = api_client.patch(
        applications_url(edition, application), {"status": "accepted"}, format="json"
    )

    assert response.status_code == 403


def test_recruiter_deletes_application(api_client, login_as, edition, application):
    login_as(RECRUITER)

    response = api_client.delete(applications_url(edition, application))

    assert response.status_code == 204
    assert not Application.objects.exists()
    assert not User.objects.filter(email="ola@example.com").exists()


def test_mentor_cannot_delete_application(api_client, login_as, edition, application):
    login_as(MENTOR)

    response = api_client.delete(applications_url(edition, application))

    assert response.status_code == 403
    assert Application.objects.exists()


def test_rate_application_returns_all_ratings(
    api_client, login_as, edition, application, make_member
):
    rate_application(application, make_member(Role.Name.COORDINATOR), 2)
    recruiter = login_as(RECRUITER)

    response = api_client.post(
        applications_url(edition, application, "ratings/"), {"value": 5}, format="json"
    )

    assert response.status_code == 200
    assert [item["value"] for item in response.data] == [2, 5]
    assert response.data[1]["membership"] == recruiter.id
    assert response.data[1]["email"] == "recruiter@example.com"


@pytest.mark.parametrize("value", [0, 6])
def test_rating_must_be_between_one_and_five(
    api_client, login_as, edition, application, value
):
    login_as(RECRUITER)

    response = api_client.post(
        applications_url(edition, application, "ratings/"),
        {"value": value},
        format="json",
    )

    assert response.status_code == 400


def test_observer_sees_ratings_but_cannot_rate(
    api_client, login_as, edition, application, make_member
):
    rate_application(application, make_member(RECRUITER), 4)
    login_as(OBSERVER)
    url = applications_url(edition, application, "ratings/")

    assert api_client.get(url).data[0]["value"] == 4
    assert api_client.post(url, {"value": 1}, format="json").status_code == 403


def test_add_and_list_notes(api_client, login_as, edition, application):
    login_as(MENTOR)
    url = applications_url(edition, application, "notes/")

    created = api_client.post(url, {"text": "Dobra rozmowa"}, format="json")
    listed = api_client.get(url)

    assert created.status_code == 201
    assert created.data["text"] == "Dobra rozmowa"
    assert [item["text"] for item in listed.data] == ["Dobra rozmowa"]


def test_observer_cannot_add_note(api_client, login_as, edition, application):
    login_as(OBSERVER)

    response = api_client.post(
        applications_url(edition, application, "notes/"),
        {"text": "Notatka"},
        format="json",
    )

    assert response.status_code == 403


def test_author_edits_and_deletes_own_note(api_client, login_as, edition, application):
    note = create_note(application, login_as(RECRUITER), "Pierwsza wersja")
    url = applications_url(edition, application, f"notes/{note.id}/")

    edited = api_client.patch(url, {"text": "Poprawiona"}, format="json")
    deleted = api_client.delete(url)

    assert edited.status_code == 200
    assert edited.data["text"] == "Poprawiona"
    assert deleted.status_code == 204
    assert not Note.objects.exists()


def test_cannot_change_someone_elses_note(
    api_client, login_as, edition, application, make_member
):
    note = create_note(application, make_member(Role.Name.COORDINATOR), "Moja")
    login_as(RECRUITER)
    url = applications_url(edition, application, f"notes/{note.id}/")

    edited = api_client.patch(url, {"text": "Zmiana"}, format="json")
    deleted = api_client.delete(url)

    assert edited.status_code == 403
    assert edited.data["detail"] == "Możesz zmieniać tylko swoje notatki."
    assert deleted.status_code == 403
    note.refresh_from_db()
    assert note.text == "Moja"


def test_candidate_sees_own_application(api_client, application):
    api_client.force_authenticate(application.user)

    response = api_client.get(f"/api/me/applications/{application.id}/")

    assert response.status_code == 200
    assert response.data["status"] == "new"
    assert response.data["organization_name"] == "Koło Testowe"
    assert response.data["organization_email"] == "kontakt@example.com"
    assert "ai_analysis" not in response.data


def test_candidate_cannot_see_someone_elses_application(api_client, application, user):
    api_client.force_authenticate(user)

    response = api_client.get(f"/api/me/applications/{application.id}/")

    assert response.status_code == 404


def test_candidate_application_requires_login(api_client, application):
    response = api_client.get(f"/api/me/applications/{application.id}/")

    assert response.status_code in (401, 403)


def test_application_from_other_form_is_hidden(api_client, login_as, edition, user):
    login_as(RECRUITER)
    organization = Organization.objects.create(
        name="Inne Koło", contact_email="inne@example.com", slug="inne-kolo"
    )
    other = Edition.objects.create(organization=organization, name="Nabór")
    other_form = Form.objects.create(edition=other, title="Nabór", slug="inne-nabor")
    foreign = Application.objects.create(
        user=user,
        form=other_form,
        status=ApplicationStatus.objects.get(name=ApplicationStatus.Name.NEW),
    )

    response = api_client.get(applications_url(edition, foreign))

    assert response.status_code == 404
