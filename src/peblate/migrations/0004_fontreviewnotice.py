import uuid

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ("peblate", "0003_publication"),
    ]
    operations = [  # noqa: RUF012
        migrations.CreateModel(
            name="FontReviewNotice",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("locale", models.CharField(max_length=80)),
                ("state", models.CharField(max_length=200)),
                (
                    "waiting_since",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                ("notified_at", models.DateTimeField(null=True)),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="trans.component",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("component", "locale"),
                        name="peblate_font_review_notice",
                    )
                ]
            },
        ),
    ]
