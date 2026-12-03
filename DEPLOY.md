# Deploying Bovey Roofing

The site auto-deploys on every push to `main` (see `.github/workflows/deploy.yml`):
the self-hosted runner runs `git fetch` + `git reset --hard origin/main` in `$DEPLOY_PATH`,
then `sudo systemctl restart boveyroof`.

## Runtime data (staff uploads)

Staff photo uploads need somewhere to live that is **not** tracked by git:

| What | Where |
| --- | --- |
| SQLite database (staff accounts, photo list) | `<data dir>/site.db` |
| Uploaded photos | `<data dir>/uploads/` |
| Session secret key (auto-created) | `<data dir>/secret_key` |

`<data dir>` is `$BOVEY_DATA_DIR` if set, otherwise `instance/` next to the repo.
`git reset --hard` does not touch untracked or git-ignored files, so uploads survive deploys.

**Recommended on the server:** keep the data outside the web folder.

```bash
sudo mkdir -p /var/lib/boveyroof
sudo chown <service user>:<service user> /var/lib/boveyroof   # often www-data
sudo chmod 750 /var/lib/boveyroof
```

Find the service user and app folder with `systemctl cat boveyroof` (`User=`, `WorkingDirectory=`).
Then tell the service where the data lives:

```bash
sudo systemctl edit boveyroof
```

```ini
[Service]
Environment=BOVEY_DATA_DIR=/var/lib/boveyroof
```

```bash
sudo systemctl restart boveyroof
```

If you skip `BOVEY_DATA_DIR`, the service user must be able to write to `<app folder>/instance/`.

Optional: set `BOVEY_SECRET_KEY` in the same place to use your own session key instead of the auto-created one.

## Staff accounts

Create (or reset the password of) a staff login. Run it **as the service user** and with the
**same `BOVEY_DATA_DIR`** as the service, otherwise it writes to a different database:

```bash
cd <app folder>
sudo -u <service user> BOVEY_DATA_DIR=/var/lib/boveyroof <venv>/bin/flask --app wsgi create-staff <username>
sudo -u <service user> BOVEY_DATA_DIR=/var/lib/boveyroof <venv>/bin/flask --app wsgi list-staff
```

Passwords must be at least 10 characters. Staff log in at `https://boveyroofing.co.uk/staff`
(there is also a small "Staff login" link in the site footer).

## Reverse proxy (nginx)

Photos are uploaded through the site, and nginx's default request limit is 1 MB. Allow uploads:

```nginx
client_max_body_size 40M;
```

The app accepts up to 40 MB per upload request. Make sure the proxy passes
`X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` (the app uses `ProxyFix`),
so the login cookie is marked Secure over HTTPS.

## Optional: smaller uploads

If Pillow is installed in the app's virtualenv (`pip install pillow`), uploaded photos
larger than 2000px are resized automatically. Without it they are stored as uploaded.
The deploy workflow does not run `pip install`, so install it by hand if wanted.

## Backups

Back up `<data dir>` (`site.db` and `uploads/`) — it is the only copy of staff-added photos
and accounts.
