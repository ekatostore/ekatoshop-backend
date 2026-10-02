"""
Wait until the database has every migration applied - the worker's pre-deploy step.

The API applies migrations in its own pre-deploy step, but the worker deploys
separately and can start first. When it does, code that needs new tables or
columns fails - e.g. the scheduler crashed on "relation
django_celery_beat_crontabschedule does not exist" while the worker kept
running without it. Waiting here means the new worker only starts on an
up-to-date database. If the API never migrates (its deploy failed), this times
out, the worker's deploy fails, and the old worker keeps running.

    python manage.py wait_for_migrations --timeout 600
"""
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor


class Command(BaseCommand):
    help = "Wait until every migration is applied (run before the worker starts)."

    def add_arguments(self, parser):
        parser.add_argument("--timeout", type=int, default=600, help="Give up after this many seconds (default 600).")
        parser.add_argument("--interval", type=int, default=10, help="Seconds between checks (default 10).")

    def pending(self):
        connection = connections[DEFAULT_DB_ALIAS]
        try:
            executor = MigrationExecutor(connection)
            return executor.migration_plan(executor.loader.graph.leaf_nodes())
        finally:
            connection.close()          # a fresh look next time

    def handle(self, *args, timeout, interval, **options):
        deadline = time.monotonic() + timeout
        while True:
            try:
                plan = self.pending()
                problem = f"{len(plan)} migration(s) not applied yet" if plan else ""
            except Exception as exc:    # the database isn't reachable yet
                plan, problem = None, f"database not ready ({exc.__class__.__name__})"
            if plan == []:
                self.stdout.write(self.style.SUCCESS("Database is up to date."))
                return
            if time.monotonic() >= deadline:
                raise CommandError(f"Gave up after {timeout}s: {problem}. Has the API's deploy (which runs migrate) failed?")
            self.stdout.write(f"Waiting: {problem}...")
            time.sleep(interval)
