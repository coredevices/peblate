# SPDX-FileCopyrightText: 2026 Core Devices LLC
# SPDX-License-Identifier: Apache-2.0

"""Font review for automated reviewers, using Weblate's native API tokens.

An agent with a maintainer's token can do everything the review page offers:
list waiting packs, build a private draft, download the draft, fonts and
licenses, and record the approval. It goes through the same checks as the web
form, so an approval always refers to a draft the approver built from the
current fonts.
"""

import uuid

from django.http import FileResponse, Http404
from django.urls import reverse
from django.utils import timezone
from pebble_language_tools.lang_commands import resolve_font_entries
from pebble_language_tools.release_policy import font_inputs, gaps
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .font_reviews import pending
from .models import LanguageJob
from .publication import evidence, font_review, is_maintainer
from .publication_views import (
    ApprovalError,
    approve_fonts,
    inputs_for_user,
    latest_build,
    open_asset,
    start_build,
)
from .tasks import expire_stalled_jobs, job_folder
from .weblate_adapter import component

MAX_NOTE = 2000


def maintainer(request):
    owner = component()
    if not request.user.is_active or not is_maintainer(request.user, owner):
        raise PermissionDenied(
            "Font review requires project management permission in Weblate."
        )
    return owner


def maintainer_inputs(request, locale):
    maintainer(request)
    return inputs_for_user(request, locale)


def url(request, name, *args):
    return request.build_absolute_uri(reverse(name, args=args))


def characters(points):
    return [f"U+{point:04X} ({chr(point)})" for point in points]


