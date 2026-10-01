# Hand-written for the help & support change (2026-09-28).
import django.db.models.deletion
from django.db import migrations, models


def backfill_activity(apps, schema_editor):
    Thread = apps.get_model("engagement", "SupportThread")
    Message = apps.get_model("engagement", "SupportMessage")
    for t in Thread.objects.all():
        last = Message.objects.filter(thread=t).order_by("-created_at").values_list(
            "created_at", flat=True).first()
        Thread.objects.filter(pk=t.pk).update(last_activity_at=last or t.created_at)


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0007_productrequest_status_index'),
        ('finance', '0008_transfer_split_refund'),
    ]

    operations = [
        migrations.AddField(model_name='supportthread', name='topic',
                            field=models.CharField(blank=True, max_length=12)),
        migrations.AddField(model_name='supportthread', name='refund',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='support_threads', to='finance.refund')),
        migrations.AddField(model_name='supportthread', name='last_activity_at',
                            field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name='supportmessage', name='kind',
                            field=models.CharField(default='text', max_length=8)),
        migrations.AddField(model_name='supportmessage', name='action',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='supportmessage', name='attachments',
                            field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='supportmessage', name='client_id',
                            field=models.CharField(blank=True, max_length=64)),
        migrations.AddField(model_name='supportmessage', name='read_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.RunPython(backfill_activity, migrations.RunPython.noop),
    ]
