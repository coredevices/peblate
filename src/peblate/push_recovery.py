# SPDX-FileCopyrightText: 2026 Core Devices LLC
# SPDX-License-Identifier: Apache-2.0

"""Retry pushes that failed and left a component auto-locked.

Weblate locks a component when a push fails and unlocks it once a later push
succeeds, but it only pushes again after a new commit. A locked component gets
no new translations, so one transient remote error (such as GitHub's
``fatal error in commit_refs_rules``) keeps it locked until someone pushes
manually. Retrying the push periodically lets Weblate clear the alert and lift
its own automatic lock. Manual locks stay in place: Weblate only removes a lock
it set itself.
"""

import logging

from weblate.trans.models import Component
from weblate.trans.models.component import LOCKING_ALERTS
from weblate.trans.tasks import perform_push

logger = logging.getLogger(__name__)


def retry_failed_pushes():
    """Queue a push for each component whose only locking alert is PushFailure.

    Merge, update and parse failures need a maintainer, so components with any
    of those are left alone.
    """
    queued = []
    for component in Component.objects.filter(alert__name="PushFailure").distinct():
        others = set(
            component.alert_set.filter(name__in=LOCKING_ALERTS).values_list(
                "name", flat=True
            )
        ) - {"PushFailure"}
        if others:
            logger.info(
                "Not retrying push for %s: also has %s",
                component.full_slug,
                ", ".join(sorted(others)),
            )
            continue
        logger.info("Retrying failed push for %s", component.full_slug)
        perform_push.delay(component.pk, None, force_commit=False)
        queued.append(component.full_slug)
    return queued
