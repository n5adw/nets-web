# nets-web

A live net logger for amateur radio, for your club's own server.

Net control starts a net and logs stations as they check in. Everyone else watches the roster update live from a phone or computer, asks to check in, and chats. When the net closes, its log stays online and can be downloaded as CSV or printed.

**To set it up on a server, follow [INSTALL.md](INSTALL.md).**

## Features

- **Live roster.** Add, edit and remove stations, show who is talking, mark turns done, and put stations back in line.
- **Notes as you go.** Type a note beside any station, before or after its turn. It saves by itself.
- **Queue order.** Emergency first, then Short Time, then first come, first served.
- **Check-in types.** General, Emergency, Short Time, Mobile, Traffic, Relay, Portable/QRP and Announcement.
- **Callsign lookup.** Fills in name, city and state, grid and license class from [callook.info](https://callook.info) (US licenses).
- **Check-in requests.** Anyone can ask to check in without an account. Net control accepts or dismisses each one.
- **Live chat.** Never saved. Net control can delete messages and mute people.
- **Two roles.** Any account can start a net and manage its own roster. Admins can also manage any net, delete nets, remove stations from past logs, and manage accounts.
- **Accounts.** US operators register with their callsign. An admin can add anyone else.
- **Public logs.** CSV export and print, with times in the viewer's time zone.

An open net is closed automatically once it is 12 hours old.

## How it's built

- **Back end:** one Python file, `server.py`, using only the standard library.
- **Database:** SQLite, one file.
- **Front end:** plain JavaScript, HTML and CSS, with no build step.
- **Live updates:** Server-Sent Events.
- **On a server:** nginx in front, with systemd running the app as its own restricted user.

| Path | Purpose |
|---|---|
| `server.py` | HTTP server, API, database, live events and admin commands |
| `static/` | Front end |
| `schema.sql` | Database structure, for reference. The app creates its own tables |
| `deploy/install.sh` | Installs and upgrades the app |
| `deploy/nets-web` | The `sudo nets-web` admin command |
| `deploy/*.service`, `deploy/*.timer` | systemd service and daily backup |
| `tests/` | Automated tests |

## Try it on your own computer

You need Python 3.9 or newer.

```bash
git clone https://github.com/n5adw/nets-web.git
cd nets-web
cp .env.example .env
set -a; . ./.env; set +a
python3 server.py create-admin W1ABC
python3 server.py
```

Use your own callsign. Open <http://127.0.0.1:8091/> and sign in with the temporary password that was printed. `.env.example` explains each setting.

Run the tests with:

```bash
python3 -m unittest discover tests
```

## Privacy and security

- **Rosters and closed logs are public.** They show names, city and state, and notes. Street addresses aren't stored.
- **Passwords** are stored as salted scrypt hashes, and sign-in tokens as SHA-256 hashes.
- **Registering doesn't prove who you are.** It checks that a callsign is licensed, not that the person owns it. Registering never gives admin rights.
- **Other services used:** callook.info receives the callsigns being looked up, and visitors' browsers load fonts from Google Fonts.

## Limits

- Automatic lookup and self-registration cover US licenses only.
- Each open live page uses one server thread. That suits a club net, not thousands of viewers.
- There is no email. An admin resets forgotten passwords.

## License

[MIT](LICENSE)
