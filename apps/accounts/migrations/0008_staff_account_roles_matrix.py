# Hand-written for the settings/admin/account change (2026-09-27).
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import apps.common.fields

AREAS = [('campaigns', 'Campaigns'), ('shipments', 'Shipments & stages'),
         ('purchase_orders', 'Purchase orders'), ('orders_customers', 'Orders & customers'),
         ('refunds_payouts', 'Refunds & payouts'), ('ledger_finance', 'Ledger & finance'),
         ('messaging', 'Messaging templates'), ('settings_admin', 'Settings & admin users')]

DESCRIPTIONS = {
    "Ops manager": "Campaigns, POs, shipments",
    "Finance": "Ledger, refunds, payouts",
    "Warehouse": "Shipment stages only — no money, no customer data export",
    "Support": "Orders read, customer chat",
}


def forwards(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    Role.objects.filter(name__in=["Owner", "Finance"]).update(can_move_money=True)
    Role.objects.filter(name__in=["Owner", "Finance"]).update(requires_2fa=True)
    for name, desc in DESCRIPTIONS.items():
        Role.objects.filter(name=name, is_system=True).update(description=desc)
    # purchase_orders starts as a copy of each role's shipments rights
    for rp in RolePermission.objects.filter(area="shipments"):
        RolePermission.objects.get_or_create(
            role_id=rp.role_id, area="purchase_orders",
            defaults={"can_view": rp.can_view, "can_create": rp.can_create,
                      "can_edit": rp.can_edit, "can_approve": rp.can_approve})


def backwards(apps, schema_editor):
    apps.get_model("accounts", "RolePermission").objects.filter(area="purchase_orders").delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0007_alter_customer_momo_payout_number_and_more'),
    ]

    operations = [
        migrations.AddField(model_name='role', name='can_move_money',
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name='role', name='requires_2fa',
                            field=models.BooleanField(default=False)),
        migrations.AlterField(model_name='rolepermission', name='area',
                              field=models.CharField(choices=AREAS, max_length=30)),
        migrations.AddField(model_name='staffuser', name='two_factor_method',
                            field=models.CharField(default='sms', max_length=16)),
        migrations.AddField(model_name='staffuser', name='totp_secret',
                            field=apps.common.fields.EncryptedTextField(blank=True, default='')),
        migrations.AddField(model_name='staffuser', name='totp_pending_secret',
                            field=apps.common.fields.EncryptedTextField(blank=True, default='')),
        migrations.AddField(model_name='staffuser', name='phone',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='staffuser', name='language',
                            field=models.CharField(default='en', max_length=4)),
        migrations.AddField(model_name='staffuser', name='time_zone',
                            field=models.CharField(default='Africa/Accra', max_length=40)),
        migrations.AddField(model_name='staffuser', name='password_changed_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='staffuser', name='pending_email',
                            field=models.EmailField(blank=True, max_length=254)),
        migrations.AddField(model_name='staffuser', name='notification_prefs',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.CreateModel(
            name='StaffLoginAttempt',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('email', models.CharField(blank=True, max_length=254)),
                ('at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('ip', models.GenericIPAddressField(blank=True, null=True)),
                ('user_agent', models.TextField(blank=True)),
                ('method', models.CharField(max_length=16)),
                ('result', models.CharField(max_length=16)),
                ('staff', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='login_attempts', to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ('-at',)},
        ),
        migrations.RunPython(forwards, backwards),
    ]
