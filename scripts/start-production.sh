#!/bin/sh
set -eu
umask 077
python manage.py migrate --noinput
# Explicit opt-in for a synthetic-only development service. The command refuses
# production, real rosters and conflicting accounts before modifying member data.
if [ "${DEMO_LOGIN_ENABLED:-false}" = "true" ]; then
    python manage.py seed_demo --enable-login
fi
python manage.py bootstrap_roles
# Clear only derived STATIC_ROOT so superseded redacted copies are not served.
if [ "${APP_MODE:-production}" = development ]; then
    python manage.py collectstatic --clear --noinput
else
    python manage.py collectstatic --clear --noinput --ignore 'portal/videos/*'
fi
# SQLite: one synchronous worker; use a supported PostgreSQL migration before scaling.
exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 30 --error-logfile -
