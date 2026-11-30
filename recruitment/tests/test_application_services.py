from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils import timezone

from accounts.models import User
from organizations.models import Edition, Role
from recruitment.models import (
    Answer,
    Application,
    ApplicationStatus,
    Form,
    QuestionType,
    Rating,
)
from recruitment.services import (
    change_status,
    create_note,
    delete_application,
    delete_expired_editions,
    get_application_details,
    get_candidate_applications,
    list_applications,
    list_notes,
    list_ratings,
    rate_application,
)

pytestmark = pytest.mark.django_db

NEW = ApplicationStatus.Name.NEW
INTERVIEW = ApplicationStatus.Name.INTERVIEW
ACCEPTED = ApplicationStatus.Name.ACCEPTED
REJECTED = ApplicationStatus.Name.REJECTED


def make_candidate(email, first_name="Ola", last_name="Zielińska"):
    return User.objects.create_user(
        email=email, first_name=first_name, last_name=last_name
    )


@pytest.fixture
def candidates(make_application):
    ola = make_application(make_candidate("ola@example.com", "Ola", "Zielińska"))
    piotr = make_application(
        make_candidate("piotr@example.com", "Piotr", "Adamski"), INTERVIEW
    )
    ewa = make_application(make_candidate("ewa@example.com", "Ewa", "Zielińska"))
    return ola, piotr, ewa


def ids(applications):
    return [application.id for application in applications]


def test_list_applications_shows_oldest_first(edition, candidates):
    ola, piotr, ewa = candidates

    assert ids(list_applications(edition)) == [ola.id, piotr.id, ewa.id]


def test_list_applications_filters_by_status(edition, candidates):
    _, piotr, _ = candidates

    assert ids(list_applications(edition, status=INTERVIEW)) == [piotr.id]


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("zielińska", ["ola", "ewa"]),
        ("ola zielińska", ["ola"]),
        ("piotr@example", ["piotr"]),
        ("nikt", []),
    ],
)
def test_list_applications_searches_by_person(edition, candidates, search, expected):
    by_name = {"ola": candidates[0].id, "piotr": candidates[1].id}
    by_name["ewa"] = candidates[2].id

    result = ids(list_applications(edition, search=search))

    assert result == [by_name[name] for name in expected]


def test_list_applications_orders_by_name(edition, candidates):
    ola, piotr, ewa = candidates

    assert ids(list_applications(edition, ordering="name")) == [
        piotr.id,
        ewa.id,
        ola.id,
    ]


def test_list_applications_orders_by_rating_with_unrated_last(
    edition, candidates, make_member
):
    ola, piotr, ewa = candidates
    recruiter = make_member(Role.Name.RECRUITER)
    rate_application(ola, recruiter, 2)
    rate_application(ewa, recruiter, 5)

    result = list_applications(edition, ordering="-rating")

    assert ids(result) == [ewa.id, ola.id, piotr.id]
    assert result[0].rating_average == 5
    assert result[0].rating_count == 1


def test_list_applications_ignores_unknown_ordering(edition, candidates):
    assert ids(list_applications(edition, ordering="hacker")) == ids(candidates)


def test_list_applications_skips_other_editions(edition, candidates, user):
    other = Edition.objects.create(organization=edition.organization, name="Stara")
    other_form = Form.objects.create(edition=other, title="Stara", slug="stara")
    Application.objects.create(
        user=user, form=other_form, status=ApplicationStatus.objects.get(name=NEW)
    )

    assert ids(list_applications(edition)) == ids(candidates)


def test_get_application_details_includes_answers(edition, form, make_application):
    application = make_application(make_candidate("ola@example.com"))

    details = get_application_details(edition).get(id=application.id)

    assert list(details.answers.all()) == []
    assert details.rating_count == 0


def test_get_candidate_applications_returns_only_own(make_application, user):
    own = make_application(user)
    make_application(make_candidate("ola@example.com"))

    assert ids(get_candidate_applications(user)) == [own.id]


def test_change_status_to_accepted_sets_date_and_sends_mail(
    make_application, user, mailoutbox
):
    application = make_application(user)

    change_status(application, ACCEPTED)

    application.refresh_from_db()
    assert application.status.name == ACCEPTED
    assert application.accepted_at is not None
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == [user.email]
    assert "Koło Testowe" in mailoutbox[0].subject


