from datetime import date, time

import pytest
from rest_framework.exceptions import ValidationError

from accounts.models import User
from organizations.models import Edition, Role
from recruitment.models import Interview, InterviewAnswer, InterviewTemplate
from recruitment.services import (
    create_interview,
    create_interview_question,
    create_interview_template,
    get_interview_answers,
    get_interview_templates,
    list_edition_interviews,
    list_scheduled_interviews,
    save_interview_answer,
    set_interviewers,
    soft_delete,
)

pytestmark = pytest.mark.django_db

RECRUITER = Role.Name.RECRUITER
COORDINATOR = Role.Name.COORDINATOR
MENTOR = Role.Name.MENTOR
OBSERVER = Role.Name.OBSERVER


@pytest.fixture
def template(edition):
    template = create_interview_template(edition, "Rozmowa techniczna")
    create_interview_question(template, "Opowiedz o projekcie")
    create_interview_question(template, "Co chcesz robić?")
    return template


@pytest.fixture
def application(make_application):
    candidate = User.objects.create_user(
        email="ola@example.com", first_name="Ola", last_name="Zielińska"
    )
    return make_application(candidate)


@pytest.fixture
def interview(application, template):
    return create_interview(application, template.id)


def test_templates_count_only_visible_questions(edition, template):
    soft_delete(template.questions.first())
    create_interview_template(edition, "Pusty szablon")

    templates = list(get_interview_templates(edition))

    assert [item.name for item in templates] == ["Rozmowa techniczna", "Pusty szablon"]
    assert [item.question_count for item in templates] == [1, 0]


def test_deleted_template_is_hidden(edition, template):
    soft_delete(template)

    assert list(get_interview_templates(edition)) == []


def test_new_question_goes_to_the_end(template):
    question = create_interview_question(template, "Pytanie na koniec")

    assert question.position == 2


def test_create_interview_uses_template(interview, template):
    assert interview.template == template
    assert interview.date is None


def test_create_interview_rejects_deleted_template(application, template):
    soft_delete(template)

    with pytest.raises(ValidationError) as error:
        create_interview(application, template.id)

    assert error.value.detail["template_id"] == "Nie ma takiego szablonu."


def test_create_interview_rejects_template_from_other_edition(application, edition):
    other = Edition.objects.create(organization=edition.organization, name="Stara")
    foreign = create_interview_template(other, "Obcy szablon")

    with pytest.raises(ValidationError):
        create_interview(application, foreign.id)


def test_set_interviewers_accepts_recruiters_and_coordinators(
    interview, edition, make_member
):
    recruiter = make_member(RECRUITER)
    coordinator = make_member(COORDINATOR)

    set_interviewers(interview, edition, [recruiter.id, coordinator.id])

    assert set(interview.interviewers.all()) == {recruiter, coordinator}


@pytest.mark.parametrize("role_name", [MENTOR, OBSERVER])
def test_set_interviewers_rejects_other_roles(
    interview, edition, make_member, role_name
):
    member = make_member(role_name)

    with pytest.raises(ValidationError) as error:
        set_interviewers(interview, edition, [member.id])

    assert "rekruterzy i koordynatorzy" in str(error.value.detail["membership_ids"])


def test_set_interviewers_ignores_repeated_ids(interview, edition, make_member):
    recruiter = make_member(RECRUITER)

    set_interviewers(interview, edition, [recruiter.id, recruiter.id])

    assert list(interview.interviewers.all()) == [recruiter]


def test_interview_answers_list_every_question(interview):
    rows = get_interview_answers(interview)

    assert [row["text"] for row in rows] == ["Opowiedz o projekcie", "Co chcesz robić?"]
    assert all(row["note"] is None and row["score"] is None for row in rows)


def test_save_interview_answer_trims_note_and_updates(interview, template):
    question = template.questions.first()

    save_interview_answer(interview, question, {"note": "  Dobrze  ", "score": 4})
    row = save_interview_answer(interview, question, {"note": "   "})

    assert row == {
        "question_id": question.id,
        "text": "Opowiedz o projekcie",
        "note": None,
        "score": 4,
    }
    assert InterviewAnswer.objects.count() == 1


