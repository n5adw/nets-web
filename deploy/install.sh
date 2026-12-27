#!/bin/bash
# Install or upgrade nets-web on Debian or Ubuntu. See INSTALL.md.
#
# First install:  sudo bash deploy/install.sh --domain nets.example.org [--name "My Club Nets"] [--path /]
# Upgrade:        sudo bash deploy/install.sh
#
# --existing-site  don't create an nginx site; just write the snippet to include in one you already have
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/nets-web
ENVFILE=/etc/nets-web/nets-web.env
BACKUPS=/var/backups/nets-web
SITE=/etc/nginx/sites-available/nets-web.conf
SNIPPET=/etc/nginx/snippets/nets-web.conf
LIMIT=/etc/nginx/conf.d/nets-web-limit.conf

die() { echo "ERROR: $*" >&2; exit 1; }

DOMAIN="" NAME="" BASE="" EXISTING=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:?--domain needs a value}"; shift 2 ;;
    --name) NAME="${2:?--name needs a value}"; shift 2 ;;
    --path) BASE="${2:?--path needs a value}"; shift 2 ;;
    --existing-site) EXISTING=1; shift ;;
    *) die "Unknown option $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || die "Please run with sudo."
[[ -f "$SRC/server.py" ]] || die "Can't find server.py next to the deploy folder."
for c in python3 nginx systemctl; do command -v $c >/dev/null || die "$c isn't installed. See step 2 of INSTALL.md."; done
[[ -d /etc/nginx/sites-available ]] || die "This installer needs the Debian or Ubuntu nginx package."

# --- settings: written once, never overwritten ---
if [[ -f "$ENVFILE" ]]; then
  [[ -z "$DOMAIN$NAME$BASE" ]] || die "Already installed. Change settings in $ENVFILE, then run this again without --domain, --name or --path."
