"""Token API for automated font review; database changes are rolled back."""

import shutil
from pathlib import Path
from unittest.mock import patch

import polib
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from pebble_language_tools.lang_commands import new_map
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from peblate.models import FontApproval, LanguageJob
from peblate.publication import evidence
from peblate.tasks import job_folder, run_language_job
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
job_ids = []


def temporary_file(path, data):
    saved_files.setdefault(path, path.read_bytes() if path.exists() else None)
    path.write_bytes(data)


def client_for(user):
    client = APIClient()
    token, _ = Token.objects.get_or_create(user=user)
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
    return client


base = "/api/pebble/fonts/"
page = base + locale + "/"
try:
    with (
        transaction.atomic(),
        patch("celery.app.task.Task.apply_async"),
        patch("weblate.trans.models.Component.queue_background_task"),
    ):
        FontApproval.objects.filter(component=owner, locale=locale).delete()
        mapping = store.mapping(
            Path(translation.get_filename()).relative_to(store.root), locale
        )
        mapping["fonts"] = new_map(locale)["fonts"]
        temporary_file(mapping_path, store.encode(mapping))

        # Tokens only; anonymous callers and non-maintainers are refused.
        assert APIClient().get(base).status_code in (401, 403)
        outsider = client_for(translator)
        for route in (base, page):
            assert outsider.get(route).status_code == 403, route
        for route in (page + "build/", page + "approve/"):
            assert outsider.post(route, {}, format="json").status_code == 403, route

        api = client_for(admin)
        # Built-in fonts need no approval.
        data = api.get(page).json()
        assert not data["customFonts"] and data["review"] is None
        assert (
            api.post(
                page + "approve/",
                {
                    "job": "00000000-0000-0000-0000-000000000000",
                    "redistribution": True,
                    "rendering": True,
                    "note": "n/a",
                },
                format="json",
            ).status_code
            == 400
        )

        fixture = Path("/prototype/hebrew-fonts/Heebo-Regular.ttf").read_bytes()
        temporary_file(locale_folder / "api-test-font.ttf", fixture)
        temporary_file(locale_folder / "api-test-license.txt", b"Test license")
        mapping["fonts"][0].update(
            file="api-test-font.ttf",
            license="api-test-license.txt",
            original_name="ApiTest-Regular.ttf",
            license_original_name="OFL.txt",
        )
        temporary_file(mapping_path, store.encode(mapping))

        waiting = api.get(base).json()["reviews"]
        assert any(
            review["locale"] == locale and review["state"].startswith("new")
            for review in waiting
        ), waiting
        data = api.get(page).json()
        assert data["customFonts"] and data["review"]["state"].startswith("new")
        assert data["approval"] is None and data["draft"] is None
        font = data["fonts"][0]
        assert font["font"] == "ApiTest-Regular.ttf" and font["license"] == "OFL.txt"
        response = api.get(font["fontUrl"])
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == fixture
        response = api.get(font["licenseUrl"])
        assert b"".join(response.streaming_content) == b"Test license"
        assert api.get(page + "asset/NOPE/font/").status_code == 404

        # Build a real private draft, as an agent would before reviewing it.
        assert api.get(page + "build/").status_code == 405
        response = api.post(page + "build/", {}, format="json")
        assert response.status_code == 202, response.content
        job = LanguageJob.objects.get(pk=response.json()["id"])
        job_ids.append(job.pk)
        assert api.get(page).json()["latestBuild"]["status"] == "queued"
        assert api.post(page + "build/", {}, format="json").json()["id"] == str(job.pk)
        safe_catalog = polib.POFile()
        safe_catalog.metadata = polib.pofile(translation.get_filename()).metadata
        safe_catalog.metadata["Plural-Forms"] = translation.plural.plural_form
        safe_catalog.append(polib.POEntry(msgid="Hello", msgstr="Bonjour"))
        with patch(
            "peblate.tasks.draft_catalog", return_value=str(safe_catalog).encode()
        ):
            run_language_job.run(str(job.pk))
        job.refresh_from_db()
        assert job.status == "succeeded" and job.report["ok"], (job.error, job.report)
        draft = api.get(page).json()["draft"]
        assert draft["id"] == str(job.pk) and draft["current"] and draft["ok"]
        response = api.get(draft["downloadUrl"])
        assert response.status_code == 200
        assert (
            b"".join(response.streaming_content)
            == (job_folder(job.pk) / "dist" / f"{locale}.pbl").read_bytes()
        )
        # Other maintainers' drafts are not downloadable or approvable by this token.
        assert client_for(translator).get(draft["downloadUrl"]).status_code == 403

        approval = {
            "job": str(job.pk),
            "redistribution": True,
            "rendering": True,
            "accept_gaps": True,
            "accept_unknown": True,
            "note": "Agent review: OFL permits redistribution; rendered draft checked.",
        }
        for field, value in (
            ("redistribution", False),
            ("rendering", "yes"),
            ("note", " "),
            ("job", "not-a-uuid"),
            ("accept_gaps", "true"),
        ):
            response = api.post(
                page + "approve/", {**approval, field: value}, format="json"
            )
            # Weblate reports API validation errors in drf-standardized-errors format.
            assert response.status_code == 400 and field in {
                error["attr"] for error in response.json()["errors"]
            }, (field, response.content)
        response = api.post(
            page + "approve/",
            {**approval, "job": "00000000-0000-0000-0000-000000000000"},
            format="json",
        )
        assert response.status_code == 404
        with patch("peblate.publication_views.font_inputs", return_value="changed"):
            assert (
                api.post(page + "approve/", approval, format="json").status_code == 409
            )
        response = api.post(page + "approve/", approval, format="json")
        assert response.status_code == 200, response.content
        assert response.json()["approvedBy"] == admin.username
        record = evidence(owner, locale)["fontApproval"]
        assert record and record["note"] == approval["note"]
        data = api.get(page).json()
        assert data["review"] is None and data["approval"]["approvedBy"] == "admin"
        assert not any(
            review["locale"] == locale for review in api.get(base).json()["reviews"]
        )
        transaction.set_rollback(True)
finally:
    for path, original in saved_files.items():
        if original is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(original)
    for job_id in job_ids:
        shutil.rmtree(job_folder(job_id), ignore_errors=True)
print(
    "PASS: token font review API: maintainer-only, waiting list, fonts and licenses, private draft build and download, strict approval body, stale-input protection"
)
