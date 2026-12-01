from datetime import time, timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.models import User
from organizations.models import Role
from recruitment.models import ApplicationStatus, Availability, Interview
from recruitment.services import (
    cancel_interview,
    create_interview,
    create_interview_template,
    get_applications_to_schedule,
    is_on_grid,
    schedule_interview,
    set_availability,
    set_interview_days,
)

pytestmark = pytest.mark.django_db

INTERVIEW = ApplicationStatus.Name.INTERVIEW
RECRUITER = Role.Name.RECRUITER


def in_days(days):
    return timezone.localdate() + timedelta(days=days)


def slot(day, start, end):
    return {"date": day, "start_time": start, "end_time": end}


@pytest.fixture
def day(edition):
    day = in_days(7)
    set_interview_days(edition, [day, in_days(8)], "Spotkanie na Teams")
    return day


@pytest.fixture
def application(make_application):
    candidate = User.objects.create_user(
        email="ola@example.com", first_name="Ola", last_name="Zielińska"
    )
    return make_application(candidate, INTERVIEW)


@pytest.fixture
def template(edition):
    return create_interview_template(edition, "Rozmowa techniczna")


@pytest.fixture
def available(application, day):
    set_availability(application, [slot(day, time(10, 0), time(12, 0))])
    return application


def book(application, membership, day, template, start=time(10, 0)):
    end = time(start.hour + 1, start.minute)
    return schedule_interview(
        application,
        membership,
        {**slot(day, start, end), "template_id": template.id},
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (time(8, 0), True),
        (time(20, 0), True),
        (time(12, 45), True),
        (time(7, 45), False),
        (time(20, 15), False),
        (time(12, 10), False),
        (time(12, 15, 30), False),
    ],
)
def test_is_on_grid(value, expected):
    assert is_on_grid(value) is expected


def test_set_interview_days_saves_days_and_info(edition, day):
    edition.refresh_from_db()

    assert set(edition.interview_days.values_list("date", flat=True)) == {
        day,
        in_days(8),
    }
    assert edition.interview_info == "Spotkanie na Teams"


def test_removing_day_deletes_availability_on_that_day(edition, day, application):
    set_availability(
        application,
        [slot(day, time(9, 0), time(10, 0)), slot(in_days(8), time(9, 0), time(10, 0))],
    )

    set_interview_days(edition, [in_days(8)], "   ")

    edition.refresh_from_db()
    assert list(application.availabilities.values_list("date", flat=True)) == [
        in_days(8)
    ]
    assert edition.interview_info is None


def test_set_availability_replaces_previous_slots(application, day):
    set_availability(application, [slot(day, time(9, 0), time(10, 0))])

    set_availability(application, [slot(day, time(14, 0), time(15, 30))])

    saved = Availability.objects.get()
    assert (saved.start_time, saved.end_time) == (time(14, 0), time(15, 30))


def test_set_availability_rejects_day_without_interviews(application, day):
    with pytest.raises(ValidationError) as error:
        set_availability(application, [slot(in_days(9), time(9, 0), time(10, 0))])

    assert "dni rozmów" in str(error.value.detail["slots"])


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (time(7, 0), time(9, 0)),
        (time(9, 10), time(10, 0)),
        (time(11, 0), time(10, 0)),
    ],
)
def test_set_availability_rejects_wrong_hours(application, day, start, end):
    with pytest.raises(ValidationError) as error:
        set_availability(application, [slot(day, start, end)])

    assert "8:00 a 20:00" in str(error.value.detail["slots"])


def test_schedule_interview_books_term_and_sends_mail(
    available, day, template, make_member, mailoutbox
):
    recruiter = make_member(RECRUITER)

    interview = book(available, recruiter, day, template)

    assert interview.date == day
    assert (interview.start_time, interview.end_time) == (time(10, 0), time(11, 0))
    assert list(interview.interviewers.all()) == [recruiter]
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == "Termin rozmowy - Koło Testowe"
    assert "Spotkanie na Teams" in mailoutbox[0].body


def test_schedule_interview_uses_pending_interview(
    available, day, template, make_member
):
    pending = create_interview(available, template.id)

    interview = schedule_interview(
        available, make_member(RECRUITER), slot(day, time(11, 0), time(12, 0))
    )

    assert interview.id == pending.id
    assert Interview.objects.count() == 1


def test_schedule_interview_needs_template_without_pending_interview(
    available, day, make_member
):
    with pytest.raises(ValidationError) as error:
        schedule_interview(
            available, make_member(RECRUITER), slot(day, time(10, 0), time(11, 0))
        )

    assert error.value.detail["template_id"] == "Wybierz szablon rozmowy."


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (time(9, 0), time(10, 0)),
        (time(11, 30), time(12, 30)),
        (time(10, 10), time(11, 0)),
    ],
)
def test_schedule_interview_must_fit_availability(
    available, day, template, make_member, start, end
):
    with pytest.raises(ValidationError) as error:
        schedule_interview(
            available,
            make_member(RECRUITER),
            {**slot(day, start, end), "template_id": template.id},
        )

    assert "dostępności kandydata" in str(error.value.detail["start_time"])


def test_schedule_interview_rejects_past_date(available, template, make_member):
    with pytest.raises(ValidationError) as error:
        schedule_interview(
            available,
            make_member(RECRUITER),
            {**slot(in_days(-1), time(10, 0), time(11, 0)), "template_id": template.id},
        )

    assert error.value.detail["date"] == "Nie można umówić rozmowy w przeszłości."


