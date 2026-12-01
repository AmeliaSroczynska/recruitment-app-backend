from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile

from config.files import (
    MAX_FILE_SIZE,
    RandomFileName,
    delete_files,
    get_file_url,
    replace_file,
    validate_file_size,
    validate_image,
    validate_image_or_document,
)

pytestmark = pytest.mark.django_db


def test_random_file_name_keeps_folder_and_extension():
    name = RandomFileName("users")(None, "Moje Zdjęcie.PNG")

    folder, file_name = name.split("/")
    assert folder == "users"
    assert file_name.endswith(".png")
    assert len(file_name) == len(".png") + 32
    assert "Zdjęcie" not in name


def test_random_file_names_are_different():
    make_name = RandomFileName("documents")

    assert make_name(None, "cv.pdf") != make_name(None, "cv.pdf")


def test_file_size_limit():
    validate_file_size(SimpleNamespace(size=MAX_FILE_SIZE))

    with pytest.raises(ValidationError) as error:
        validate_file_size(SimpleNamespace(size=MAX_FILE_SIZE + 1))

    assert error.value.messages == ["Plik może mieć najwyżej 4 MB."]


@pytest.mark.parametrize("name", ["a.jpg", "a.jpeg", "a.PNG", "a.webp"])
def test_image_extensions_are_allowed(name):
    validate_image(SimpleUploadedFile(name, b"x"))


@pytest.mark.parametrize("name", ["a.pdf", "a.gif", "a.svg"])
def test_other_extensions_are_not_images(name):
    with pytest.raises(ValidationError) as error:
        validate_image(SimpleUploadedFile(name, b"x"))

    assert error.value.messages[0].startswith("Dozwolone formaty:")


@pytest.mark.parametrize("name", ["a.pdf", "a.docx", "a.png"])
def test_documents_and_images_are_allowed(name):
    validate_image_or_document(SimpleUploadedFile(name, b"x"))


def test_executable_is_not_a_document():
    with pytest.raises(ValidationError):
        validate_image_or_document(SimpleUploadedFile("a.exe", b"x"))


def test_get_file_url(user):
    assert get_file_url(user.photo) is None

    user.photo.save("anna.png", ContentFile(b"png"))

    assert get_file_url(user.photo) == default_storage.url(user.photo.name)


def test_replace_file_deletes_old_file(user):
    user.photo.save("old.png", ContentFile(b"old"))
    old_name = user.photo.name

    replace_file(user, "photo", ContentFile(b"new", name="new.png"))

    user.refresh_from_db()
    assert user.photo.name != old_name
    assert default_storage.exists(user.photo.name)
    assert not default_storage.exists(old_name)


def test_replace_file_with_none_clears_field(user):
    user.photo.save("old.png", ContentFile(b"old"))
    old_name = user.photo.name

    replace_file(user, "photo", None)

    user.refresh_from_db()
    assert not user.photo
    assert not default_storage.exists(old_name)


def test_replace_empty_field(user):
    replace_file(user, "photo", ContentFile(b"new", name="new.png"))

    user.refresh_from_db()
    assert default_storage.exists(user.photo.name)


def test_delete_files_removes_every_file():
    names = [
        default_storage.save("a.txt", ContentFile(b"a")),
        default_storage.save("b.txt", ContentFile(b"b")),
    ]
    files = [SimpleNamespace(storage=default_storage, name=name) for name in names]

    delete_files(files)

    assert not any(default_storage.exists(name) for name in names)
