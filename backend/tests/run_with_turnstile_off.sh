#!/bin/bash
# Run order-path suites with Turnstile blanked, ALWAYS restore .env afterwards.
set -u
cd /app/backend
cp .env /tmp/env.bak
KEY=$(grep '^TURNSTILE_SECRET_KEY=' /tmp/env.bak | cut -d= -f2-)
restore() {
  sed -i "s|^TURNSTILE_SECRET_KEY=.*|TURNSTILE_SECRET_KEY=$KEY|" .env
  if diff <(grep -v '^$' /tmp/env.bak) <(grep -v '^$' .env) >/dev/null; then echo "ENV RESTORED IDENTICAL"; else echo "ENV RESTORE MISMATCH"; fi
  sudo supervisorctl restart backend >/dev/null
}
trap restore EXIT
sed -i 's/^TURNSTILE_SECRET_KEY=.*/TURNSTILE_SECRET_KEY=/' .env
sudo supervisorctl restart backend >/dev/null
sleep 4
timeout 800 python -m pytest "$@" -q -p no:cacheprovider -rf
echo "PYTEST EXIT $?"
