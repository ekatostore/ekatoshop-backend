# Deploying the backend on Render

`render.yaml` (in the repo root) describes everything. Render creates it all from that file:

| Resource            | What it is                                                                                        |
| ------------------- | ------------------------------------------------------------------------------------------------- |
| `ekatostore-db`     | PostgreSQL 16                                                                                     |
| `ekatostore-redis`  | Key Value (Redis): Celery's queue, the cache, rate limits                                         |
| `ekatostore-api`    | The Django API (gunicorn). Runs migrations before each deploy goes live; Render checks `/health/` |
| `ekatostore-worker` | Celery worker: notifications, refunds, emails, SMS                                                |
| `ekatostore-beat`   | Celery beat: starts the scheduled jobs. **Always exactly one instance**                           |
| `ekatostore-config` | Shared, non-secret settings                                                                       |

All in **Frankfurt**, so the services talk over Render's private network. Plans are "starter"
(paid): migrations before deploy and the Shell need paid instances, and free web services sleep.
Check Render's pricing page for current costs.

## 1. Before you start

1. Push the backend to GitHub (or GitLab/Bitbucket) with `render.yaml` at the root.
2. **Generate your encryption key** (refund payout numbers are encrypted with it):

   ```
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   Store it in your password manager. **If you lose it, encrypted refund numbers can't be read.**
   To rotate later, put a new key **in front**: `NEWKEY,OLDKEY` (the first encrypts, any decrypts).

3. Have these ready (Render asks for them once, on the API service):

| Setting                                                                | Where it comes from                                                                                                                                                 |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `FIELD_ENCRYPTION_KEYS`                                                | The key you just generated                                                                                                                                          |
| `PAYSTACK_SECRET_KEY`, `PAYSTACK_PUBLIC_KEY`                           | Paystack dashboard → Settings → API Keys. Start with **test** keys                                                                                                  |
| `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | Cloudinary dashboard                                                                                                                                                |
| `RESEND_API_KEY`                                                       | Resend → API Keys                                                                                                                                                   |
| `RESEND_WEBHOOK_SECRET`                                                | After step 5 (leave blank for now)                                                                                                                                  |
| `SAILUP_API_KEY`                                                       | Sailup → Developer Settings                                                                                                                                         |
| `SAILUP_WEBHOOK_SECRET`                                                | After step 5 (leave blank for now)                                                                                                                                  |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`                           | Cloudflare → Turnstile → your widget (**real** keys, not test keys)                                                                                                 |
| `GOOGLE_OAUTH_CLIENT_IDS`                                              | Google Cloud console → Credentials (comma-separated if several)                                                                                                     |
| `SENTRY_DSN`                                                           | Optional: sentry.io project settings. Blank = off. To turn it on later, add it to **all three** services (`ekatostore-api`, `ekatostore-worker`, `ekatostore-beat`) |

`DJANGO_SECRET_KEY`: generate it yourself (Django wants 50+ characters):
`python -c "import secrets; print(secrets.token_urlsafe(64))"`. Database and Redis addresses are wired automatically.

## 2. Create everything

Render Dashboard → **New → Blueprint** → choose the repo → **Apply**. Fill in the secrets when asked.

The first deploy installs dependencies, collects static files, downloads the GeoIP database,
runs migrations (which also seed roles, message templates, the chart of accounts and settings),
then starts. `https://<your-api>.onrender.com/health/` should show `{"status": "ok", "database": true}`.

## 3. Create your Owner account

Dashboard → `ekatostore-api` → **Shell**:

```
python manage.py create_owner --email you@ekatostore.co --name "Your Name"
```

It asks for a password twice (hidden). Then sign in at `https://ekatostore.co/ops/login` once the
frontend is up, and invite the rest of the team from Ops.

## 4. Your API domain

1. `ekatostore-api` → **Settings → Custom Domains** → add `api.ekatostore.co`.
2. In your DNS, add the CNAME record Render shows. Render issues the HTTPS certificate itself.

(If you use a different API domain, change `DJANGO_ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` in the
`ekatostore-config` group to match.)

## 5. Webhooks

| Service  | URL                                                               | Then                                                      |
| -------- | ----------------------------------------------------------------- | --------------------------------------------------------- |
| Paystack | `https://api.ekatostore.co/api/v1/webhooks/paystack/`             | Paystack → Settings → API Keys & Webhooks                 |
| Resend   | `https://api.ekatostore.co/api/v1/notifications/webhooks/resend/` | Copy the signing secret into `RESEND_WEBHOOK_SECRET`      |
| Sailup   | `https://api.ekatostore.co/api/v1/notifications/webhooks/sailup/` | Copy the secret (shown once) into `SAILUP_WEBHOOK_SECRET` |

Webhook secrets go on `ekatostore-api` only (only the API receives webhooks).

## 6. The frontend

Deploy it on Render too, **in Frankfurt**, and set its `API_BASE_URL` to the API's **private**
address: `ekatostore-api` → **Connect → Internal**, e.g. `http://ekatostore-api-ab1c:10000`.

Why: over the private network, the backend can trust the frontend's `X-Forwarded-For` and sees each
buyer's real IP. Rate limits ("6 password resets an hour") then apply per buyer. Over the public
internet, every buyer would look like the frontend server, and the limits would apply to everyone
at once. (The backend treats these private calls as HTTPS on `api.ekatostore.co`; see
`apps/common/private_network.py`.)

Frontend settings that must match: `NEXT_PUBLIC_APP_URL=https://ekatostore.co`, and the same
Turnstile site key.

## 7. Check before going live

- In the Shell: `python manage.py check --deploy` (should report no issues).
- Ops → Settings: fill in the company details, support email/WhatsApp, and turn on the Email channel.
- Send yourself a test email and a test SMS from Ops → Messaging.
- Place a test order with Paystack **test** keys, then switch to **live** keys
  (`PAYSTACK_SECRET_KEY`/`PAYSTACK_PUBLIC_KEY` on `ekatostore-api`; the worker picks them up).
- Google Search Console: submit `https://ekatostore.co/sitemap.xml`.

## Running it

- **Logs**: each service's Logs tab. Errors also go to Sentry if `SENTRY_DSN` is set.
- **Deploys**: every push to the main branch deploys. Migrations run before the new API version
  goes live; the worker and beat restart on their own.
- **Scaling**: add API instances or worker instances freely. **Never** run more than one
  `ekatostore-beat`: each would start every scheduled job.
- **Rollback**: Dashboard → service → Deploys → pick an earlier deploy → Rollback.
  (A rollback doesn't undo migrations.)
- **Backups**: Render Postgres paid plans keep automatic backups; check yours in the database's page.
