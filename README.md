# Ekatostore (Backend API)

This is the backend for [Ekatostore](https://ekatostore.com), a group-buying shop for Ghana.

People join a group buy for a product they want: a laptop, a phone, an air conditioner. Each group has price tiers, so the more units the group commits to, the lower the price for the people who join. When a group reaches its target, we place one bulk order with the factory, ship it to Tema, clear it and deliver to each buyer. Duty is already in the price. If a group misses its deadline, everyone is refunded automatically to the MoMo wallet or card they paid with.

This repo is the Django API behind all of that. It owns the data, the money and the rules. The website is a separate Next.js app, [ekatoshop-frontend](https://github.com/ekatostore/ekatoshop-frontend), that talks to this API.

## What it does

The code is split into Django apps under `apps/`, one per part of the business:

| App             | What lives there                                                                                                                    |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `accounts`      | Staff and customer accounts, sign-in (password, SMS or email codes, Google), two-step verification, sessions, roles and permissions |
| `catalog`       | Categories, suppliers, products and duty classes                                                                                    |
| `campaigns`     | Group buys: price tiers, targets, deadlines, and the shareable fliers and WhatsApp Status images                                    |
| `orders`        | Checkout, Paystack payments and webhooks, delivery fees, fraud holds, delivery handover codes, receipts                             |
| `ledger`        | A double-entry ledger. Every cedi that moves is recorded as balanced entries                                                        |
| `finance`       | Refunds, payouts, cancellations, approvals, Paystack reconciliation, disputes and daily reports                                     |
| `fulfillment`   | Purchase orders to suppliers and shipments from factory to door                                                                     |
| `engagement`    | Product requests, saved items and alerts, reviews, support conversations, the shop's public config                                  |
| `notifications` | Email, SMS and in-app messages, plus the delivery webhooks from Resend, Sailup and Twilio                                           |
| `platform`      | Business settings that Ops can change, and the audit log                                                                            |
| `ops`           | The Ops dashboard, search, reports and exports                                                                                      |
| `common`        | Shared bits: base models, money helpers, SMS routing, Cloudinary uploads, email rendering, health checks                            |

## Built with

- Python 3.13, Django 6 and Django REST Framework
- PostgreSQL
- Celery with Redis for background jobs and scheduled tasks (django-celery-beat)
- drf-spectacular for the OpenAPI schema and docs
- pytest for tests, and ruff for linting

Outside services, all of them optional for local work:

- **Paystack** for payments, refunds and payouts (MoMo and cards)
- **Sailup** for SMS to Ghanaian numbers, and **Twilio** for SMS to other countries
- **Resend** for email
- **Cloudinary** for product photos and avatars
- **Google** sign-in, **Cloudflare Turnstile** bot checks, **Sentry** error reports, and DB-IP for rough sign-in locations

## Running it locally

### What you need

- **Python 3.13** (3.12 also works)
- **PostgreSQL** 14 or newer
- **Redis**, for Celery

If you have Docker, the quickest way to get Postgres and Redis is:

```bash
docker run -d --name ekato-pg -e POSTGRES_USER=ekato -e POSTGRES_PASSWORD=ekato -e POSTGRES_DB=ekatoshop -p 5432:5432 postgres:16
docker run -d --name ekato-redis -p 6379:6379 redis:7
```

Without Docker, install them however you normally would and create the database yourself:

```sql
CREATE ROLE ekato WITH LOGIN PASSWORD 'ekato' CREATEDB;
CREATE DATABASE ekatoshop OWNER ekato;
```

The `CREATEDB` permission is there because the test suite creates its own test database.

### 1. Get the code and install

```bash
git clone https://github.com/ekatostore/ekatoshop-backend.git
cd ekatoshop-backend
python -m venv .venv
```

Activate the virtual environment:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows (PowerShell)
.venv\Scripts\Activate.ps1
```

Then install, pinned to the same versions we run in production:

```bash
pip install -r requirements/dev.txt -c requirements/constraints.txt
```

### 2. Set up your environment file

```bash
cp .env.example .env
```

Open `.env` and fill in two things:

- `DJANGO_SECRET_KEY`: any long random string.
- `FIELD_ENCRYPTION_KEYS`: the key used to encrypt payout numbers and saved card tokens. Generate one with:

  ```bash
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```

If you used the Docker commands above, `DATABASE_URL` and the Redis URLs are already right.

Everything else can stay blank for now. Without keys, the app falls back to something safe for development:

- Emails are printed in the terminal instead of being sent.
- SMS messages, including sign-in codes, are written to the log instead of being sent.
- Uploads, Google sign-in and Paystack won't work until you add their keys.

For Turnstile, use Cloudflare's test keys, which always pass: site key `1x00000000000000000000AA` and secret `1x0000000000000000000000000000000AA`.

Never commit `.env`. It's in `.gitignore` for a reason.

### 3. Create the database tables and your first account

```bash
python manage.py migrate
python manage.py create_owner --email you@example.com --name "Your Name"
```

`create_owner` asks for a password and makes you an Owner, with full access to the Ops console. Staff must set up two-step verification before they can use the console. You'll be walked through it the first time you sign in.

### 4. Run it

You need three terminals, all with the virtual environment activated.

```bash
# 1. The API, on http://127.0.0.1:8000
python manage.py runserver

# 2. The Celery worker, which sends messages, refunds groups that didn't fill, and so on
celery -A config worker -l info

# 3. The scheduler, which kicks off the timed jobs
celery -A config beat -l info
```

On Windows, Celery's default worker pool doesn't work, so start the worker with `--pool=solo`:

```powershell
celery -A config worker -l info --pool=solo
```

Check it's alive at [http://127.0.0.1:8000/health/](http://127.0.0.1:8000/health/). In development, the interactive API docs are at [http://127.0.0.1:8000/api/v1/docs/](http://127.0.0.1:8000/api/v1/docs/).

Now start the frontend (see the [frontend README](https://github.com/ekatostore/ekatoshop-frontend#readme)) and sign in at `http://localhost:3000/ops/login`.

## Testing payments locally

For checkout you need a Paystack **test** secret key in `.env` (`PAYSTACK_SECRET_KEY=sk_test_...`). Test payments never move real money.

Paystack confirms payments with a webhook, and it can't reach `localhost`. To receive webhooks on your machine, open a tunnel with something like [ngrok](https://ngrok.com) or [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/), then set the **test** webhook URL in your Paystack dashboard to:

```
https://<your-tunnel-address>/api/v1/webhooks/paystack/
```

Without the webhook, a test payment may look stuck on "processing" even though Paystack took it.

## Tests and linting

```bash
pytest          # the whole suite
pytest apps/orders
ruff check .
```

Tests use `config.settings.test`, run Celery tasks inline (no Redis needed) and never call Paystack, Resend, Sailup or Twilio. They need Postgres. Point `TEST_DATABASE_URL` at a different database if you don't want them to share yours.

One house rule is enforced by a test: no em dashes (—) in Python source outside migrations. Write `-`, or `—` inside a string if you really need one.

## Handy commands

| Command                                             | What it does                                                                                                      |
| --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `python manage.py create_owner --email … --promote` | Turns an existing staff account into an Owner                                                                     |
| `python manage.py preview_emails`                   | Renders every email template to `email-previews/index.html` so you can look at them in a browser. Nothing is sent |
| `python manage.py update_geoip`                     | Downloads the free DB-IP database used to show where a sign-in came from. Optional                                |
| `python manage.py makemigrations`                   | After you change a model. Commit the migration with the change                                                    |

## A few things to know before you change stuff

- **Money is `Decimal`, never `float`.** Amounts are in cedis with two decimal places. Every movement of money goes through the ledger, so the books always balance.
- **Business settings belong in Ops, not in code.** Things like delivery rates, which countries can get SMS codes, and whether warehouse pickup is on live in the `platform` settings, and staff change them from Settings in the console. The defaults are in `apps/platform/defaults.py`.
- **Permissions are deny-by-default.** A new endpoint needs an explicit permission, and anything that moves money is limited to Owner and Finance roles.
- **Phone numbers are stored in international format** (`+233…`). Ghanaian numbers are sent through Sailup and everything else through Twilio. See `apps/common/sms.py`.

## Deploying

Production runs on Render: the API, a Celery worker that also runs the scheduler, Postgres and Redis. Cloudflare sits in front. The blueprint is `render.yaml`, and the full walkthrough, including environment variables, first deploy and moving the domain, is in [docs/DEPLOY-RENDER.md](./docs/DEPLOY-RENDER.md) and [docs/DOMAIN-MOVE.md](./docs/DOMAIN-MOVE.md).

## License

Private and proprietary. © Ekatostore Limited. All rights reserved.
