"""Settings v2, admin users & roles, exports/imports, My account."""
import pytest

from apps.accounts import security
from apps.accounts.models import Role, StaffLoginAttempt, StaffUser
from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db


def test_settings_schema_validation_and_meta(api, owner):
    api.force_authenticate(user=owner)
    r = api.put("/api/v1/platform/settings/refund/",
                {"payload": {"auto_cancel_at_deadline": "queue_for_review",
                             "policy_text_i18n": {"tw": {"text": "Sika no…",
                                                         "status": "published"}}}},
                format="json")
    assert r.status_code == 200, r.data
    bad = api.put("/api/v1/platform/settings/refund/",
                  {"payload": {"free_cancellation": "sometimes", "nope": 1}}, format="json")
    assert bad.status_code == 400 and {"free_cancellation", "nope"} <= set(bad.data)
    legacy = api.put("/api/v1/platform/settings/campaign/",
                     {"payload": {"extension_limit": 2}}, format="json")
    assert legacy.data["payload"]["max_extensions"] == 2
    assert api.put("/api/v1/platform/settings/company/", {"payload": {"tin": "C001"}},
                   format="json").status_code == 200
    s = api.get("/api/v1/platform/settings/").data
    assert s["refund"]["auto_cancel_at_deadline"] == "queue_for_review"
    assert s["_meta"]["refund"]["updated_by"] == owner.full_name
    api.force_authenticate(user=None)
    pol = api.get("/api/v1/shop/refund-policy/", {"language": "tw"}).data
    assert pol["is_translation"] is True and pol["text"] == "Sika no…"


def test_role_matrix_and_money_policy(api, owner):
    api.force_authenticate(user=owner)
    r = api.post("/api/v1/auth/staff/roles/", {
        "name": "Auditor",
        "permissions_matrix": {"ledger_finance": {"view": True, "approve": True},
                               "refunds_payouts": {"create": True},
                               "purchase_orders": {"view": True, "edit": True}}},
        format="json")
    assert r.status_code == 201, r.data
    m = r.data["permissions_matrix"]
    assert m["ledger_finance"] == {"view": True, "create": False, "edit": False,
                                   "approve": False}              # stripped: no money flag
    assert m["refunds_payouts"]["create"] is False
    assert m["purchase_orders"]["edit"] is True and m["purchase_orders"]["view"] is True
    fin = Role.objects.get(name="Finance")
    assert fin.can_move_money is True
    p = api.patch(f"/api/v1/auth/staff/roles/{fin.id}/",
                  {"permissions": {"refunds_payouts": "edit"}}, format="json")
    assert p.data["permissions_matrix"]["refunds_payouts"]["approve"] is True   # kept


def test_staff_users_list_invite_suspend(api, owner, staff_factory):
    api.force_authenticate(user=owner)
    ops = Role.objects.get(name="Ops manager")
    inv = api.post("/api/v1/auth/staff/invite/", {"email": "new@e.test", "role_id": str(ops.id)},
                   format="json")
    assert inv.status_code == 201 and inv.data["id"] and inv.data["expires_at"]
    rows = api.get("/api/v1/auth/staff/users/").data
    assert any(r["status"] == "invited" and r["email"] == "new@e.test" for r in rows)
    assert api.post(f"/api/v1/auth/staff/invites/{inv.data['id']}/resend/").status_code == 200
    assert api.delete(f"/api/v1/auth/staff/invites/{inv.data['id']}/").status_code == 204
    u = staff_factory("sup2@e.test", "Support")
    assert api.post(f"/api/v1/auth/staff/users/{u.id}/suspend/").data["status"] == "suspended"
    assert api.post(f"/api/v1/auth/staff/users/{owner.id}/suspend/").status_code == 400


