# SPDX-FileCopyrightText: 2026 Core Devices LLC
# SPDX-License-Identifier: Apache-2.0

"""Custom fonts waiting for a maintainer, announced to the site's contact address."""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from weblate.utils.site import get_site_url

from .models import FontReviewNotice
from .publication import font_review, pack_locales

logger = logging.getLogger(__name__)


def pending(owner):
    reviews = []
    for locale in pack_locales(owner):
        try:
            review = font_review(owner, locale)
        except ValueError as error:
            logger.warning("Skipping font review for %s: %s", locale, error)
            continue
        if review:
            reviews.append(review)
    return reviews


def with_waiting_since(owner, reviews):
    """Add when each review started waiting, as last recorded by notify()."""
    notices = {
        notice.locale: notice
        for notice in FontReviewNotice.objects.filter(component=owner)
    }
    for review in reviews:
        notice = notices.get(review["locale"])
        review["waiting_since"] = (
            notice.waiting_since if notice and notice.state == review["state"] else None
        )
    return reviews


def recipients():
    """Weblate's contact form addresses, falling back to ADMINS like Weblate does."""
    contact = getattr(settings, "ADMINS_CONTACT", None) or [
        admin if isinstance(admin, str) else admin[1]
        for admin in getattr(settings, "ADMINS", [])
    ]
    return [address for address in contact if address]


def message(new, reviews):
    lines = [
        (
            "These Pebble language packs have custom fonts waiting for a project"
            " maintainer's review. Their updates are held until the fonts are approved."
        ),
        "",
    ]
    for review in new:
        lines += [
            f"{review['locale']}: {review['reason']}",
            f"  Fonts: {', '.join(review['fonts']) or 'unknown'}",
            "  "
            + get_site_url(
                reverse("pebble-publication-language", args=[review["locale"]])
            ),
            "",
        ]
    older = len(reviews) - len(new)
    if older:
        lines += [f"{older} more language pack(s) are still waiting from earlier.", ""]
    lines += [
        "Review queue: " + get_site_url(reverse("pebble-publication-fonts")),
        "",
        (
            "To approve, build a draft on the language page, test it on a watch,"
            " then confirm the license and rendering review."
        ),
    ]
    return "\n".join(lines)


def notify(owner):
    """Email the contact address once per language pack each time its fonts need review."""
    reviews = pending(owner)
    waiting = {review["locale"]: review for review in reviews}
    with transaction.atomic():
        FontReviewNotice.objects.filter(component=owner).exclude(
            locale__in=waiting
        ).delete()
        notices = {
            notice.locale: notice
            for notice in FontReviewNotice.objects.select_for_update().filter(
                component=owner
            )
        }
        for locale, review in waiting.items():
            notice = notices.get(locale)
            if not notice:
                notices[locale] = FontReviewNotice.objects.create(
                    component=owner, locale=locale, state=review["state"]
                )
            elif notice.state != review["state"]:
                notice.state = review["state"]
                notice.waiting_since = timezone.now()
                notice.notified_at = None
                notice.save()
    new = [review for review in reviews if not notices[review["locale"]].notified_at]
    if not new:
        return 0
    to = recipients()
    if not to:
        logger.warning(
            "Fonts wait for review in %s, but ADMINS_CONTACT and ADMINS are empty",
            ", ".join(review["locale"] for review in new),
        )
        return 0
    subject = "Pebble fonts waiting for review: " + ", ".join(
        review["locale"] for review in new
    )
    send_mail(subject[:200], message(new, reviews), None, to)
    FontReviewNotice.objects.filter(
        pk__in=[notices[review["locale"]].pk for review in new]
    ).update(notified_at=timezone.now())
    return len(new)
