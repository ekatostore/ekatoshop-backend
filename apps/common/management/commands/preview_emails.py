"""
Write every branded email to HTML (and plain-text) files to review in a browser:

    python manage.py preview_emails                 # → ./email-previews/index.html
    python manage.py preview_emails --out C:\\temp\\emails

Uses sample data (apps/common/email_previews.py); nothing is sent.
"""
from pathlib import Path

from django.core.management.base import BaseCommand

from apps.common.email_previews import render_all


class Command(BaseCommand):
    help = "Render every branded email to HTML files for review (nothing is sent)."

    def add_arguments(self, parser):
        parser.add_argument("--out", default="email-previews", help="Folder to write into.")

    def handle(self, *args, out, **opts):
        folder = Path(out).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        rows = []
        for name, (subject, html, text) in render_all().items():
            (folder / f"{name}.html").write_text(html, encoding="utf-8")
            (folder / f"{name}.txt").write_text(text, encoding="utf-8")
            rows.append(f'<li><a href="{name}.html">{name}</a> - {subject} '
                        f'(<a href="{name}.txt">text version</a>)</li>')
        (folder / "index.html").write_text(
            "<!doctype html><meta charset='utf-8'><title>Ekatostore email previews</title>"
            "<body style='font:15px/1.6 system-ui;max-width:720px;margin:40px auto;padding:0 16px'>"
            "<h1>Ekatostore email previews</h1><p>Sample data only. Try your browser's dark mode too.</p>"
            f"<ul>{''.join(rows)}</ul></body>", encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows)} emails to {folder / 'index.html'}"))
