import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile

from accounts.models import User
from onboarding.models import Document, FaqQuestion, Mentor, Task
from onboarding.services import (
    choose_mentor,
    complete_task,
    create_document,
    create_faq_question,
    create_mentor,
    create_task,
)
from organizations.models import Role
from recruitment.models import ApplicationStatus

pytestmark = pytest.mark.django_db

MENTOR = Role.Name.MENTOR
COORDINATOR = Role.Name.COORDINATOR
RECRUITER = Role.Name.RECRUITER
OBSERVER = Role.Name.OBSERVER
ACCEPTED = ApplicationStatus.Name.ACCEPTED


def url(edition, path):
    return f"/api/editions/{edition.id}/{path}"


def candidate_url(application, path):
    return f"/api/me/applications/{application.id}/{path}"


def pdf(name="plan.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4", content_type="application/pdf")


def png(name="marta.png"):
    return SimpleUploadedFile(name, b"png", content_type="image/png")


def make_mentor(edition, capacity=1):
    return create_mentor(
        edition,
        first_name="Marta",
        last_name="Lis",
        capacity=capacity,
        section="Backend",
        free_time="Środy",
        how_can_help="Django",
    )


@pytest.fixture
def application(make_application):
    candidate = User.objects.create_user(
        email="ola@example.com", first_name="Ola", last_name="Zielińska"
    )
    return make_application(candidate, ACCEPTED)


@pytest.fixture
def candidate_client(api_client, application):
    api_client.force_authenticate(application.user)
    return api_client


PATHS = ["tasks/", "faq/", "documents/", "mentors/"]


@pytest.mark.parametrize("path", PATHS)
def test_recruiter_cannot_open_onboarding_settings(api_client, login_as, edition, path):
    login_as(RECRUITER)

    assert api_client.get(url(edition, path)).status_code == 403


@pytest.mark.parametrize("path", PATHS)
def test_observer_reads_onboarding_but_cannot_add(api_client, login_as, edition, path):
    login_as(OBSERVER)

    assert api_client.get(url(edition, path)).status_code == 200
    assert api_client.post(url(edition, path), {}, format="json").status_code == 403


def test_mentor_manages_tasks(api_client, login_as, edition):
    login_as(MENTOR)

    created = api_client.post(
        url(edition, "tasks/"), {"name": "Slack", "description": "Dołącz"}, "json"
    )
    second = create_task(edition, name="Szkolenie")
    task_url = url(edition, f"tasks/{created.data['id']}/")
    edited = api_client.patch(task_url, {"name": "Discord"}, format="json")
    reordered = api_client.post(
        url(edition, "tasks/order/"), {"ids": [second.id, created.data["id"]]}, "json"
    )
    listed = api_client.get(url(edition, "tasks/"))
    deleted = api_client.delete(task_url)

    assert created.status_code == 201
    assert created.data["position"] == 0
    assert edited.data["name"] == "Discord"
    assert reordered.status_code == 204
    assert [item["name"] for item in listed.data] == ["Szkolenie", "Discord"]
    assert deleted.status_code == 204
    assert list(Task.objects.values_list("name", flat=True)) == ["Szkolenie"]


def test_reorder_with_wrong_list_fails(api_client, login_as, edition):
    login_as(COORDINATOR)
    task = create_task(edition, name="Slack")

    response = api_client.post(
        url(edition, "tasks/order/"), {"ids": [task.id, task.id]}, format="json"
    )

    assert response.status_code == 400
    assert "ids" in response.data


def test_mentor_manages_faq(api_client, login_as, edition):
    login_as(MENTOR)

    created = api_client.post(
        url(edition, "faq/"), {"question": "Gdzie są spotkania?"}, format="json"
    )
    second = create_faq_question(edition, question="Kiedy?", answer="We wtorki")
    faq_url = url(edition, f"faq/{created.data['id']}/")
    edited = api_client.patch(faq_url, {"answer": "W sali 101"}, format="json")
    reordered = api_client.post(
        url(edition, "faq/order/"), {"ids": [second.id, created.data["id"]]}, "json"
    )
    listed = api_client.get(url(edition, "faq/"))
    deleted = api_client.delete(faq_url)

    assert created.status_code == 201
    assert created.data["answer"] == ""
    assert edited.data["answer"] == "W sali 101"
    assert reordered.status_code == 204
    assert [item["question"] for item in listed.data] == [
        "Kiedy?",
        "Gdzie są spotkania?",
    ]
    assert deleted.status_code == 204
    assert FaqQuestion.objects.count() == 1


