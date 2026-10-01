"""
Create the first Owner (full access) in a fresh database - e.g. from Render's Shell:

    python manage.py create_owner --email you@ekatostore.co --name "Your Name"

Asks for the password twice (hidden), unless DJANGO_OWNER_PASSWORD is set.
Refuses to touch an existing account unless you pass --promote.
"""
import getpass
import os

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Role, StaffUser


class Command(BaseCommand):
    help = "Create (or, with --promote, upgrade) a staff account with the Owner role."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", default="", help="Full name (asked for if left out).")
        parser.add_argument("--promote", action="store_true",
                            help="Give an existing account the Owner role instead of failing.")

    def handle(self, *args, email, name, promote, **opts):
        owner = Role.objects.filter(name="Owner").first()
        if owner is None:
            raise CommandError("The Owner role doesn't exist yet - run `python manage.py migrate` first.")
        email = StaffUser.objects.normalize_email(email).lower()

        existing = StaffUser.objects.filter(email__iexact=email).first()
        if existing:
            if not promote:
                raise CommandError(f"{email} already has an account. Use --promote to make it an Owner.")
            existing.role = owner
            existing.is_staff = existing.is_superuser = existing.is_active = True
            existing.save(update_fields=["role", "is_staff", "is_superuser", "is_active"])
            self.stdout.write(self.style.SUCCESS(f"{email} is now an Owner."))
            return

        name = (name or input("Full name: ")).strip()
        if not name:
            raise CommandError("A full name is required.")
        password = os.environ.get("DJANGO_OWNER_PASSWORD") or self._ask_password()
        candidate = StaffUser(email=email, full_name=name)
        try:
            validate_password(password, user=candidate)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc

        StaffUser.objects.create_superuser(email, password, full_name=name, role=owner)
        self.stdout.write(self.style.SUCCESS(f"Owner account created for {email}. Sign in at /ops/login."))

    def _ask_password(self):
        first = getpass.getpass("Password: ")
        if first != getpass.getpass("Password (again): "):
            raise CommandError("The passwords didn't match.")
        return first