def test_deleted_question_with_answer_stays_in_interview(interview, template):
    answered, unanswered = template.questions.order_by("position")
    save_interview_answer(interview, answered, {"score": 5})
    soft_delete(answered)
    soft_delete(unanswered)

    rows = get_interview_answers(interview)

    assert [row["question_id"] for row in rows] == [answered.id]


def schedule(interview, day, start):
    interview.date = day
    interview.start_time = start
    interview.end_time = time(start.hour + 1, start.minute)
    interview.save()


def test_list_edition_interviews_newest_first_and_unscheduled_last(
    application, template, make_application
):
    other = make_application(
        User.objects.create_user(
            email="piotr@example.com", first_name="Piotr", last_name="Adamski"
        )
    )
    unscheduled = create_interview(application, template.id)
    earlier = create_interview(application, template.id)
    later = create_interview(other, template.id)
    schedule(earlier, date(2026, 12, 1), time(10, 0))
    schedule(later, date(2026, 12, 2), time(9, 0))
    edition = application.form.edition

    all_interviews = list(list_edition_interviews(edition))
    found = list(list_edition_interviews(edition, search="adamski"))

    assert all_interviews == [later, earlier, unscheduled]
    assert found == [later]


def test_list_scheduled_interviews_filters_by_interviewer(
    application, template, make_member
):
    recruiter = make_member(RECRUITER)
    unscheduled = create_interview(application, template.id)
    mine = create_interview(application, template.id)
    other = create_interview(application, template.id)
    schedule(mine, date(2026, 12, 2), time(9, 0))
    schedule(other, date(2026, 12, 1), time(9, 0))
    mine.interviewers.set([recruiter])
    edition = application.form.edition

    assert list(list_scheduled_interviews(edition)) == [other, mine]
    assert list(list_scheduled_interviews(edition, recruiter)) == [mine]
    assert unscheduled not in list_scheduled_interviews(edition)


def templates_url(edition, suffix=""):
    return f"/api/editions/{edition.id}/interview-templates/{suffix}"


def test_mentor_reads_templates_but_cannot_create(
    api_client, login_as, edition, template
):
    login_as(MENTOR)

    listed = api_client.get(templates_url(edition))
    created = api_client.post(templates_url(edition), {"name": "Nowy"}, format="json")

    assert listed.status_code == 200
    assert listed.data[0]["question_count"] == 2
    assert created.status_code == 403


def test_recruiter_manages_template(api_client, login_as, edition):
    login_as(RECRUITER)

    created = api_client.post(templates_url(edition), {"name": "Nowy"}, format="json")
    url = templates_url(edition, f"{created.data['id']}/")
    renamed = api_client.patch(url, {"name": "Rozmowa HR"}, format="json")
    deleted = api_client.delete(url)

    assert created.status_code == 201
    assert created.data["questions"] == []
    assert renamed.data["name"] == "Rozmowa HR"
    assert deleted.status_code == 204
    assert api_client.get(url).status_code == 404
    assert InterviewTemplate.objects.filter(is_deleted=True).count() == 1


def test_mentor_cannot_open_template_details(api_client, login_as, edition, template):
    login_as(MENTOR)

    response = api_client.get(templates_url(edition, f"{template.id}/"))

    assert response.status_code == 403


def test_recruiter_manages_template_questions(api_client, login_as, edition, template):
    login_as(RECRUITER)
    url = templates_url(edition, f"{template.id}/questions/")
    first, second = template.questions.order_by("position")

    created = api_client.post(url, {"text": "Ulubiony język?"}, format="json")
    edited = api_client.patch(f"{url}{first.id}/", {"text": "Projekt"}, format="json")
    reordered = api_client.post(
        f"{url}order/",
        {"ids": [created.data["id"], second.id, first.id]},
        format="json",
    )
    deleted = api_client.delete(f"{url}{second.id}/")
    listed = api_client.get(url)

    assert created.status_code == 201
    assert created.data["position"] == 2
    assert edited.data["text"] == "Projekt"
    assert reordered.status_code == 204
    assert deleted.status_code == 204
    assert [item["text"] for item in listed.data] == ["Ulubiony język?", "Projekt"]


