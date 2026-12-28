# Install nets-web on a fresh server

These steps set up nets-web on its own address, such as `https://nets.example.org/`, with HTTPS and daily backups. Allow about 30 minutes, plus time for DNS to update.

Tested on Debian 13. Debian 12 and Ubuntu 22.04 or 24.04 should also work, but haven't been tested.

To add it to a website you already run, see [Add it to an existing nginx site](#add-it-to-an-existing-nginx-site).

## 1. Before you start

You need:

- **A Linux server** that the internet can reach on ports 80 and 443. The smallest virtual server from any host is enough for a club net.
- **A login on it that can use `sudo`.**
- **A domain name.** In your domain's DNS settings, add an `A` record for the name you want, pointing to the server's IPv4 address. Add an `AAAA` record only if the server has working IPv6.

On a home connection, also forward ports 80 and 443 on your router to the server.

Wherever you see `nets.example.org` below, use your own name. Check that it points to your server before you go on:

```bash
getent hosts nets.example.org
```

## 2. Install the packages

```bash
sudo apt update
sudo apt install -y git nginx python3 tzdata certbot python3-certbot-nginx
```

nets-web itself needs nothing from pip or npm.

## 3. Open the firewall

Skip this if your hosting company's firewall handles it, but make sure ports 80 and 443 are open there.

```bash
sudo apt install -y ufw
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
```

Allow OpenSSH before you enable the firewall, or you'll lock yourself out. If SSH uses a port other than 22, allow that port instead.

## 4. Download and install nets-web

```bash
cd ~
git clone https://github.com/n5adw/nets-web.git
cd nets-web
sudo bash deploy/install.sh --domain nets.example.org --name "My Club Nets"
```

The installer creates a separate `nets-web` user, starts the app, sets up nginx and turns on daily backups. It finishes by telling you to turn on HTTPS.

## 5. Turn on HTTPS

```bash
sudo certbot --nginx --redirect -d nets.example.org
```

Certbot asks for an email address and for you to accept the Let's Encrypt terms. It then gets a free certificate and sends plain http visitors to https. It renews the certificate by itself. To check that renewal will work:

```bash
sudo certbot renew --dry-run
```

**Don't skip HTTPS.** Browsers won't keep you signed in without it.

## 6. Create the first admin

Use your own callsign:

```bash
sudo nets-web create-admin W1ABC "Your Name"
```

It prints a temporary password. Open `https://nets.example.org/`, sign in with it, and choose a new password when asked.

From then on:

- Operators with a US license can register themselves. The app checks that the callsign is licensed, but can't check that the person owns it.
- Add everyone else, including operators outside the US, from the **Admin** page.
- Every account can start nets. To let someone delete nets and manage accounts too, choose **Make admin** beside their callsign on the **Admin** page.

## 7. Check that it works

1. Sign in and start a net.
2. Open the same net on your phone.
3. Add a station. It should appear on the phone within a second or two.
4. Close the net and download its CSV log.

## Settings

Settings are in `/etc/nets-web/nets-web.env`. Upgrades never overwrite this file.

| Setting | Meaning |
|---|---|
| `NETS_DOMAIN` | Your domain name. Used when the nginx site is first created and in messages |
| `NETS_SITE_NAME` | Name in the header and page titles |
| `NETS_HOME_URL` | Where that name links to. Empty means the net list |
| `NETS_BASE_PATH` | `/`, or a path such as `/nets` |
| `NETS_HOST` | Leave this as `127.0.0.1` |
| `NETS_PORT` | Port the app uses on the server itself |
| `NETS_BACKUP_KEEP` | How many daily backups to keep |

After a change, run the installer again with no options:

```bash
cd ~/nets-web
sudo bash deploy/install.sh
```

To change the domain name later, also edit `server_name` in `/etc/nginx/sites-available/nets-web.conf` and repeat step 5.

## Backups

The database is backed up every night at about 3:30 to `/var/backups/nets-web`. The newest 14 copies are kept. To make one now and see what's there:

```bash
sudo nets-web backup
sudo nets-web list-backups
```

**Keep a copy somewhere else too.** These backups are on the same disk as the database, so losing the server loses both. From your own computer, this fetches the newest one:

```bash
ssh -t YOU@nets.example.org 'sudo sh -c "cp \$(ls -1 /var/backups/nets-web/nets-*.db | tail -n 1) /home/YOU/nets-copy.db && chown YOU /home/YOU/nets-copy.db"'
scp YOU@nets.example.org:nets-copy.db .
ssh YOU@nets.example.org rm nets-copy.db
```

Backups contain password hashes, names and locations. Keep them private.

### Restore a backup

```bash
sudo nets-web restore /var/backups/nets-web/nets-YYYYMMDD-HHMMSS.db
```

It checks the file, asks you to type `yes`, and sets the current database aside first. The site is down for a few seconds.

To move to a new server, do steps 1 to 5 there, copy a backup over, and restore it. Skip step 6, because your accounts are in the backup.

## Upgrade

```bash
cd ~/nets-web
git pull
sudo bash deploy/install.sh
```

This backs up the database, installs the new version and restarts the app. Browsers reconnect by themselves, but the restart clears live chat, so avoid upgrading during a net.

To go back to an earlier version, find it with `git log --oneline`, then:

```bash
git checkout COMMIT
sudo bash deploy/install.sh
```

Run `git checkout main` before your next upgrade.

## Add it to an existing nginx site

Follow steps 2 and 4, but install with a path and `--existing-site`:

```bash
sudo bash deploy/install.sh --domain example.org --path /nets --name "My Club Nets" --existing-site
```

Then add this line inside your site's HTTPS `server { }` block:

```nginx
include snippets/nets-web.conf;
```

Test and reload nginx:

```bash
sudo nginx -t && sudo systemctl reload nginx
```

Your site will be at `https://example.org/nets/`. Continue from step 6.

## Troubleshooting

| Problem | Try |
|---|---|
| Is it running? | `sudo nets-web status` |
| See the app's log | `sudo journalctl -u nets-web -n 50` |
| Page says "502 Bad Gateway" | The app isn't running. Check its log, then `sudo systemctl restart nets-web` |
| You see "Welcome to nginx" | The address doesn't match `server_name` in `/etc/nginx/sites-available/nets-web.conf` |
| You sign in but aren't signed in | You're on `http://`. Do step 5 |
| Certbot fails | Your domain must point to this server and port 80 must be open to the internet |
| "Too many requests" when signing in | Wait a minute. Sign-in attempts are limited |
| Forgotten password | An admin can reset it on the Admin page, or run `sudo nets-web reset-password CALL` |
| Registering says the FCC lookup isn't answering | callook.info may be down, or the server can't reach the internet |

## Uninstall

This deletes the app, its data and its backups. Copy a backup elsewhere first if you might want it.

```bash
sudo systemctl disable --now nets-web.service nets-web-backup.timer
sudo rm -f /etc/systemd/system/nets-web.service /etc/systemd/system/nets-web-backup.service /etc/systemd/system/nets-web-backup.timer
sudo rm -f /etc/nginx/sites-enabled/nets-web.conf /etc/nginx/sites-available/nets-web.conf
sudo rm -f /etc/nginx/snippets/nets-web.conf /etc/nginx/conf.d/nets-web-limit.conf
sudo rm -rf /opt/nets-web /etc/nets-web /var/lib/nets-web /var/backups/nets-web /usr/local/sbin/nets-web
sudo systemctl daemon-reload
sudo nginx -t && sudo systemctl reload nginx
sudo userdel nets-web
```

To delete the certificate too, run `sudo certbot delete --cert-name nets.example.org`.

If you used `--existing-site`, remove the `include` line from your site before you run these commands, and keep your certificate.
