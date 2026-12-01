import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from organizations.models import Role
from recruitment.models import Application, Choice, FormQuestion, QuestionType
from recruitment.services import create_choice, create_question, soft_delete

pytestmark = pytest.mark.django_db

RECRUITER = Role.Name.RECRUITER
MENTOR = Role.Name.MENTOR
OBSERVER = Role.Name.OBSERVER


def url(edition, path=""):
    return f"/api/editions/{edition.id}/form/{path}"


def add_question(form, type_name=QuestionType.Name.SHORT_TEXT, is_required=False):
    return create_question(
        form,
        type=QuestionType.objects.get(name=type_name),
        text="Dlaczego chcesz dołączyć?",
        is_required=is_required,
    )


def application_data(**changes):
    data = {
        "first_name": "Ewa",
        "last_name": "Kandydatka",
        "email": "kandydat@example.com",
        "answers": [],
        "consent": True,
    }
    data.update(changes)
    return data


def test_recruiter_gets_form_created_on_first_visit(api_client, login_as, edition):
    login_as(RECRUITER)

    response = api_client.get(url(edition))

    assert response.status_code == 200
    assert response.data["title"] == edition.name
    assert response.data["is_accepting_responses"] is True


def test_mentor_cannot_see_form(api_client, login_as, edition):
    login_as(MENTOR)

    response = api_client.get(url(edition))

    assert response.status_code == 403


def test_recruiter_updates_form(api_client, login_as, edition, form):
    login_as(RECRUITER)

    response = api_client.patch(
        url(edition),
        {"title": "Dołącz do nas", "is_accepting_responses": False},
        format="json",
    )

    form.refresh_from_db()
    assert response.status_code == 200
    assert form.title == "Dołącz do nas"
    assert form.is_accepting_responses is False


def test_observer_cannot_update_form(api_client, login_as, edition, form):
    login_as(OBSERVER)

    response = api_client.patch(url(edition), {"title": "Zmiana"}, format="json")

    assert response.status_code == 403


def test_recruiter_uploads_and_deletes_header_image(
    api_client, login_as, edition, form
):
    login_as(RECRUITER)
    image = SimpleUploadedFile("naglowek.png", b"x", content_type="image/png")

    uploaded = api_client.post(
        url(edition, "header-image/"), {"header_image": image}, format="multipart"
    )
    deleted = api_client.delete(url(edition, "header-image/"))

    assert uploaded.data["header_image_url"] is not None
    assert deleted.data["header_image_url"] is None


def test_question_types_without_file(api_client, user):
    api_client.force_authenticate(user)

    response = api_client.get("/api/question-types/")

    names = [question_type["name"] for question_type in response.data]
    assert names == ["short_text", "long_text", "single_choice", "multiple_choice"]


def test_recruiter_adds_and_lists_questions(api_client, login_as, edition, form):
    login_as(RECRUITER)

    created = api_client.post(
        url(edition, "questions/"),
        {"type": "single_choice", "text": "Rok studiów", "is_required": True},
        format="json",
    )
    listed = api_client.get(url(edition, "questions/"))

    assert created.status_code == 201
    assert created.data["position"] == 0
    assert [question["text"] for question in listed.data] == ["Rok studiów"]


def test_add_question_with_unknown_type_fails(api_client, login_as, edition):
    login_as(RECRUITER)

    response = api_client.post(
        url(edition, "questions/"), {"type": "file", "text": "CV"}, format="json"
    )

    assert response.status_code == 400
    assert response.data["type"] == ["Nie ma takiego typu pytania."]


def test_recruiter_edits_and_deletes_question(api_client, login_as, edition, form):
    login_as(RECRUITER)
    question = add_question(form)

    edited = api_client.patch(
        url(edition, f"questions/{question.id}/"), {"text": "Nowe"}, format="json"
    )
    deleted = api_client.delete(url(edition, f"questions/{question.id}/"))
    listed = api_client.get(url(edition, "questions/"))

    assert edited.data["text"] == "Nowe"
    assert deleted.status_code == 204
    assert listed.data == []
    assert FormQuestion.objects.filter(pk=question.pk).exists()


def test_deleted_question_cannot_be_edited(api_client, login_as, edition, form):
    login_as(RECRUITER)
    question = add_question(form)
    soft_delete(question)

    response = api_client.patch(
        url(edition, f"questions/{question.id}/"), {"text": "Nowe"}, format="json"
    )

    assert response.status_code == 404


