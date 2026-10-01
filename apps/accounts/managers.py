from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import BaseUserManager
from django.db import models


class StaffUserManager(BaseUserManager):
    """Manager for the email-login staff user."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra):
        if not email:
            raise ValueError("Staff users must have an email address.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        if extra.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(email, password, **extra)


class CustomerManager(models.Manager):
    """Manager for the phone-first customer identity (not a Django auth user)."""

    def create_customer(self, phone, full_name="", password=None, **extra):
        from .services import generate_referral_code, normalize_phone

        phone = normalize_phone(phone)
        if not extra.get("referral_code"):
            extra["referral_code"] = generate_referral_code()
        customer = self.model(phone=phone, full_name=full_name, **extra)
        customer.password = make_password(password) if password else ""
        customer.save(using=self._db)
        return customer
