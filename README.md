# Peblate

A Django extension for Weblate that adds PebbleOS watch previews, font uploads,
coverage checks and draft language packs. Catalog and pack tools live in
[pebbleos-translations](https://github.com/coredevices/pebbleos-translations).

## Translating

New-language setup prepares fonts and reviews rendering before creating the
translation. Languages covered by built-in fonts need no upload. The wizard
also offers compatible fonts and licenses from existing English `en_*` font-only
packs, which remain hidden as translation targets.

The editor offers ten Gothic text styles and nine LECO number and unit styles.
LECO assignments can reuse an existing font and license, or use a new upload.
Language setup also accepts an optional number font with its own license for all
nine LECO styles. Leaving it out preserves reused pack assignments or uses the
built-in number fonts. LECO styles compile and can be previewed, but are excluded
from full-alphabet coverage checks; test translated unit labels on a watch.

In the editor, keep translations concise and check the watch preview. Save your
changes before checking coverage or building a draft. Drafts include strings
awaiting approval; strings marked as needing editing and unaccepted suggestions
are excluded. Previews show a sample text box, so full watch layouts still need
testing on a watch.

Contributors can fill empty font styles and replace their own uploads. Replacing
another contributor's font, or an imported font without an owner, requires
`unit.review` for that language or a superuser. Uploads require a license;
advanced font controls in the editor handle later corrections.

## Publication

The editor links to **Language pack publication**. Project maintainers enable
publication and approve new or changed custom fonts there. Built-in body and
heading fonts are checked automatically; they need no manual approval.
Language reviewers approve wording through Weblate's native review workflow and
language-scoped teams.

Published updates require a language reviewer, at least 80% approved strings,
passing build checks and approval of any custom fonts. Only approved strings ship.
Languages without reviewers remain community drafts; held updates retain their
previous published pack. English font-only packs need font approval and coverage
checks, but no wording reviewer.

Only project maintainers can approve fonts; language reviewers cannot.
Maintainers find every pack whose custom fonts await approval under **Fonts
waiting for review** on the publication page. An hourly task emails Weblate's
contact address (`ADMINS_CONTACT`, or `ADMINS` when unset) once each time a
pack's fonts start waiting: first uploads, changed fonts or licenses, refreshed
coverage data, or an approver who lost project management permission.

### Font review API

Automated reviewers, such as an AI agent, can do the same review with a Weblate
API token (`Authorization: Token <key>`) belonging to a maintainer. Give the
agent its own Weblate account with project management permission, so its
approvals are recorded and published under its name rather than a person's.

| Request | Purpose |
|---|---|
| `GET /api/pebble/fonts/` | Packs whose fonts wait for review, and why |
| `GET /api/pebble/fonts/<locale>/` | Fonts, licenses, latest build and the caller's newest draft with its coverage gaps |
| `POST /api/pebble/fonts/<locale>/build/` | Build a private draft of the current fonts (`coverage_language` for font-only packs) |
| `GET /api/pebble/fonts/<locale>/asset/<slot>/font/` or `.../license/` | Download a font or its license |
| `GET /api/pebble/fonts/<locale>/drafts/<id>/` | Download the draft `.pbl` |
| `POST /api/pebble/fonts/<locale>/approve/` | Approve the fonts of one of the caller's current drafts |

The approval body is JSON: `job` (the draft id), `redistribution` and
`rendering` (both `true`: the reviewer checked each license and the draft's
rendering), `accept_gaps` and `accept_unknown` (required when the draft reports
missing characters or an unknown alphabet) and a `note` describing what was
checked. The same rules as the web form apply: the draft must be the caller's,
successful and built from the current fonts, licenses and coverage data.

## Push recovery

Weblate locks a component when a push fails, and unlocks it only after a later
push succeeds. It pushes again only after a new commit, which a locked component
never gets, so one transient remote error keeps translators locked out. The
`peblate.tasks.retry_failed_pushes` task, scheduled every 15 minutes, queues a
push for each component whose only locking alert is `PushFailure`. On success
Weblate clears the alert and lifts its automatic lock. Merge, update and parse
failures, and locks set by people, are left for a maintainer.

Decisions are stored in Weblate. The automated publisher in
`pebbleos-translations` reads them through Peblate's authenticated, read-only API.
Draft downloads are for testing and do not publish a pack.

## Installation

Install the `peblate` and `pebbleos-translations` wheels in Weblate's Python
environment. They are not yet published to a package index:

```sh
uv pip install --python /path/to/weblate/venv/bin/python /path/to/wheels/*.whl
```

Add these settings after Weblate's existing settings:

```python
INSTALLED_APPS = ["peblate", *INSTALLED_APPS]
ROOT_URLCONF = "peblate.urls"
PEBLATE_COMPONENT = "pebbleos/watch"
PEBLATE_CACHE_ROOT = "/var/lib/weblate/peblate"
CELERY_BEAT_SCHEDULE = {
    **globals().get("CELERY_BEAT_SCHEDULE", {}),
    "peblate-cleanup": {"task": "peblate.tasks.cleanup_jobs", "schedule": 3600.0},
    "peblate-font-reviews": {
        "task": "peblate.tasks.notify_font_reviews",
        "schedule": 3600.0,
    },
}
```

Run `weblate migrate`, `weblate check` and static-file collection, then restart
Weblate's web and worker processes. After configuring the component, run
`weblate peblate_configure_languages` to exclude English font-only catalogs from
translation discovery and creation while retaining their files for pack builds.

One component is supported per installation. Web and Celery workers must share
the writable cache directory; keep the default queue worker and beat scheduler
running. Jobs snapshot saved translations and fonts, recheck permissions on
access, and expire after 24 hours.

Access uses Weblate's component and language permissions. Previews require
`translation.download`; draft checks and builds also require `unit.edit`; font
changes additionally require `upload.perform`. Publication controls require
project management permission.

Configure [Pebble Accounts](docs/pebble-login.md) for Pebble-only signup.
Registration is closed by default; existing accounts retain password login and
recovery. See the [source import guide](docs/source-sync.md) for firmware POT
updates through Weblate's native API.

## Development

Prepare the [PebbleOS renderer artifact](renderer/README.md) before building.
Its generated files are ignored in Git and bundled in the wheel:

```sh
uv build --wheel
```

LECO preview base fonts are bundled separately in `static/pebble/leco`, with their
source recorded in [the renderer guide](renderer/README.md). The translations
wheel must include the 29-slot LECO pack format and matching coverage snapshot.
Publish this support after PebbleOS #2391 lands.
The refreshed coverage snapshot changes the font approval fingerprint, so
maintainers must review and approve custom fonts again before publication.

Build the `pebbleos-translations` wheel separately. The installed extension needs
GNU gettext (`msgfmt`, included in the Weblate image), but no firmware checkout
or SDK. The [local Docker example](examples/docker/README.md) provides setup and
integration tests.

Tested with Weblate **2026.9.1**. Peblate overrides editor and language-creation
templates and uses Weblate's internal APIs; run integration tests before upgrades.

Fonts, licenses and maps are committed together in Weblate's component checkout.
Uploads use content hashes, share identical assets and leave pushing to Weblate.
Replacing fonts removes tracked font assets and licenses that no map still uses.
Compiled fonts, previews and job results stay in the cache. Draft builds use
private snapshots and do not commit translations or change their approval state.
