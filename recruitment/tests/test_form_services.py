import pytest
from rest_framework.exceptions import ValidationError

from accounts.models import User
from recruitment.models import Answer, Application, Form, QuestionType
from recruitment.services import (
    DUPLICATE_APPLICATION_MESSAGE,
    create_choice,
    create_question,
    get_or_create_form,
    get_public_questions,
    next_position,
    prepare_answer,
    prepare_answers,
    reorder_questions,
    soft_delete,
    submit_application,
)

pytestmark = pytest.mark.django_db

SHORT_TEXT = QuestionType.Name.SHORT_TEXT
SINGLE_CHOICE = QuestionType.Name.SINGLE_CHOICE
MULTIPLE_CHOICE = QuestionType.Name.MULTIPLE_CHOICE


def question_type(name):
    return QuestionType.objects.get(name=name)


def add_question(form, type_name=SHORT_TEXT, is_required=False, text="Pytanie"):
    return create_question(
        form, type=question_type(type_name), text=text, is_required=is_required
    )


def add_choice_question(form, type_name=SINGLE_CHOICE, is_required=False):
    question = add_question(form, type_name, is_required)
    first = create_choice(question, "Tak")
    second = create_choice(question, "Nie")
    return question, first, second


def submit(form, answers=(), email="kandydat@example.com"):
    return submit_application(
        form, "Ewa", "Kandydatka", email, list(answers), consent=True
    )


def test_get_or_create_form_creates_form_once(edition):
    form = get_or_create_form(edition)

    assert form.title == edition.name
    assert form.slug == "kolo-testowe-nabor-2026"
    assert get_or_create_form(edition) == form
    assert Form.objects.count() == 1


def test_next_position_starts_at_zero_and_counts_up(form):
    assert next_position(form.questions) == 0

    add_question(form)

    assert next_position(form.questions) == 1


def test_create_question_adds_at_the_end(form):
    first = add_question(form)
    second = add_question(form)

    assert (first.position, second.position) == (0, 1)


def test_soft_delete_keeps_question_in_database(form):
    question = add_question(form)

    soft_delete(question)

    question.refresh_from_db()
    assert question.is_deleted is True


def test_reorder_questions_sets_new_order(form):
    first = add_question(form)
    second = add_question(form)

    reorder_questions(form, [second.id, first.id])

    first.refresh_from_db()
    second.refresh_from_db()
    assert (second.position, first.position) == (0, 1)


def test_reorder_questions_requires_every_question_once(form):
    first = add_question(form)
    add_question(form)

    with pytest.raises(ValidationError):
        reorder_questions(form, [first.id])


def test_reorder_questions_ignores_deleted_questions(form):
    first = add_question(form)
    deleted = add_question(form)
    soft_delete(deleted)

    reorder_questions(form, [first.id])

    first.refresh_from_db()
    assert first.position == 0


def test_create_choice_adds_options_in_order(form):
    _, first, second = add_choice_question(form)

    assert (first.position, second.position) == (0, 1)


def test_create_choice_rejects_text_question(form):
    question = add_question(form)

    with pytest.raises(ValidationError):
        create_choice(question, "Tak")


def test_prepare_answer_trims_text(form):
    question = add_question(form)

    assert prepare_answer(question, {"text": "  Lubię Pythona  "}) == (
        "Lubię Pythona",
        [],
    )


def test_prepare_answer_requires_text_for_required_question(form):
    question = add_question(form, is_required=True)

    with pytest.raises(ValidationError):
        prepare_answer(question, {"text": "   "})


def test_prepare_answer_returns_chosen_option(form):
    question, first, _ = add_choice_question(form)

    assert prepare_answer(question, {"choices": [first.id]}) == ("", [first])


def test_prepare_answer_rejects_option_from_other_question(form):
    question, _, _ = add_choice_question(form)
    _, other_choice, _ = add_choice_question(form)

    with pytest.raises(ValidationError) as error:
        prepare_answer(question, {"choices": [other_choice.id]})

    assert error.value.detail[0] == "Wybierz opcję z listy."


def test_prepare_answer_allows_one_option_in_single_choice(form):
    question, first, second = add_choice_question(form)

    with pytest.raises(ValidationError) as error:
        prepare_answer(question, {"choices": [first.id, second.id]})

    assert error.value.detail[0] == "Wybierz jedną opcję."


def test_prepare_answer_allows_many_options_in_multiple_choice(form):
    question, first, second = add_choice_question(form, MULTIPLE_CHOICE)

    _, choices = prepare_answer(question, {"choices": [first.id, second.id]})

    assert choices == [first, second]


def test_prepare_answer_requires_option_for_required_question(form):
    question, _, _ = add_choice_question(form, is_required=True)

    with pytest.raises(ValidationError):
        prepare_answer(question, {"choices": []})


def test_public_questions_hide_deleted_and_empty_choice_questions(form):
    visible = add_question(form)
    deleted = add_question(form)
    soft_delete(deleted)
    add_question(form, SINGLE_CHOICE)
    with_options, first, second = add_choice_question(form)
    soft_delete(second)

    questions = get_public_questions(form)

    assert questions == [visible, with_options]
    assert list(questions[1].choices.all()) == [first]


def test_prepare_answers_collects_all_errors(form):
    first = add_question(form, is_required=True)
    second, _, _ = add_choice_question(form, is_required=True)

    with pytest.raises(ValidationError) as error:
        prepare_answers(form, [])

    assert set(error.value.detail) == {str(first.id), str(second.id)}


def test_prepare_answers_skips_empty_optional_answers(form):
    required = add_question(form, is_required=True)
    add_question(form)

    prepared = prepare_answers(form, [{"question": required.id, "text": "Tak"}])

    assert prepared == [(required, "Tak", [])]


def test_submit_application_saves_answers(form):
    text_question = add_question(form)
    choice_question, first, _ = add_choice_question(form)
    answers = prepare_answers(
        form,
        [
            {"question": text_question.id, "text": "Cześć"},
            {"question": choice_question.id, "choices": [first.id]},
        ],
    )

    application = submit(form, answers)

    assert application.status.name == "new"
    assert application.consent_given_at is not None
    assert application.user.first_name == "Ewa"
    assert Answer.objects.get(question=text_question).text == "Cześć"
    choice_answer = Answer.objects.get(question=choice_question)
    assert list(choice_answer.selected_choices.all()) == [first]


def test_submit_application_keeps_existing_name(form, user):
    submit(form, email=user.email)

    user.refresh_from_db()
    assert (user.first_name, user.last_name) == ("Anna", "Nowak")


def test_submit_application_rejects_second_application(form):
    submit(form)

    with pytest.raises(ValidationError) as error:
        submit(form, email="Kandydat@Example.com")

    assert error.value.detail["email"] == DUPLICATE_APPLICATION_MESSAGE
    assert Application.objects.count() == 1


def test_submit_application_rejects_closed_form(form):
    form.is_accepting_responses = False
    form.save()

    with pytest.raises(ValidationError):
        submit(form)

    assert not User.objects.filter(email="kandydat@example.com").exists()