def test_recruiter_reorders_questions(api_client, login_as, edition, form):
    login_as(RECRUITER)
    first = add_question(form)
    second = add_question(form)

    response = api_client.post(
        url(edition, "questions/order/"), {"ids": [second.id, first.id]}, format="json"
    )
    listed = api_client.get(url(edition, "questions/"))

    assert response.status_code == 204
    assert [question["id"] for question in listed.data] == [second.id, first.id]


def test_recruiter_manages_choices(api_client, login_as, edition, form):
    login_as(RECRUITER)
    question = add_question(form, QuestionType.Name.SINGLE_CHOICE)
    choices_url = url(edition, f"questions/{question.id}/choices/")

    created = api_client.post(choices_url, {"text": "Tak"}, format="json")
    choice_id = created.data["id"]
    edited = api_client.patch(
        f"{choices_url}{choice_id}/", {"text": "Oczywiście"}, format="json"
    )
    deleted = api_client.delete(f"{choices_url}{choice_id}/")

    assert created.status_code == 201
    assert edited.data["text"] == "Oczywiście"
    assert deleted.status_code == 204
    assert Choice.objects.get(pk=choice_id).is_deleted is True


def test_choice_for_text_question_fails(api_client, login_as, edition, form):
    login_as(RECRUITER)
    question = add_question(form)

    response = api_client.post(
        url(edition, f"questions/{question.id}/choices/"),
        {"text": "Tak"},
        format="json",
    )

    assert response.status_code == 400


def test_public_form_without_login(api_client, form):
    question = add_question(form)

    response = api_client.get(f"/api/forms/{form.slug}/")

    assert response.status_code == 200
    assert response.data["organization_name"] == "Koło Testowe"
    assert response.data["organization_email"] == "kontakt@example.com"
    assert [item["id"] for item in response.data["questions"]] == [question.id]


def test_closed_public_form_has_no_questions(api_client, form):
    add_question(form)
    form.is_accepting_responses = False
    form.save()

    response = api_client.get(f"/api/forms/{form.slug}/")

    assert response.data["is_accepting_responses"] is False
    assert response.data["questions"] == []


def test_unknown_public_form_is_not_found(api_client, db):
    response = api_client.get("/api/forms/nie-ma-takiego/")

    assert response.status_code == 404


def test_submit_application_sends_email(api_client, form, mailoutbox):
    question = add_question(form, is_required=True)
    answers = [{"question": question.id, "text": "Bo lubię programować"}]

    response = api_client.post(
        f"/api/forms/{form.slug}/applications/",
        application_data(answers=answers),
        format="json",
    )

    assert response.status_code == 201
    application = Application.objects.get(pk=response.data["id"])
    assert application.answers.get().text == "Bo lubię programować"
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == ["kandydat@example.com"]


def test_submit_application_shows_error_at_question(api_client, form, mailoutbox):
    question = add_question(form, is_required=True)

    response = api_client.post(
        f"/api/forms/{form.slug}/applications/", application_data(), format="json"
    )

    assert response.status_code == 400
    assert response.data["answers"][str(question.id)] == "To pytanie jest wymagane."
    assert mailoutbox == []


def test_submit_application_requires_consent(api_client, form):
    response = api_client.post(
        f"/api/forms/{form.slug}/applications/",
        application_data(consent=False),
        format="json",
    )

    assert response.status_code == 400
    assert response.data["consent"] == ["Zaznacz zgodę, żeby wysłać zgłoszenie."]


def test_submit_application_twice_fails(api_client, form):
    endpoint = f"/api/forms/{form.slug}/applications/"
    api_client.post(endpoint, application_data(), format="json")

    response = api_client.post(endpoint, application_data(), format="json")

    assert response.status_code == 400
    assert "email" in response.data


def test_submit_to_closed_form_fails(api_client, form):
    form.is_accepting_responses = False
    form.save()

    response = api_client.post(
        f"/api/forms/{form.slug}/applications/", application_data(), format="json"
    )

    assert response.status_code == 400
    assert not Application.objects.exists()


def test_question_list_hides_deleted_choices(api_client, login_as, edition, form):
    login_as(RECRUITER)
    question = add_question(form, QuestionType.Name.MULTIPLE_CHOICE)
    kept = create_choice(question, "Python")
    removed = create_choice(question, "Java")
    soft_delete(removed)

    response = api_client.get(url(edition, "questions/"))

    assert [choice["id"] for choice in response.data[0]["choices"]] == [kept.id]