def interviews_url(application, suffix=""):
    edition_id = application.form.edition_id
    base = f"/api/editions/{edition_id}/applications/{application.id}/interviews/"
    return base + suffix


def test_member_adds_interview_and_sees_list(
    api_client, login_as, application, template
):
    login_as(MENTOR)

    created = api_client.post(
        interviews_url(application), {"template_id": template.id}, format="json"
    )
    listed = api_client.get(interviews_url(application))

    assert created.status_code == 201
    assert created.data["template_name"] == "Rozmowa techniczna"
    assert created.data["interviewers"] == []
    assert [item["id"] for item in listed.data] == [created.data["id"]]


def test_add_interview_with_unknown_template_fails(api_client, login_as, application):
    login_as(RECRUITER)

    response = api_client.post(
        interviews_url(application), {"template_id": 999}, format="json"
    )

    assert response.status_code == 400
    assert response.data["template_id"] == "Nie ma takiego szablonu."


def test_observer_cannot_add_interview(api_client, login_as, application, template):
    login_as(OBSERVER)

    response = api_client.post(
        interviews_url(application), {"template_id": template.id}, format="json"
    )

    assert response.status_code == 403


def test_set_interviewers_endpoint(
    api_client, login_as, application, interview, make_member
):
    recruiter = login_as(RECRUITER)
    mentor = make_member(MENTOR)
    url = interviews_url(application, f"{interview.id}/interviewers/")

    accepted = api_client.put(url, {"membership_ids": [recruiter.id]}, format="json")
    rejected = api_client.put(url, {"membership_ids": [mentor.id]}, format="json")

    assert accepted.status_code == 200
    assert accepted.data["interviewers"][0]["email"] == "recruiter@example.com"
    assert rejected.status_code == 400


def test_save_and_read_interview_answers(api_client, login_as, application, interview):
    login_as(RECRUITER)
    question = interview.template.questions.first()
    url = interviews_url(application, f"{interview.id}/answers/")

    saved = api_client.patch(
        f"{url}{question.id}/", {"note": "Świetny projekt", "score": 5}, format="json"
    )
    listed = api_client.get(url)

    assert saved.status_code == 200
    assert saved.data["score"] == 5
    assert listed.data[0]["note"] == "Świetny projekt"
    assert listed.data[1]["score"] is None


@pytest.mark.parametrize("score", [0, 6])
def test_interview_score_must_be_between_one_and_five(
    api_client, login_as, application, interview, score
):
    login_as(RECRUITER)
    question = interview.template.questions.first()
    url = interviews_url(application, f"{interview.id}/answers/{question.id}/")

    response = api_client.patch(url, {"score": score}, format="json")

    assert response.status_code == 400


def test_delete_interview(api_client, login_as, application, interview):
    login_as(RECRUITER)

    response = api_client.delete(interviews_url(application, f"{interview.id}/"))

    assert response.status_code == 204
    assert not Interview.objects.exists()


def test_recruiter_lists_and_searches_edition_interviews(
    api_client, login_as, edition, interview
):
    login_as(RECRUITER)
    url = f"/api/editions/{edition.id}/interviews/"

    listed = api_client.get(url)
    found = api_client.get(url, {"search": "nikt"})

    assert listed.data[0]["email"] == "ola@example.com"
    assert listed.data[0]["application_id"] == interview.application_id
    assert found.data == []


def test_mentor_cannot_list_edition_interviews(api_client, login_as, edition):
    login_as(MENTOR)

    response = api_client.get(f"/api/editions/{edition.id}/interviews/")

    assert response.status_code == 403
