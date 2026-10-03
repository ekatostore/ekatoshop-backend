# Moving the main domain: ekatostore.co -> ekatostore.com

ekatostore.com becomes the main address. ekatostore.co redirects there forever
(same page, 308). Email keeps sending from notifications.ekatostore.co for now.

Order matters: the new domain must be live and HTTPS-ready before anything
points at it, and api.ekatostore.co keeps working until every webhook has moved.

## 1. DNS for ekatostore.com (GoDaddy)
- Remove GoDaddy's parking record / any domain forwarding on ekatostore.com.
- A      @    216.24.57.1
- CNAME  www  ekatostore-web.onrender.com
- CNAME  api  ekatostore-api.onrender.com
- CAA    @    0 issue "letsencrypt.org"   and   0 issue "pki.goog"
- Leave every ekatostore.co record as it is (it keeps serving the redirect and email).

## 2. Render custom domains (keep the .co ones attached)
- ekatostore-web: add ekatostore.com (Render adds www.ekatostore.com) -> wait for "Certificate issued".
- ekatostore-api: add api.ekatostore.com -> wait for "Certificate issued".

## 3. Deploy the code, then switch the settings
- Push backend + frontend (safe: nothing redirects until the frontend's address changes).
- Backend: Blueprint -> Manual Sync (domain settings in render.yaml).
- Frontend: Blueprint -> Manual Sync, then redeploy ekatostore-web
  (NEXT_PUBLIC_APP_URL=https://ekatostore.com is built into the pages).
- Check: https://ekatostore.co/live -> https://ekatostore.com/live.

## 4. Third-party dashboards
- Google Cloud (OAuth client): add https://ekatostore.com and https://www.ekatostore.com
  to Authorised JavaScript origins (keep the .co ones until the move is done).
- Cloudflare Turnstile: add ekatostore.com and www.ekatostore.com to the widget's hostnames.
- Paystack (Settings -> API Keys & Webhooks), test AND live:
  Callback URL  https://ekatostore.com/checkout/callback
  Webhook URL   https://api.ekatostore.com/api/v1/webhooks/paystack/
- Resend: webhook -> https://api.ekatostore.com/api/v1/notifications/webhooks/resend/
- Sailup: webhook -> https://api.ekatostore.com/api/v1/notifications/webhooks/sailup/
- Umami: Settings -> Websites -> Edit -> Domain: ekatostore.com.
- Sentry: nothing to change.
- UptimeRobot: change the monitors to https://ekatostore.com/api/health,
  https://api.ekatostore.com/health/ and https://api.ekatostore.com/health/deep/.

## 5. Google Search Console
- Add ekatostore.com as a Domain property (DNS TXT record in GoDaddy).
- Submit https://ekatostore.com/sitemap.xml.
- In the ekatostore.co property: Settings -> Change of address -> ekatostore.com.

## 6. Afterwards
- Ops -> Settings: update any saved links (terms URL etc.) to ekatostore.com.
- Re-share links / reprint anything showing ekatostore.co (old ones still redirect).
- Once every dashboard shows deliveries to api.ekatostore.com for a week, api.ekatostore.co
  can be dropped from DJANGO_ALLOWED_HOSTS - optional; keeping it costs nothing.
- Later, separately: move email to ekatostore.com (verify the domain in Resend, add its
  DNS records, change DEFAULT_FROM_EMAIL and support addresses).
- Keep auto-renew + domain lock on for BOTH domains.