def test_schedule_interview_only_once(available, day, template, make_member):
    recruiter = make_member(RECRUITER)
    book(available, recruiter, day, template)

    with pytest.raises(ValidationError) as error:
        book(available, recruiter, day, template, start=time(11, 0))

    assert error.value.detail["detail"] == "Ten kandydat ma już umówioną rozmowę."


def test_schedule_interview_needs_interview_status(
    make_application, user, day, template, make_member
):
    application = make_application(user)

    with pytest.raises(ValidationError) as error:
        book(application, make_member(RECRUITER), day, template)

    assert error.value.detail["detail"] == "Ten kandydat nie ma statusu Rozmowa."


def test_cancel_interview_frees_term_and_notifies_everyone(
    available, day, template, make_member, mailoutbox
):
    interview = book(available, make_member(RECRUITER), day, template)
    mailoutbox.clear()

    cancel_interview(available)

    interview.refresh_from_db()
    assert interview.date is None
    assert [mail.to for mail in mailoutbox] == [
        ["ola@example.com"],
        ["recruiter@example.com"],
    ]
    assert mailoutbox[1].subject == "Rozmowa odwołana - Ola Zielińska"


def test_cancel_without_interview_fails(available):
    with pytest.raises(ValidationError) as error:
        cancel_interview(available)

    assert error.value.detail["detail"] == "Nie masz umówionej rozmowy."


def test_applications_to_schedule_shows_only_waiting_candidates(
    edition, available, day, template, make_member, make_application
):
    no_slots = make_application(
        User.objects.create_user(email="piotr@example.com"), INTERVIEW
    )
    booked = make_application(
        User.objects.create_user(email="ewa@example.com"), INTERVIEW
    )
    set_availability(booked, [slot(day, time(10, 0), time(12, 0))])
    book(booked, make_member(RECRUITER), day, template)
    create_interview(available, template.id)

    result = list(get_applications_to_schedule(edition))

    assert result == [available]
    assert no_slots not in result
    assert result[0].pending_interviews[0].template == template


def days_url(edition):
    return f"/api/editions/{edition.id}/interview-days/"


def test_recruiter_sets_interview_days(api_client, login_as, edition):
    login_as(RECRUITER)
    dates = [str(in_days(3)), str(in_days(4))]

    saved = api_client.put(
        days_url(edition), {"dates": dates, "info": "Sala 101"}, format="json"
    )
    read = api_client.get(days_url(edition))

    assert saved.status_code == 200
    assert sorted(read.data["dates"]) == dates
    assert read.data["info"] == "Sala 101"


def test_mentor_cannot_set_interview_days(api_client, login_as, edition):
    login_as(Role.Name.MENTOR)

    response = api_client.put(days_url(edition), {"dates": []}, format="json")

    assert response.status_code == 403


def availability_url(application, suffix="availability/"):
    return f"/api/me/applications/{application.id}/{suffix}"


def test_candidate_reads_and_saves_availability(api_client, application, day):
    api_client.force_authenticate(application.user)
    body = {"slots": [{"date": str(day), "start_time": "10:00", "end_time": "11:15"}]}

    saved = api_client.put(availability_url(application), body, format="json")
    read = api_client.get(availability_url(application))

    assert saved.status_code == 200
    assert read.data["days"] == [str(day), str(in_days(8))]
    assert read.data["info"] == "Spotkanie na Teams"
    assert read.data["slots"] == [
        {"date": str(day), "start_time": "10:00", "end_time": "11:15"}
    ]
    assert read.data["interview"] is None


def test_candidate_without_invitation_cannot_give_availability(
    api_client, make_application, user, day
):
    application = make_application(user)
    api_client.force_authenticate(user)

    response = api_client.put(
        availability_url(application), {"slots": []}, format="json"
    )

    assert response.status_code == 403
    assert response.data["detail"] == (
        "Dostępność podasz, gdy dostaniesz zaproszenie na rozmowę."
    )


def test_candidate_with_booked_interview_cannot_change_availability(
    api_client, available, day, template, make_member
):
    book(available, make_member(RECRUITER), day, template)
    api_client.force_authenticate(available.user)

    response = api_client.put(availability_url(available), {"slots": []}, format="json")

    assert response.status_code == 403
    assert "Odwołaj ją" in response.data["detail"]


def test_other_user_cannot_see_availability(api_client, application, user):
    api_client.force_authenticate(user)

    response = api_client.get(availability_url(application))

    assert response.status_code in (403, 404)


def test_candidate_cancels_interview(api_client, available, day, template, make_member):
    book(available, make_member(RECRUITER), day, template)
    api_client.force_authenticate(available.user)

    response = api_client.post(availability_url(available, "interview/cancel/"))

    assert response.status_code == 200
    assert response.data["interview"] is None


def test_recruiter_schedules_from_list(
    api_client, login_as, edition, available, day, template
):
    login_as(RECRUITER)

    waiting = api_client.get(f"/api/editions/{edition.id}/to-schedule/")
    booked = api_client.post(
        f"/api/editions/{edition.id}/applications/{available.id}/schedule/",
        {
            "date": str(day),
            "start_time": "10:00",
            "end_time": "11:00",
            "template_id": template.id,
        },
        format="json",
    )
    scheduled = api_client.get(
        f"/api/editions/{edition.id}/scheduled-interviews/", {"mine": "true"}
    )

    assert [item["id"] for item in waiting.data] == [available.id]
    assert booked.status_code == 200
    assert booked.data["interviewers"][0]["email"] == "recruiter@example.com"
    assert [item["application_id"] for item in scheduled.data] == [available.id]
