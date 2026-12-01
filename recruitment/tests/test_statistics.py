from datetime import time, timedelta

import pytest
from django.utils import timezone

from accounts.models import User
from onboarding.models import Task, TaskCompletion
from organizations.models import Role
from recruitment.models import Application, ApplicationStatus
from recruitment.services import (
    create_interview,
    create_interview_template,
    get_statistics,
    percent,
)

pytestmark = pytest.mark.django_db

NEW = ApplicationStatus.Name.NEW
ACCEPTED = ApplicationStatus.Name.ACCEPTED
REJECTED = ApplicationStatus.Name.REJECTED


def candidate(email, first_name="Ola", last_name="Zielińska"):
    return User.objects.create_user(
        email=email, first_name=first_name, last_name=last_name
    )


def days_ago(days):
    return timezone.now() - timedelta(days=days)


def accept(application, days):
    Application.objects.filter(id=application.id).update(accepted_at=days_ago(days))
    application.refresh_from_db()
    return application


def complete(application, task, days):
    completion = TaskCompletion.objects.create(application=application, task=task)
    TaskCompletion.objects.filter(id=completion.id).update(completed_at=days_ago(days))


@pytest.mark.parametrize(
    ("part", "total", "expected"),
    [(1, 3, 33), (2, 3, 67), (0, 5, 0), (3, 0, 0)],
)
def test_percent(part, total, expected):
    assert percent(part, total) == expected


def test_empty_edition_has_zero_statistics(edition):
    statistics = get_statistics(edition, "all")

    recruitment = statistics["recruitment"]
    onboarding = statistics["onboarding"]
    assert recruitment["applications"] == 0
    assert [status["count"] for status in recruitment["statuses"]] == [0] * 5
    assert onboarding["people"] == 0
    assert onboarding["average_days"] is None
    assert onboarding["tasks_completed_percent"] is None
    assert onboarding["ranking"] == []


def test_recruitment_counts_statuses_and_percents(edition, make_application):
    make_application(candidate("a@example.com"))
    make_application(candidate("b@example.com"), ACCEPTED)
    make_application(candidate("c@example.com"), REJECTED)
    make_application(candidate("d@example.com"), REJECTED)

    recruitment = get_statistics(edition, "all")["recruitment"]

    by_name = {status["name"]: status for status in recruitment["statuses"]}
    assert recruitment["applications"] == 4
    assert recruitment["accepted"] == 1
    assert by_name[REJECTED]["count"] == 2
    assert by_name[REJECTED]["percent"] == 50
    assert by_name[REJECTED]["label"] == "Odrzucony"


def test_recruitment_range_skips_older_applications(edition, make_application):
    old = make_application(candidate("old@example.com"))
    make_application(candidate("new@example.com"))
    Application.objects.filter(id=old.id).update(submitted_at=days_ago(10))

    assert get_statistics(edition, "7")["recruitment"]["applications"] == 1
    assert get_statistics(edition, "30")["recruitment"]["applications"] == 2


def test_interviews_done_counts_only_past_terms(edition, make_application):
    application = make_application(candidate("ola@example.com"))
    template = create_interview_template(edition, "Rozmowa")
    past = create_interview(application, template.id)
    future = create_interview(application, template.id)
    create_interview(application, template.id)
    today = timezone.localdate()
    past.date, past.start_time, past.end_time = (
        today - timedelta(days=1),
        time(10, 0),
        time(11, 0),
    )
    past.save()
    future.date, future.start_time, future.end_time = (
        today + timedelta(days=1),
        time(10, 0),
        time(11, 0),
    )
    future.save()

    assert get_statistics(edition, "all")["recruitment"]["interviews_done"] == 1


@pytest.fixture
def tasks(edition):
    return [
        Task.objects.create(edition=edition, name="Slack", position=0),
        Task.objects.create(edition=edition, name="Szkolenie", position=1),
    ]


def test_onboarding_statistics_and_ranking(edition, make_application, tasks):
    slack, training = tasks
    finished = accept(
        make_application(candidate("ola@example.com", "Ola", "Zielińska"), ACCEPTED), 10
    )
    halfway = accept(
        make_application(candidate("piotr@example.com", "Piotr", "Adamski"), ACCEPTED),
        5,
    )
    make_application(candidate("nowy@example.com"))
    complete(finished, slack, 8)
    complete(finished, training, 6)
    complete(halfway, slack, 1)

    onboarding = get_statistics(edition, "all")["onboarding"]

    assert onboarding["people"] == 2
    assert onboarding["tasks_completed_percent"] == 75
    assert onboarding["average_days"] == 4
    assert [task["percent"] for task in onboarding["tasks"]] == [100, 50]
    ranking = onboarding["ranking"]
    assert [entry["email"] for entry in ranking] == [
        "ola@example.com",
        "piotr@example.com",
    ]
    assert ranking[0]["days"] == 4
    assert ranking[0]["percent"] == 100
    assert ranking[1]["days"] == 5
    assert ranking[1]["completed"] == 1
    assert ranking[1]["total"] == 2


def test_onboarding_without_tasks_has_no_percents(edition, make_application):
    accept(make_application(candidate("ola@example.com"), ACCEPTED), 3)

    onboarding = get_statistics(edition, "all")["onboarding"]

    assert onboarding["people"] == 1
    assert onboarding["tasks_completed_percent"] is None
    assert onboarding["average_days"] == 3
    assert onboarding["ranking"][0]["percent"] is None


def test_onboarding_range_counts_people_accepted_recently(
    edition, make_application, tasks
):
    accept(make_application(candidate("old@example.com"), ACCEPTED), 40)
    accept(make_application(candidate("new@example.com"), ACCEPTED), 2)

    assert get_statistics(edition, "30")["onboarding"]["people"] == 1
    assert get_statistics(edition, "all")["onboarding"]["people"] == 2


def test_ranking_sorts_equal_people_by_name(edition, make_application):
    accept(make_application(candidate("b@example.com", "Ewa", "Nowak"), ACCEPTED), 1)
    accept(make_application(candidate("a@example.com", "Adam", "Nowak"), ACCEPTED), 1)

    ranking = get_statistics(edition, "all")["onboarding"]["ranking"]

    assert [entry["first_name"] for entry in ranking] == ["Adam", "Ewa"]


def statistics_url(edition):
    return f"/api/editions/{edition.id}/statistics/"


def test_observer_reads_statistics(api_client, login_as, edition, make_application):
    login_as(Role.Name.OBSERVER)
    make_application(candidate("ola@example.com"), ACCEPTED)

    response = api_client.get(statistics_url(edition), {"range": "30"})

    assert response.status_code == 200
    assert response.data["range"] == "30"
    assert response.data["recruitment"]["accepted"] == 1


def test_statistics_default_range_is_all(api_client, login_as, edition):
    login_as(Role.Name.MENTOR)

    response = api_client.get(statistics_url(edition))

    assert response.data["range"] == "all"


def test_statistics_reject_unknown_range(api_client, login_as, edition):
    login_as(Role.Name.MENTOR)

    response = api_client.get(statistics_url(edition), {"range": "365"})

    assert response.status_code == 400
    assert "range" in response.data


def test_statistics_require_membership(api_client, user, edition):
    api_client.force_authenticate(user)

    response = api_client.get(statistics_url(edition))

    assert response.status_code in (403, 404)
