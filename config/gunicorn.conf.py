"""
Gunicorn on Render: `gunicorn config.wsgi:application -c config/gunicorn.conf.py`.
Render routes traffic to $PORT (10000 by default). WEB_CONCURRENCY sets the
number of worker processes (2 suits a 512 MB "starter" instance).
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
threads = int(os.environ.get("GUNICORN_THREADS", "2"))
worker_class = "gthread"
# PDFs (receipts, POs) and Paystack calls can take a few seconds; 60 s is a safety net.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 30
keepalive = 5
# Recycle workers now and then so memory can't creep up indefinitely.
max_requests = 1000
max_requests_jitter = 100
# Only Render's proxy can reach the service, so its forwarded headers are trusted.
forwarded_allow_ips = "*"
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