def test_mentor_uploads_and_edits_document(api_client, login_as, edition):
    login_as(MENTOR)

    created = api_client.post(
        url(edition, "documents/"), {"file": pdf("regulamin.pdf")}, format="multipart"
    )
    document_url = url(edition, f"documents/{created.data['id']}/")
    edited = api_client.patch(
        document_url, {"description": "Przeczytaj przed spotkaniem"}, format="json"
    )
    listed = api_client.get(url(edition, "documents/"))

    assert created.status_code == 201
    assert created.data["name"] == "regulamin"
    assert created.data["file_type"] == "PDF"
    assert created.data["file_url"] is not None
    assert edited.data["description"] == "Przeczytaj przed spotkaniem"
    assert len(listed.data) == 1


def test_document_rejects_wrong_file(api_client, login_as, edition):
    login_as(MENTOR)
    script = SimpleUploadedFile("wirus.exe", b"MZ")

    response = api_client.post(
        url(edition, "documents/"), {"file": script}, format="multipart"
    )

    assert response.status_code == 400
    assert "Dozwolone formaty" in str(response.data["file"])


def test_document_rejects_too_big_file(api_client, login_as, edition):
    login_as(MENTOR)
    big = SimpleUploadedFile("duzy.pdf", b"x" * (4 * 1024 * 1024 + 1))

    response = api_client.post(
        url(edition, "documents/"), {"file": big}, format="multipart"
    )

    assert response.status_code == 400
    assert "4 MB" in str(response.data["file"])


def test_replace_and_delete_document(
    api_client, login_as, edition, django_capture_on_commit_callbacks
):
    login_as(MENTOR)
    document = create_document(edition, pdf())
    storage, old_name = document.file.storage, document.file.name
    document_url = url(edition, f"documents/{document.id}/")

    replaced = api_client.post(
        f"{document_url}file/", {"file": pdf("nowy.pdf")}, format="multipart"
    )
    document.refresh_from_db()
    new_name = document.file.name
    with django_capture_on_commit_callbacks(execute=True):
        deleted = api_client.delete(document_url)

    assert replaced.status_code == 200
    assert not storage.exists(old_name)
    assert deleted.status_code == 204
    assert not storage.exists(new_name)
    assert not Document.objects.exists()


def test_reorder_documents(api_client, login_as, edition):
    login_as(MENTOR)
    first = create_document(edition, pdf("a.pdf"))
    second = create_document(edition, pdf("b.pdf"))

    response = api_client.post(
        url(edition, "documents/order/"), {"ids": [second.id, first.id]}, "json"
    )

    assert response.status_code == 204
    assert list(edition.documents.values_list("name", flat=True)) == ["b", "a"]


def test_mentor_manages_mentors(api_client, login_as, edition, application):
    login_as(MENTOR)

    created = api_client.post(
        url(edition, "mentors/"),
        {"first_name": "Marta", "last_name": "Lis", "capacity": 2},
        format="json",
    )
    mentor = Mentor.objects.get()
    choose_mentor(application, mentor.id)
    mentor_url = url(edition, f"mentors/{mentor.id}/")
    details = api_client.get(mentor_url)
    edited = api_client.patch(mentor_url, {"section": "Frontend"}, format="json")
    listed = api_client.get(url(edition, "mentors/"))

    assert created.status_code == 201
    assert created.data["taken"] == 0
    assert details.data["mentees"][0]["email"] == "ola@example.com"
    assert edited.data["section"] == "Frontend"
    assert listed.data[0]["taken"] == 1


@pytest.mark.parametrize("capacity", [0, 13])
def test_mentor_capacity_limits(api_client, login_as, edition, capacity):
    login_as(MENTOR)

    response = api_client.post(
        url(edition, "mentors/"),
        {"first_name": "Marta", "last_name": "Lis", "capacity": capacity},
        format="json",
    )

    assert response.status_code == 400
    assert "capacity" in response.data


