from django.db import migrations, models
from django.db.models.functions import Lower
from django.utils import timezone


def dedupe_and_lowercase(apps, schema_editor):
    """Merge case-variant recipients, then store every email lowercase.

    Per lowercased address the oldest active recipient is kept (the
    oldest one if none is active); the other live rows are soft-deleted
    and reported. Soft-deleted rows are only lowercased.
    """
    Recipient = apps.get_model('email_api', 'OrderNotificationRecipient')
    groups = {}
    live = Recipient.objects.filter(deleted_at__isnull=True)
    for row in live.order_by('id'):
        groups.setdefault(row.email.strip().lower(), []).append(row)

    now = timezone.now()
    for email, rows in groups.items():
        if len(rows) > 1:
            keep = next((r for r in rows if r.is_active), rows[0])
            for row in rows:
                if row.pk == keep.pk:
                    continue
                Recipient.objects.filter(pk=row.pk).update(deleted_at=now)
                print(
                    f'  order notification recipient #{row.pk} '
                    f'({row.email}) soft-deleted: duplicate of '
                    f'#{keep.pk} ({keep.email})'
                )

    for row in Recipient.objects.all():
        lowered = row.email.strip().lower()
        if lowered != row.email:
            Recipient.objects.filter(pk=row.pk).update(email=lowered)


class Migration(migrations.Migration):

    dependencies = [
        ('email_api', '0013_emailcampaign_emaillog_campaign_and_more'),
    ]

    operations = [
        migrations.RunPython(
            dedupe_and_lowercase, migrations.RunPython.noop
        ),
        migrations.RemoveConstraint(
            model_name='ordernotificationrecipient',
            name='order_notify_recipient_email_uniq',
        ),
        migrations.AddConstraint(
            model_name='ordernotificationrecipient',
            constraint=models.UniqueConstraint(
                Lower('email'),
                condition=models.Q(('deleted_at__isnull', True)),
                name='order_notify_recipient_email_uniq',
            ),
        ),
    ]