else
  [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || die "Give your domain name, for example: --domain nets.example.org"
  [[ ! "$NAME" =~ [\"\\\$\`] ]] || die "The name can't contain quotes, backslashes, \$ or backticks."
  install -d -m 0755 /etc/nets-web
  cat > "$ENVFILE" <<S
# nets-web settings. After a change, run: sudo bash deploy/install.sh
NETS_DOMAIN="$DOMAIN"
NETS_SITE_NAME="${NAME:-Ham Nets}"
# Where the header's site name links to. Empty = the net list.
NETS_HOME_URL=""
# / for a whole (sub)domain, or a path such as /nets
NETS_BASE_PATH="${BASE:-/}"
NETS_HOST="127.0.0.1"
NETS_PORT="8091"
# Daily backups to keep in $BACKUPS
NETS_BACKUP_KEEP="14"
S
  chmod 0644 "$ENVFILE"
  echo "== Settings saved to $ENVFILE"
fi
set -a
# shellcheck disable=SC1090
. "$ENVFILE"
set +a
P="/$(echo "${NETS_BASE_PATH:-/}" | sed 's#^/*##; s#/*$##')"; [[ "$P" == / ]] && P=""
[[ "$P" =~ ^(/[A-Za-z0-9_-]+)*$ ]] || die "NETS_BASE_PATH in $ENVFILE isn't valid."
[[ "${NETS_PORT:-8091}" =~ ^[0-9]+$ ]] || die "NETS_PORT in $ENVFILE isn't a number."
UPSTREAM="http://127.0.0.1:${NETS_PORT:-8091}"

echo "== Service account"
id nets-web &>/dev/null || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin nets-web
install -d -m 0750 -o nets-web -g nets-web "$BACKUPS"

if [[ -f /var/lib/nets-web/nets.db && -f "$APP/server.py" && -x /usr/local/sbin/nets-web ]]; then
  echo "== Backing up before the upgrade"
  /usr/local/sbin/nets-web backup
fi

echo "== App files -> $APP"
install -d -m 0755 "$APP" "$APP/static"
install -m 0644 "$SRC/server.py" "$APP/server.py"
install -m 0644 "$SRC"/static/* "$APP/static/"
install -m 0755 "$SRC/deploy/nets-web" /usr/local/sbin/nets-web

echo "== Services"
for u in nets-web.service nets-web-backup.service nets-web-backup.timer; do
  install -m 0644 "$SRC/deploy/$u" "/etc/systemd/system/$u"
done
systemctl daemon-reload
systemctl enable --quiet nets-web.service nets-web-backup.timer
systemctl restart nets-web.service
systemctl start nets-web-backup.timer

echo -n "== Waiting for the app to answer "
ok=0
for _ in $(seq 1 20); do
  if python3 -c "import sys,urllib.request; r=urllib.request.urlopen(sys.argv[1], timeout=2); sys.exit(not r.headers.get('Server', '').startswith('nets-web'))" "$UPSTREAM$P/api/me" 2>/dev/null; then ok=1; break; fi
  echo -n "."; sleep 0.5
done
echo
if [[ $ok -ne 1 ]]; then
  journalctl -u nets-web -n 30 --no-pager
  die "The app didn't start. The log is above. If the port is in use, change NETS_PORT in $ENVFILE."
fi

echo "== nginx"
SAVE="$(mktemp -d)"; trap 'rm -rf "$SAVE"' EXIT
[[ ! -f "$SNIPPET" ]] || cp -a "$SNIPPET" "$SAVE/snippet"
[[ ! -f "$LIMIT" ]] || cp -a "$LIMIT" "$SAVE/limit"
NEWSITE=0
install -d /etc/nginx/snippets

echo "limit_req_zone \$binary_remote_addr zone=nets_web_login:10m rate=5r/m;" > "$LIMIT"

proxy() {
  cat <<S
    client_max_body_size 64k;
    proxy_pass $UPSTREAM;
    proxy_http_version 1.1;
    proxy_set_header Host \$http_host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-Host \$http_host;
    proxy_set_header Connection "";
S
}
{
  echo "# Written by nets-web's install.sh, which replaces this file on every upgrade."
  [[ -z "$P" ]] || echo "location = $P { return 301 $P/; }"
  for a in login register; do
    echo "location = $P/api/$a {"
    echo "    limit_req zone=nets_web_login burst=5 nodelay;"
    echo "    limit_req_status 429;"
    proxy
    echo "}"
  done
  if [[ -n "$P" ]]; then echo "location ^~ $P/ {"; else echo "location / {"; fi
  proxy
  echo "    # Live updates are one long response: pass them on at once and keep them open."
  echo "    proxy_buffering off;"
  echo "    proxy_read_timeout 3600s;"
  echo "}"
} > "$SNIPPET"

if [[ $EXISTING -eq 0 && ! -f "$SITE" ]] && ! grep -RqsF "snippets/nets-web.conf" /etc/nginx/sites-enabled/; then
  NEWSITE=1
  {
    echo "# Created by nets-web's install.sh. Upgrades leave this file alone; certbot adds HTTPS to it."
    echo "server {"
    echo "    listen 80;"
    [[ ! -e /proc/net/if_inet6 ]] || echo "    listen [::]:80;"
    echo "    server_name $NETS_DOMAIN;"
    echo "    include snippets/nets-web.conf;"
    echo "}"
  } > "$SITE"
  ln -sf "$SITE" /etc/nginx/sites-enabled/nets-web.conf
fi

if nginx -t; then
  systemctl reload-or-restart nginx
else
  echo "nginx config test failed. Putting the old nginx files back."
  rm -f "$SNIPPET" "$LIMIT"
  [[ $NEWSITE -eq 0 ]] || rm -f "$SITE" /etc/nginx/sites-enabled/nets-web.conf
  [[ ! -f "$SAVE/snippet" ]] || cp -a "$SAVE/snippet" "$SNIPPET"
  [[ ! -f "$SAVE/limit" ]] || cp -a "$SAVE/limit" "$LIMIT"
  die "nginx was not changed. Fix the problem shown above and run this again."
fi

echo
echo "nets-web $(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$APP/server.py") is running."
if ! grep -RqsF "snippets/nets-web.conf" /etc/nginx/sites-enabled/; then
  echo "NEXT: add this line inside your site's HTTPS server block, then run: sudo nginx -t && sudo systemctl reload nginx"
  echo "    include snippets/nets-web.conf;"
elif [[ -f "$SITE" ]] && ! grep -q "ssl_certificate" "$SITE"; then
  echo "NEXT: turn on HTTPS (sign-in won't work without it):  sudo certbot --nginx --redirect -d $NETS_DOMAIN"
fi
echo "Address: https://$NETS_DOMAIN$P/"