def test_mentor_photo_upload_and_delete(api_client, login_as, edition):
    login_as(MENTOR)
    mentor = make_mentor(edition)
    photo_url = url(edition, f"mentors/{mentor.id}/photo/")

    uploaded = api_client.post(photo_url, {"photo": png()}, format="multipart")
    mentor.refresh_from_db()
    storage, name = mentor.photo.storage, mentor.photo.name
    removed = api_client.delete(photo_url)

    assert uploaded.status_code == 200
    assert uploaded.data["photo_url"] is not None
    assert removed.data["photo_url"] is None
    assert not storage.exists(name)


def test_mentor_photo_must_be_image(api_client, login_as, edition):
    login_as(MENTOR)
    mentor = make_mentor(edition)

    response = api_client.post(
        url(edition, f"mentors/{mentor.id}/photo/"),
        {"photo": pdf()},
        format="multipart",
    )

    assert response.status_code == 400


def test_delete_mentor(api_client, login_as, edition):
    login_as(MENTOR)
    mentor = make_mentor(edition)
    mentor.photo.save("marta.png", ContentFile(b"png"))

    response = api_client.delete(url(edition, f"mentors/{mentor.id}/"))

    assert response.status_code == 204
    assert not Mentor.objects.exists()


def test_team_sees_candidate_tasks(api_client, login_as, edition, application):
    login_as(OBSERVER)
    task = create_task(edition, name="Slack")
    complete_task(application, task)

    response = api_client.get(url(edition, f"applications/{application.id}/tasks/"))

    assert response.status_code == 200
    assert response.data == [
        {"id": task.id, "name": "Slack", "description": None, "completed": True}
    ]


def test_candidate_ticks_and_unticks_task(candidate_client, edition, application):
    task = create_task(edition, name="Slack")
    completion_url = candidate_url(application, f"tasks/{task.id}/completion/")

    ticked = candidate_client.put(completion_url)
    after_tick = candidate_client.get(candidate_url(application, "tasks/"))
    unticked = candidate_client.delete(completion_url)
    after_untick = candidate_client.get(candidate_url(application, "tasks/"))

    assert ticked.status_code == 204
    assert after_tick.data[0]["completed"] is True
    assert unticked.status_code == 204
    assert after_untick.data[0]["completed"] is False


def test_candidate_cannot_tick_task_from_other_edition(
    candidate_client, edition, application
):
    response = candidate_client.put(candidate_url(application, "tasks/999/completion/"))

    assert response.status_code == 404


def test_candidate_reads_faq_and_documents(candidate_client, edition, application):
    create_faq_question(edition, question="Gdzie?", answer="W sali 101")
    create_document(edition, pdf("regulamin.pdf"))

    faq = candidate_client.get(candidate_url(application, "faq/"))
    documents = candidate_client.get(candidate_url(application, "documents/"))

    assert faq.data[0]["answer"] == "W sali 101"
    assert documents.data[0]["name"] == "regulamin"


def test_candidate_chooses_mentor(candidate_client, edition, application):
    mentor = make_mentor(edition)

    listed = candidate_client.get(candidate_url(application, "mentors/"))
    chosen = candidate_client.post(
        candidate_url(application, "mentors/"), {"mentor_id": mentor.id}, "json"
    )
    again = candidate_client.post(
        candidate_url(application, "mentors/"), {"mentor_id": mentor.id}, "json"
    )

    assert listed.data[0]["is_selected"] is False
    assert chosen.status_code == 200
    assert chosen.data[0]["is_selected"] is True
    assert chosen.data[0]["taken"] == 1
    assert again.status_code == 400


def test_onboarding_is_closed_before_acceptance(api_client, make_application, user):
    application = make_application(user)
    api_client.force_authenticate(user)

    response = api_client.get(candidate_url(application, "tasks/"))

    assert response.status_code == 403
    assert response.data["detail"] == (
        "Wdrożenie otworzy się dla Ciebie po przyjęciu do organizacji."
    )


def test_other_user_cannot_see_onboarding(api_client, application, user):
    api_client.force_authenticate(user)

    response = api_client.get(candidate_url(application, "faq/"))

    assert response.status_code == 404
