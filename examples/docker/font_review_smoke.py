"""Local font review queue and email; database changes are rolled back."""

from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import transaction
from django.test import Client, override_settings
from pebble_language_tools.lang_commands import new_map
from pebble_language_tools.release_policy import font_inputs

from peblate.font_reviews import notify
from peblate.models import FontApproval, FontReviewNotice
from peblate.weblate_adapter import component, component_store, translation_for_code

assert settings.SITE_DOMAIN == "localhost:8088", "Local prototype only"
User = get_user_model()
owner = component()
translation = translation_for_code("fr")
admin = User.objects.get(username="admin")
translator = User.objects.get(username="peblate-translator")
store = component_store(owner)
locale_folder = Path(translation.get_filename()).parent
locale = locale_folder.name
mapping_path = locale_folder / "lang_map.json"
saved_files = {}


def temporary_file(path, data):
    saved_files.setdefault(path, path.read_bytes() if path.exists() else None)
    path.write_bytes(data)


def sent_for(locale):
    return [m for m in mail.outbox if locale in m.subject.split(": ", 1)[1].split(", ")]


queue = "/pebble/publication/fonts/"
try:
    with (
        transaction.atomic(),
        patch("celery.app.task.Task.apply_async"),
        patch("weblate.trans.models.Component.queue_background_task"),
        override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            ADMINS_CONTACT=["fonts@example.test"],
        ),
    ):
        FontApproval.objects.filter(component=owner).delete()
        FontReviewNotice.objects.filter(component=owner).delete()
        mail.outbox = []
        # Built-in fonts never wait for review.
        mapping = store.mapping(
            Path(translation.get_filename()).relative_to(store.root), locale
        )
        mapping["fonts"] = new_map(locale)["fonts"]
        temporary_file(mapping_path, store.encode(mapping))
        notify(owner)
        assert not sent_for(locale)
        assert not FontReviewNotice.objects.filter(locale=locale).exists()

        fixture = Path("/prototype/hebrew-fonts/Heebo-Regular.ttf").read_bytes()
        temporary_file(locale_folder / "review-test-font.ttf", fixture)
        temporary_file(locale_folder / "review-test-license.txt", b"Test license")
        mapping["fonts"][0].update(
            file="review-test-font.ttf",
            license="review-test-license.txt",
            original_name="ReviewTest-Regular.ttf",
        )
        temporary_file(mapping_path, store.encode(mapping))

        # Only maintainers see the queue.
        client = Client()
        client.force_login(translator)
        assert client.get(queue).status_code == 403
        client.force_login(admin)
        response = client.get(queue)
        assert response.status_code == 200
        assert locale.encode() in response.content
        assert b"Never approved" in response.content
        assert b"ReviewTest-Regular.ttf" in response.content
        assert b"fonts@example.test" in response.content
        assert b"Not recorded yet" in response.content
        assert b"Fonts waiting for review" in client.get("/pebble/publication/").content

        # One email per new review, none on repeat runs.
        notify(owner)
        [email] = sent_for(locale)
        assert email.to == ["fonts@example.test"]
        assert "Never approved" in email.body and "ReviewTest-Regular.ttf" in email.body
        assert f"http://localhost:8088/pebble/publication/{locale}/" in email.body
        assert "http://localhost:8088/pebble/publication/fonts/" in email.body
        notice = FontReviewNotice.objects.get(component=owner, locale=locale)
        assert notice.notified_at and notice.state.startswith("new:")
        assert b"Not recorded yet" not in client.get(queue).content
        mail.outbox = []
        notify(owner)
        assert not mail.outbox

        # Approval clears the review and its notice.
        current = font_inputs(locale_folder, mapping)
        FontApproval.objects.create(
            component=owner,
            locale=locale,
            approved_by=admin,
            input_hash=current,
            note="Reviewed",
        )
        assert locale.encode() not in client.get(queue).content
        notify(owner)
        assert not sent_for(locale)
        assert not FontReviewNotice.objects.filter(locale=locale).exists()

        # Changed inputs and a demoted approver each start a new review.
        with patch("peblate.publication.font_inputs", return_value="changed"):
            assert b"changed since the last approval" in client.get(queue).content
            notify(owner)
        assert len(sent_for(locale)) == 1
        mail.outbox = []
        with patch("peblate.publication.is_maintainer", return_value=False):
            notify(owner)
        [email] = sent_for(locale)
        assert "no longer manages this project" in email.body

        # Without any address nothing is sent and the review stays unannounced.
        mail.outbox = []
        FontApproval.objects.filter(component=owner, locale=locale).delete()
        with override_settings(ADMINS_CONTACT=[], ADMINS=[]):
            assert b"No email is sent" in client.get(queue).content
            assert notify(owner) == 0
        assert not mail.outbox
        assert not FontReviewNotice.objects.get(locale=locale).notified_at
        notify(owner)
        assert len(sent_for(locale)) == 1
        transaction.set_rollback(True)
finally:
    for path, original in saved_files.items():
        if original is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(original)
print(
    "PASS: maintainer-only font review queue, contact email once per review, approval, changed fonts, demoted approver and missing contact address"
)