def test_change_status_to_accepted_again_keeps_date_and_sends_no_mail(
    make_application, user, mailoutbox
):
    application = make_application(user)
    change_status(application, ACCEPTED)
    accepted_at = application.accepted_at

    change_status(application, ACCEPTED)

    assert application.accepted_at == accepted_at
    assert len(mailoutbox) == 1


def test_change_status_from_accepted_clears_date(make_application, user):
    application = make_application(user)
    change_status(application, ACCEPTED)

    change_status(application, REJECTED)

    application.refresh_from_db()
    assert application.status.name == REJECTED
    assert application.accepted_at is None


def test_change_status_to_interview_sends_invitation_once(
    make_application, user, mailoutbox
):
    application = make_application(user)

    change_status(application, INTERVIEW)
    change_status(application, INTERVIEW)

    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject.startswith("Zaproszenie na rozmowę")


def test_change_status_to_rejected_sends_no_mail(make_application, user, mailoutbox):
    change_status(make_application(user), REJECTED)

    assert mailoutbox == []


def test_delete_application_removes_candidate_and_files(
    make_application, form, user, django_capture_on_commit_callbacks
):
    application = make_application(user)
    question = form.questions.create(
        type=QuestionType.objects.get(name=QuestionType.Name.FILE),
        text="CV",
        position=1,
    )
    answer = Answer.objects.create(application=application, question=question)
    answer.file.save("cv.pdf", ContentFile(b"cv"))
    user.photo.save("photo.png", ContentFile(b"photo"))
    storage, names = answer.file.storage, [answer.file.name, user.photo.name]

    with django_capture_on_commit_callbacks(execute=True):
        delete_application(application)

    assert not Application.objects.exists()
    assert not User.objects.filter(id=user.id).exists()
    assert not any(storage.exists(name) for name in names)


def test_delete_application_keeps_candidate_with_other_activity(
    make_application, make_member
):
    membership = make_member(Role.Name.RECRUITER)
    application = make_application(membership.user)

    delete_application(application)

    assert not Application.objects.exists()
    assert User.objects.filter(id=membership.user.id).exists()


def make_old(edition, days=800):
    Edition.objects.filter(id=edition.id).update(
        created_at=timezone.now() - timedelta(days=days), is_active=False
    )


def test_delete_expired_editions_removes_old_inactive_edition(
    edition, make_application, user, make_member
):
    make_application(user)
    make_member(Role.Name.RECRUITER)
    make_old(edition)
    Edition.objects.create(
        organization=edition.organization, name="Nabór 2028", is_active=True
    )

    count = delete_expired_editions()

    assert count == 1
    assert not Edition.objects.filter(id=edition.id).exists()
    assert not User.objects.filter(email__endswith="@example.com").exists()


def test_delete_expired_editions_keeps_recent_and_active_editions(edition):
    recent = Edition.objects.create(organization=edition.organization, name="Nowa")
    make_old(recent, days=100)

    assert delete_expired_editions() == 0
    assert Edition.objects.count() == 2


def test_delete_expired_data_command_prints_count(edition, capsys):
    make_old(edition)
    Edition.objects.create(
        organization=edition.organization, name="Nabór 2028", is_active=True
    )

    call_command("delete_expired_data")

    assert "Usunięte edycje: 1" in capsys.readouterr().out


def test_rate_application_saves_and_updates_one_rating(
    make_application, user, make_member
):
    application = make_application(user)
    recruiter = make_member(Role.Name.RECRUITER)

    rate_application(application, recruiter, 3)
    rate_application(application, recruiter, 5)

    rating = Rating.objects.get()
    assert rating.value == 5
    assert list(list_ratings(application)) == [rating]


def test_list_ratings_returns_every_member_in_order(
    make_application, user, make_member
):
    application = make_application(user)
    first = make_member(Role.Name.RECRUITER)
    second = make_member(Role.Name.COORDINATOR)
    rate_application(application, first, 4)
    rate_application(application, second, 2)

    values = [rating.value for rating in list_ratings(application)]

    assert values == [4, 2]


def test_create_note_and_list_notes(make_application, user, make_member):
    application = make_application(user)
    recruiter = make_member(Role.Name.RECRUITER)

    first = create_note(application, recruiter, "Dobra rozmowa")
    second = create_note(application, recruiter, "Zna Pythona")

    assert list(list_notes(application)) == [first, second]
    assert first.membership == recruiter
