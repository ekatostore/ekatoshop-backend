import pytest
from cryptography.fernet import Fernet
from django.db import connection
from django.test import override_settings

from apps.accounts.models import Customer
from apps.common import fields

pytestmark = pytest.mark.django_db


def _raw_momo(customer_id):
    with connection.cursor() as cur:
        cur.execute("SELECT momo_payout_number FROM accounts_customer WHERE id = %s",
                    [str(customer_id)])
        return cur.fetchone()[0]


def test_value_is_encrypted_at_rest_but_transparent_via_orm():
    c = Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                         momo_payout_number="0245517788")
    raw = _raw_momo(c.id)
    assert raw != "0245517788"           # ciphertext in the DB
    assert raw.startswith("gAAAAA")      # Fernet token marker
    assert Customer.objects.get(id=c.id).momo_payout_number == "0245517788"  # decrypts


def test_empty_stays_empty():
    c = Customer.objects.create_customer(phone="0205551120", full_name="K")
    assert _raw_momo(c.id) in ("", None)   # empty not encrypted
    assert Customer.objects.get(id=c.id).momo_payout_number == ""


def test_key_rotation_decrypts_old_ciphertext():
    from django.conf import settings
    # Encrypt with the keys active right now (FIELD_ENCRYPTION_KEYS from .env, or
    # the dev key); then rotate a new key in front of them.
    current = list(getattr(settings, "FIELD_ENCRYPTION_KEYS", None) or [fields.DEV_INSECURE_KEY])
    fields._cipher.cache_clear()
    c = Customer.objects.create_customer(phone="0245517788", full_name="A",
                                         momo_payout_number="0245517788")
    new_key = Fernet.generate_key().decode()
    fields._cipher.cache_clear()
    with override_settings(FIELD_ENCRYPTION_KEYS=[new_key, *current]):
        c.refresh_from_db()
        assert c.momo_payout_number == "0245517788"   # old ciphertext still decrypts
    fields._cipher.cache_clear()


def test_legacy_plaintext_is_tolerated():
    c = Customer.objects.create_customer(phone="0245517788", full_name="A")
    with connection.cursor() as cur:   # simulate a pre-encryption plaintext row
        cur.execute("UPDATE accounts_customer SET momo_payout_number = %s WHERE id = %s",
                    ["0201112222", str(c.id)])
    c.refresh_from_db()
    assert c.momo_payout_number == "0201112222"   # read back unchanged
