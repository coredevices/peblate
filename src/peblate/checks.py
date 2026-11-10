from importlib.metadata import version

from django.conf import settings
from django.core.checks import Error, Warning, register


@register()
def configuration_checks(app_configs, **kwargs):
    errors = []
    component = getattr(settings, "PEBLATE_COMPONENT", "")
    if len(component.split("/")) != 2 or not all(component.split("/")):
        errors.append(
            Error("Set PEBLATE_COMPONENT to project/component.", id="peblate.E001")
        )
    if not getattr(settings, "PEBLATE_CACHE_ROOT", None):
        errors.append(
            Error(
                "Set PEBLATE_CACHE_ROOT to a writable preview-cache directory.",
                id="peblate.E002",
            )
        )
    scheduled = {
        entry.get("task")
        for entry in getattr(settings, "CELERY_BEAT_SCHEDULE", {}).values()
    }
    for task in ("peblate.tasks.cleanup_jobs", "peblate.tasks.notify_font_reviews"):
        if task not in scheduled:
            errors.append(
                Warning(
                    f"Add {task} to CELERY_BEAT_SCHEDULE; see the Peblate README.",
                    id="peblate.W002",
                )
            )
    if version("weblate") != "2026.9.1":
        errors.append(
            Warning(
                "Peblate is tested with Weblate 2026.9.1; run integration tests before upgrading.",
                id="peblate.W001",
            )
        )
    return errors


@register()
def firebase_configuration_checks(app_configs, **kwargs):
    if not getattr(settings, "PEBLATE_FIREBASE_ENABLED", False):
        return []
    from .firebase_auth import enabled

    if not enabled():
        return [
            Error(
                "Pebble login requires Firebase web configuration.",
                id="peblate.E003",
            )
        ]
    if "peblate.firebase_auth.PebbleAuth" not in settings.AUTHENTICATION_BACKENDS:
        return [
            Error(
                "Call configure_pebble_auth(globals()) after Weblate's settings.",
                id="peblate.E004",
            )
        ]
    return []