def draft_data(request, job, current_hash):
    return {
        "id": str(job.pk),
        "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
        "expiresAt": job.expires_at.isoformat(),
        "current": bool(job.font_input_hash) and job.font_input_hash == current_hash,
        "ok": bool(job.report and job.report.get("ok")),
        "coverageLanguage": job.coverage_language,
        "missingCharacters": {
            slot: characters(points)
            for slot, points in (gaps(job.report) if job.report else {}).items()
        },
        "unknownBaseline": any(
            issue["code"] == "language_baseline_unknown"
            for issue in (job.report or {}).get("issues", [])
        ),
        "report": job.report,
        "downloadUrl": url(request, "pebble-api-font-draft", job.locale, job.pk)
        if (job_folder(job.pk) / "dist" / f"{job.locale}.pbl").is_file()
        else None,
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def waiting(request):
    """Packs whose custom fonts wait for a maintainer, with why."""
    owner = maintainer(request)
    return Response(
        {
            "reviews": [
                {**review, "url": url(request, "pebble-api-font", review["locale"])}
                for review in pending(owner)
            ]
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def detail(request, locale):
    """Everything a reviewer needs to decide: fonts, licenses, draft and its gaps."""
    owner, store, catalog, translation = maintainer_inputs(request, locale)
    expire_stalled_jobs()
    data = evidence(owner, locale)
    fonts = []
    with store.lock:
        mapping = store.mapping(catalog, locale)
        try:
            current_hash = font_inputs(store.path(catalog.parent), mapping)
        except (ValueError, OSError, KeyError):
            current_hash = None
        for slot, entry in resolve_font_entries(mapping).items():
            if entry.get("file"):
                fonts.append(
                    {
                        "slot": slot,
                        "font": entry.get("original_name", entry["file"]),
                        "license": entry.get("license_original_name"),
                        "pixelHeight": entry.get("pixelHeight"),
                        "fontUrl": url(
                            request, "pebble-api-font-asset", locale, slot, "font"
                        ),
                        "licenseUrl": url(
                            request, "pebble-api-font-asset", locale, slot, "license"
                        ),
                    }
                )
    running = (
        LanguageJob.objects.filter(
            owner=request.user,
            locale=locale,
            translation=translation,
            component=owner if not translation else None,
            operation="build",
        )
        .order_by("-created_at")
        .first()
    )
    draft = latest_build(request.user, owner, translation, locale)
    return Response(
        {
            "locale": locale,
            "kind": data["kind"],
            "customFonts": data["customFonts"],
            "review": font_review(owner, locale),
            "approval": data["fontApproval"],
            "inputHash": current_hash,
            "fonts": fonts,
            "latestBuild": {
                "id": str(running.pk),
                "status": running.status,
                "phase": running.phase,
                "error": running.error,
            }
            if running
            else None,
            "draft": draft_data(request, draft, current_hash) if draft else None,
            "buildUrl": url(request, "pebble-api-font-build", locale),
            "approveUrl": url(request, "pebble-api-font-approve", locale),
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def build(request, locale):
    """Build a private draft of the current fonts; poll the detail until it succeeds."""
    owner, _, _, translation = maintainer_inputs(request, locale)
    coverage = "" if translation else str(request.data.get("coverage_language", ""))
    try:
        job = start_build(request.user, owner, translation, locale, coverage)
    except ApprovalError as error:
        return Response({"detail": str(error)}, status=error.status)
    return Response(
        {
            "id": str(job.pk),
            "status": job.status,
            "url": url(request, "pebble-api-font", locale),
        },
        status=202,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def asset(request, locale, slot, kind):
    _, store, catalog, _ = maintainer_inputs(request, locale)
    resource, filename = open_asset(store, catalog, locale, slot, kind)
    return FileResponse(resource, as_attachment=True, filename=filename)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def draft(request, locale, job_id):
    owner, _, _, translation = maintainer_inputs(request, locale)
    job = LanguageJob.objects.filter(
        pk=job_id,
        owner=request.user,
        locale=locale,
        translation=translation,
        component=owner if not translation else None,
        operation="build",
        status="succeeded",
        expires_at__gt=timezone.now(),
    ).first()
    path = job_folder(job_id) / "dist" / f"{locale}.pbl"
    if job is None or not path.is_file():
        raise Http404("This draft is not available. Build a new draft.")
    return FileResponse(
        path.open("rb"),
        as_attachment=True,
        filename=f"{locale}.pbl",
        content_type="application/octet-stream",
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def approve(request, locale):
    """Approve the fonts of one of the caller's current drafts.

    Body: {"job": draft id, "redistribution": true, "rendering": true,
    "accept_gaps": bool, "accept_unknown": bool, "note": "what was checked"}.
    redistribution and rendering are the reviewer's statements that each license
    permits redistribution and that the draft's rendering was reviewed.
    """
    owner, store, catalog, translation = maintainer_inputs(request, locale)
    body = request.data
    errors = {}
    try:
        job_id = uuid.UUID(str(body.get("job", "")))
    except ValueError:
        errors["job"] = "Give the id of a successful draft."
    for field in ("redistribution", "rendering"):
        if body.get(field) is not True:
            errors[field] = "Must be true."
    note = body.get("note")
    if not isinstance(note, str) or not note.strip() or len(note) > MAX_NOTE:
        errors["note"] = f"Describe what was checked, at most {MAX_NOTE} characters."
    for field in ("accept_gaps", "accept_unknown"):
        if not isinstance(body.get(field, False), bool):
            errors[field] = "Must be a boolean."
    if errors:
        raise ValidationError(errors)
    try:
        approval = approve_fonts(
            request.user,
            owner,
            store,
            catalog,
            translation,
            locale,
            job_id=job_id,
            accept_gaps=body.get("accept_gaps", False),
            accept_unknown=body.get("accept_unknown", False),
            note=note.strip(),
        )
    except ApprovalError as error:
        return Response({"detail": str(error)}, status=error.status)
    return Response(
        {
            "locale": locale,
            "approvedBy": request.user.username,
            "approvedAt": approval.approved_at.isoformat(),
            "inputHash": approval.input_hash,
            "acceptedMissingCharacters": approval.accepted_missing_characters,
        }
    )
