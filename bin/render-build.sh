#!/usr/bin/env bash
# Render build for the web service: dependencies, static files, GeoIP database.
# Run as `bash bin/render-build.sh` (no execute bit needed - works when pushed from Windows).
set -o errexit

pip install --upgrade pip
pip install -r requirements/prod.txt -c requirements/constraints.txt
python manage.py collectstatic --noinput
# Sign-in locations ("Accra, Ghana") come from this file. A failed download
# mustn't block a deploy: locations just show as unknown until the next one.
python manage.py update_geoip || echo "WARNING: GeoIP download failed; sign-in locations will show as unknown."
