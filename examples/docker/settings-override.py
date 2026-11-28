INSTALLED_APPS = ["peblate", *INSTALLED_APPS]  # noqa: F821 - executed in Weblate settings
ROOT_URLCONF = "peblate.urls"
PEBLATE_COMPONENT = "pebbleos/watch"
PEBLATE_CACHE_ROOT = "/app/data/peblate-cache"
# Local example only.
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"

from peblate.auth_settings import configure_pebble_auth

configure_pebble_auth(globals())

CELERY_BEAT_SCHEDULE = {
    **globals().get("CELERY_BEAT_SCHEDULE", {}),
    "peblate-cleanup": {"task": "peblate.tasks.cleanup_jobs", "schedule": 3600.0},
    "peblate-font-reviews": {
        "task": "peblate.tasks.notify_font_reviews",
        "schedule": 3600.0,
    },
    "peblate-push-recovery": {
        "task": "peblate.tasks.retry_failed_pushes",
        "schedule": 900.0,
    },
}