def test_export_formats_and_pii(api, owner, staff_factory, campaign_factory, customer_factory):
    c = campaign_factory("A001", moq=10)
    paid_order(customer_factory("0245570001"), c)
    api.force_authenticate(user=owner)
    x = api.get("/api/v1/platform/export/orders/", {"format": "xlsx", "campaign": str(c.id)})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    pdf = api.get("/api/v1/platform/export/orders/", {"format": "pdf"})
    assert pdf.content[:4] == b"%PDF"
    csv = api.get("/api/v1/platform/export/orders/", {"columns": "order,customer_pii"})
    assert "customer_phone" in csv.content.decode().splitlines()[0]
    sup = staff_factory("sup3@e.test", "Support")
    api.force_authenticate(user=sup)
    assert api.get("/api/v1/platform/export/orders/",
                   {"columns": "order,customer_pii"}).status_code == 403


def test_import_dry_run_and_uncategorised(api, owner):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.catalog.models import Product
    api.force_authenticate(user=owner)
    csv_text = ("sku_code,title,category,default_supplier,supplier_cost_cny,landed_cost_last,"
                "warranty_note\nIMP-1,Blender,,,120.50,300,6 months\n").encode()
    f = SimpleUploadedFile("p.csv", csv_text, content_type="text/csv")
    dry = api.post("/api/v1/platform/import/catalog/?dry_run=1", {"file": f},
                   format="multipart")
    assert dry.data["dry_run"] is True and dry.data["created"] == 1
    assert not Product.objects.filter(sku_code="IMP-1").exists()
    f = SimpleUploadedFile("p.csv", csv_text, content_type="text/csv")
    real = api.post("/api/v1/platform/import/catalog/", {"file": f}, format="multipart")
    assert real.status_code == 201
    p = Product.objects.get(sku_code="IMP-1")
    assert p.category.name == "Uncategorised" and str(p.supplier_unit_cost_cny) == "120.50"


def test_my_account_password_totp_prefs(api, owner):
    api.force_authenticate(user=owner)
    acc = api.get("/api/v1/ops/me/account/")
    assert acc.status_code == 200 and acc.data["two_factor"]["required"] is True
    r = api.patch("/api/v1/ops/me/account/", {"language": "tw", "timezone": "Africa/Accra"},
                  format="json")
    assert r.data["language"] == "tw"
    setup = api.post("/api/v1/ops/me/2fa/method/", {"method": "authenticator"}, format="json")
    code = security.totp_now(setup.data["secret"])
    v = api.post("/api/v1/ops/me/2fa/verify/", {"code": code}, format="json")
    assert v.status_code == 200 and v.data["two_factor"]["method"] == "authenticator"
    assert len(api.post("/api/v1/ops/me/2fa/backup-codes/").data["codes"]) == 10
    prefs = api.get("/api/v1/ops/me/notifications/").data
    assert prefs["alerts"]["new_sign_in"]["email"] is True
    saved = api.put("/api/v1/ops/me/notifications/",
                    {"alerts": {"new_sign_in": {"email": False}},
                     "quiet_hours": {"enabled": True, "start": "22:00", "end": "06:00"}},
                    format="json").data
    assert saved["alerts"]["new_sign_in"]["email"] is True          # always emailed
    assert saved["quiet_hours"]["start"] == "22:00"


def test_login_history_and_totp_login(api):
    u = StaffUser.objects.create_user(email="totp@e.test", password="a-long-password-1",
                                      full_name="T")
    api.post("/api/v1/auth/staff/login/", {"email": "totp@e.test", "password": "wrong"},
             format="json")
    secret = security.new_totp_secret()
    u.totp_secret, u.two_factor_method, u.two_factor_enabled = secret, "authenticator", True
    u.save()
    step1 = api.post("/api/v1/auth/staff/login/", {"email": "totp@e.test",
                                                   "password": "a-long-password-1"},
                     format="json").data
    assert step1["method"] == "authenticator"
    ok = api.post("/api/v1/auth/staff/login/2fa/", {"pre_auth_token": step1["pre_auth_token"],
                                                    "code": security.totp_now(secret)},
                  format="json")
    assert ok.status_code == 200
    results = list(StaffLoginAttempt.objects.filter(staff=u).values_list("result", flat=True))
    assert "failed_password" in results and "success" in results
