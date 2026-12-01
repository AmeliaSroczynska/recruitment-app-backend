import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

from accounts.models import User
from onboarding.models import Document, Mentor, TaskCompletion
from onboarding.services import (
    choose_mentor,
    complete_task,
    create_document,
    create_faq_question,
    create_mentor,
    create_task,
    delete_document,
    delete_mentor,
    get_candidate_tasks,
    get_mentors,
    reorder,
    uncomplete_task,
)
from organizations.models import Edition
from recruitment.models import ApplicationStatus

pytestmark = pytest.mark.django_db

ACCEPTED = ApplicationStatus.Name.ACCEPTED


def make_mentor(edition, capacity=1, first_name="Marta"):
    return create_mentor(
        edition,
        first_name=first_name,
        last_name="Lis",
        capacity=capacity,
        section="Backend",
        free_time="Środy",
        how_can_help="Django",
    )


def accepted(make_application, email="ola@example.com"):
    candidate = User.objects.create_user(
        email=email, first_name="Ola", last_name="Zielińska"
    )
    return make_application(candidate, ACCEPTED)


def test_create_task_goes_to_the_end(edition):
    first = create_task(edition, name="Slack")
    second = create_task(edition, name="Szkolenie", description="Online")

    assert (first.position, second.position) == (0, 1)
    assert second.description == "Online"


def test_create_faq_question_goes_to_the_end(edition):
    create_faq_question(edition, question="Gdzie?", answer="W sali 101")
    question = create_faq_question(edition, question="Kiedy?", answer="We wtorek")

    assert question.position == 1


def test_reorder_sets_new_positions(edition):
    first = create_task(edition, name="A")
    second = create_task(edition, name="B")
    third = create_task(edition, name="C")

    reorder(edition.tasks.all(), [third.id, first.id, second.id])

    names = list(edition.tasks.order_by("position").values_list("name", flat=True))
    assert names == ["C", "A", "B"]


@pytest.mark.parametrize("change", ["missing", "repeated", "foreign"])
def test_reorder_needs_every_item_once(edition, change):
    first = create_task(edition, name="A")
    second = create_task(edition, name="B")
    ids = {
        "missing": [first.id],
        "repeated": [first.id, first.id],
        "foreign": [first.id, second.id + 100],
    }[change]

    with pytest.raises(ValidationError) as error:
        reorder(edition.tasks.all(), ids)

    assert error.value.detail["ids"] == (
        "Lista musi zawierać każdy element dokładnie raz."
    )


def test_create_document_takes_name_from_file(edition):
    document = create_document(
        edition, SimpleUploadedFile("regulamin.pdf", b"pdf"), "  "
    )

    assert document.name == "regulamin"
    assert document.position == 0


def test_create_document_uses_given_name_and_cuts_it(edition):
    named = create_document(
        edition, SimpleUploadedFile("a.pdf", b"pdf"), " Regulamin koła "
    )
    long = create_document(edition, SimpleUploadedFile("b.pdf", b"pdf"), "x" * 300)

    assert named.name == "Regulamin koła"
    assert len(long.name) == 200
    assert long.position == 1


def test_delete_document_removes_file(edition, django_capture_on_commit_callbacks):
    document = create_document(edition, SimpleUploadedFile("plan.pdf", b"pdf"))
    storage, name = document.file.storage, document.file.name

    with django_capture_on_commit_callbacks(execute=True):
        delete_document(document)

    assert not Document.objects.exists()
    assert not storage.exists(name)


def test_delete_mentor_removes_photo(edition, django_capture_on_commit_callbacks):
    mentor = make_mentor(edition)
    mentor.photo.save("marta.png", ContentFile(b"png"))
    storage, name = mentor.photo.storage, mentor.photo.name

    with django_capture_on_commit_callbacks(execute=True):
        delete_mentor(mentor)

    assert not Mentor.objects.exists()
    assert not storage.exists(name)


def test_delete_mentor_without_photo(edition):
    delete_mentor(make_mentor(edition))

    assert not Mentor.objects.exists()


def test_get_mentors_counts_taken_places(edition, make_application):
    busy = make_mentor(edition, capacity=2)
    free = make_mentor(edition, first_name="Kuba")
    choose_mentor(accepted(make_application), busy.id)

    mentors = list(get_mentors(edition))

    assert mentors == [busy, free]
    assert [mentor.taken for mentor in mentors] == [1, 0]


def test_choose_mentor_saves_choice(edition, make_application):
    mentor = make_mentor(edition)
    application = accepted(make_application)

    choose_mentor(application, mentor.id)

    application.refresh_from_db()
    assert application.mentor == mentor


def test_choose_mentor_only_once(edition, make_application):
    application = accepted(make_application)
    choose_mentor(application, make_mentor(edition, capacity=5).id)

    with pytest.raises(ValidationError) as error:
        choose_mentor(application, make_mentor(edition, first_name="Kuba").id)

    assert error.value.detail["mentor_id"] == "Masz już wybranego mentora."


def test_choose_mentor_without_free_places(edition, make_application):
    mentor = make_mentor(edition, capacity=1)
    choose_mentor(accepted(make_application), mentor.id)

    with pytest.raises(ValidationError) as error:
        choose_mentor(accepted(make_application, "piotr@example.com"), mentor.id)

    assert error.value.detail["mentor_id"] == "Ten mentor nie ma już wolnych miejsc."


def test_choose_mentor_from_other_edition(edition, make_application):
    other = Edition.objects.create(organization=edition.organization, name="Stara")

    with pytest.raises(ValidationError) as error:
        choose_mentor(accepted(make_application), make_mentor(other).id)

    assert error.value.detail["mentor_id"] == "Nie ma takiego mentora."


def test_candidate_tasks_show_completion(edition, make_application):
    application = accepted(make_application)
    slack = create_task(edition, name="Slack")
    create_task(edition, name="Szkolenie")

    complete_task(application, slack)
    complete_task(application, slack)

    tasks = get_candidate_tasks(application).order_by("position")
    assert [task.completed for task in tasks] == [True, False]
    assert TaskCompletion.objects.count() == 1


def test_uncomplete_task(edition, make_application):
    application = accepted(make_application)
    task = create_task(edition, name="Slack")
    complete_task(application, task)

    uncomplete_task(application, task)
    uncomplete_task(application, task)

    assert not get_candidate_tasks(application).get().completed
