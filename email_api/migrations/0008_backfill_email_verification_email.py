from django.db import migrations
from django.db.models import OuterRef, Subquery


def backfill_email(apps, schema_editor):
    """Record the account's current email on every existing record.

    The address a past link was sent to was never stored, so the current
    email is the best available value: an account that is verified today
    stays verified, and only a later email change makes it unverified.
    """
    EmailVerification = apps.get_model("email_api", "EmailVerification")
    User = apps.get_model("user_api", "User")
    EmailVerification.objects.filter(email="").update(
        email=Subquery(
            User.objects.filter(pk=OuterRef("user_id")).values("email")[:1]
        )
    )


class Migration(migrations.Migration):

    dependencies = [
        ("email_api", "0007_email_verification_email"),
    ]

    operations = [
        migrations.RunPython(backfill_email, migrations.RunPython.noop),
    ]
