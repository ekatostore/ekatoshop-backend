# ekatostore — backend

Group-buying / pre-order commerce API. Django + DRF + PostgreSQL + Celery/Redis + Paystack.

## Phase 0 (this scaffold)
Project bootstrap only: split settings, env config, custom staff user
(AUTH_USER_MODEL set before first migration), DRF (deny-by-default + throttles),
Argon2 hashing, Celery skeleton, health check, OpenAPI docs, tooling.

## Quickstart
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements/dev.txt
cp .env.example .env            # edit DJANGO_SECRET_KEY
python manage.py migrate        # sqlite fallback if DATABASE_URL unset
python manage.py createsuperuser
python manage.py runserver
```
- Health: `GET /health/`  · API docs: `GET /api/docs/`  · Admin: `/admin/`
- Tests: `pytest`   · Lint: `ruff check .`

## Layout
```
config/            project package
  settings/        base · dev · prod · test
  celery.py urls.py wsgi.py asgi.py
apps/
  common/          abstract base model, health
  accounts/        staff identity (Customer + roles land in Phase 1)
requirements/      base · dev · prod
```

## Roadmap
Phase 1 Identity & Access · 2 Catalog · 3 Campaigns · 4 Ledger (double-entry) ·
5 Orders/Checkout/Payments/Escrow · 6 MOQ saga + Fulfillment ·
7 Refunds/Transfers/Reconciliation · 8 Engagement/CRM · 9 Notifications ·
10 Config/Analytics/Admin/hardening.
