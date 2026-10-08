"""
Download / refresh the local IP-location database used for session and
sign-in locations.

    python manage.py update_geoip                      # DB-IP City Lite (free, no account)
    python manage.py update_geoip --provider maxmind   # GeoLite2 City (MAXMIND_LICENSE_KEY)
    python manage.py update_geoip --file C:\\path\\city.mmdb   # install a file you downloaded
    python manage.py update_geoip --check 41.66.200.12  # test a lookup

Run it monthly (both providers publish monthly). DB-IP Lite is CC BY 4.0: show
"IP geolocation by DB-IP" (linking https://db-ip.com) where locations appear.
"""
import gzip
import io
import os
import shutil
import tarfile
import tempfile
import urllib.request
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

DBIP_URL = "https://download.db-ip.com/free/dbip-city-lite-{ym}.mmdb.gz"
DBIP_ASN_URL = "https://download.db-ip.com/free/dbip-asn-lite-{ym}.mmdb.gz"
MAXMIND_URL = ("https://download.maxmind.com/app/geoip_download?edition_id=GeoLite2-City"
               "&license_key={key}&suffix=tar.gz")


class Command(BaseCommand):
    help = "Download or install the IP-location database (.mmdb)."

    def add_arguments(self, parser):
        parser.add_argument("--provider", choices=["dbip", "maxmind"],
                            default=getattr(settings, "GEOIP_PROVIDER", "dbip"))
        parser.add_argument("--file", help="Install this .mmdb (or .mmdb.gz) instead of downloading.")
        parser.add_argument("--check", metavar="IP", help="Look up an IP after installing.")
        parser.add_argument("--skip-download", action="store_true",
                            help="Only run --check against the installed file.")

    def handle(self, *args, **o):
        target = settings.GEOIP_DB_PATH
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not o["skip_download"]:
            if o["file"]:
                data = self._read_local(o["file"])
                source = o["file"]
            elif o["provider"] == "maxmind":
                data, source = self._maxmind()
            else:
                data, source = self._dbip()
            self._install(data, target)
            self.stdout.write(self.style.SUCCESS(f"Installed {source} -> {target} "
                                                 f"({len(data) / 1e6:.1f} MB)"))
            if not o["file"]:
                self._install_asn(o["provider"])
        from apps.accounts.clientinfo import locate, reload_database
        reload_database()
        if o["check"]:
            self.stdout.write(f"{o['check']} -> {locate(o['check'])}")
        self.stdout.write("Restart the app servers so every worker loads the new file.")

    # ------------------------------------------------------------------ sources
    def _get(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": "ekatostore-geoip/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https URLs
            return r.read()

    def _dbip(self, url_template=DBIP_URL, label="DB-IP City Lite"):
        today = date.today()
        months = [today.strftime("%Y-%m"),
                  (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")]
        last_err = None
        for ym in months:                       # this month's file may not be out yet
            url = url_template.format(ym=ym)
            try:
                return gzip.decompress(self._get(url)), url
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        raise CommandError(f"Couldn't download {label}: {last_err}")

    def _install_asn(self, provider):
        """The network-provider database ("Ghana · MTN"). Best-effort: if it can't be fetched,
        locations show the country only - a deploy must never fail over it."""
        target = settings.GEOIP_ASN_DB_PATH
        try:
            if provider == "maxmind":
                key = getattr(settings, "MAXMIND_LICENSE_KEY", "")
                blob = self._get(MAXMIND_URL.format(key=key).replace("GeoLite2-City", "GeoLite2-ASN"))
                with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                    member = next(m for m in tar.getmembers() if m.name.endswith(".mmdb"))
                    data, source = tar.extractfile(member).read(), "MaxMind GeoLite2-ASN"
            else:
                data, source = self._dbip(DBIP_ASN_URL, "DB-IP ASN Lite")
            self._install(data, target)
            self.stdout.write(self.style.SUCCESS(f"Installed {source} -> {target} ({len(data) / 1e6:.1f} MB)"))
        except Exception as exc:  # noqa: BLE001
            self.stdout.write(self.style.WARNING(f"Network database not updated ({exc}); "
                                                 "locations will show the country only."))

    def _maxmind(self):
        key = getattr(settings, "MAXMIND_LICENSE_KEY", "")
        if not key:
            raise CommandError("Set MAXMIND_LICENSE_KEY in .env (free account at maxmind.com).")
        blob = self._get(MAXMIND_URL.format(key=key))
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            member = next((m for m in tar.getmembers() if m.name.endswith(".mmdb")), None)
            if member is None:
                raise CommandError("No .mmdb in the MaxMind download.")
            return tar.extractfile(member).read(), "MaxMind GeoLite2-City"

    def _read_local(self, path):
        with open(path, "rb") as f:
            data = f.read()
        return gzip.decompress(data) if path.endswith(".gz") else data

    # ------------------------------------------------------------------ install
    def _install(self, data, target):
        try:
            import maxminddb
        except ImportError as exc:
            raise CommandError("pip install maxminddb (it's in requirements/base.txt).") from exc
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), suffix=".mmdb")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:                                     # refuse to install a broken file
            reader = maxminddb.open_database(tmp)
            reader.get("8.8.8.8")
            reader.close()
        except Exception as exc:  # noqa: BLE001
            os.remove(tmp)
            raise CommandError(f"Downloaded file isn't a valid .mmdb: {exc}") from exc
        try:
            shutil.move(tmp, target)             # atomic on the same volume
        except PermissionError as exc:
            os.remove(tmp)
            raise CommandError(
                f"{target} is in use (Windows locks open files). Stop the server, run this "
                f"again, then start it.") from exc
