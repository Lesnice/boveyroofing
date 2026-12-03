from flask import (
    Flask, render_template, request, redirect, url_for, session, flash,
    abort, g, send_from_directory,
)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
import click
import hmac
import os
import secrets
import smtplib
import sqlite3
import time
import uuid
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Runtime data (database, uploaded photos, secret key) lives OUTSIDE the git-tracked
# files so a deploy (git reset --hard) never wipes staff uploads.
DATA_DIR = os.environ.get("BOVEY_DATA_DIR") or os.path.join(os.path.dirname(BASE_DIR), "instance")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "site.db")
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _load_secret_key():
    """Use BOVEY_SECRET_KEY if set, otherwise create and persist a random key."""
    env_key = os.environ.get("BOVEY_SECRET_KEY")
    if env_key:
        return env_key
    path = os.path.join(DATA_DIR, "secret_key")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    with open(path) as f:
        return f.read().strip()


# Create the Flask app instance
app = Flask(__name__)
app.config.update(
    SECRET_KEY=_load_secret_key(),
    MAX_CONTENT_LENGTH=40 * 1024 * 1024,  # per request (several photos at once)
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)


class _Session(SecureCookieSessionInterface):
    # Mark the cookie Secure whenever the request came in over HTTPS (works behind
    # the proxy via ProxyFix) while still allowing plain http://localhost for dev.
    def get_cookie_secure(self, app):
        return request.is_secure


app.session_interface = _Session()

app.wsgi_app = ProxyFix(
    app.wsgi_app,
    x_for=1,
    x_proto=1,
    x_host=1,
    x_prefix=1
)


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# Photos that shipped with the site. (kind 'static' = file under static/images)
# Listed oldest first; newest photos are shown first on the site.
SEED_PHOTOS = [
    ("images/roof4.jpg", "Roofing project", 1, 0),
    ("images/roof3.jpg", "Roofing project", 1, 0),
    ("images/roof2.jpg", "Roofing project", 1, 0),
    ("images/roof1.jpg", "Roofing project", 1, 0),
    ("images/gallery/gallery7.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery6.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery5.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery4.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery3.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery2.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery1.jpg", "Bovey Roofing project photo", 0, 1),
    ("images/gallery/gallery12.jpg", "Slate roof with scaffolding access", 1, 1),
    ("images/gallery/gallery11.jpg", "New cedar shingle roof being laid", 1, 1),
    ("images/gallery/gallery10.jpg", "Slate roof", 1, 1),
    ("images/gallery/gallery9.jpg", "New grey tiles and flat roof section", 1, 1),
    ("images/gallery/gallery8.jpg", "Cedar shingle roof on a stone-built extension", 1, 1),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- 'static' (shipped with site) or 'upload'
    filename TEXT NOT NULL,
    alt TEXT NOT NULL DEFAULT '',
    in_carousel INTEGER NOT NULL DEFAULT 1,
    in_gallery INTEGER NOT NULL DEFAULT 1,
    added_by TEXT,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = connect_db()
    try:
        conn.executescript(SCHEMA)
        # Seed once only, so photos staff later delete stay deleted.
        cur = conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('seeded', '1')")
        if cur.rowcount:
            conn.executemany(
                "INSERT INTO photos (kind, filename, alt, in_carousel, in_gallery) "
                "VALUES ('static', ?, ?, ?, ?)",
                SEED_PHOTOS,
            )
        conn.commit()
    finally:
        conn.close()


init_db()


def get_db():
    if "db" not in g:
        g.db = connect_db()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def photo_url(photo):
    if photo["kind"] == "upload":
        return url_for("media", filename=photo["filename"])
    return url_for("static", filename=photo["filename"])


app.jinja_env.globals["photo_url"] = photo_url


@app.route("/media/<path:filename>")
def media(filename):
    return send_from_directory(UPLOAD_DIR, filename, max_age=60 * 60 * 24 * 30)


# ---------------------------------------------------------------------------
# Public pages
# ---------------------------------------------------------------------------
@app.route('/')
def index():
    carousel_photos = get_db().execute(
        "SELECT * FROM photos WHERE in_carousel = 1 ORDER BY id DESC"
    ).fetchall()
    return render_template('index.html', active_page=request.endpoint, carousel_photos=carousel_photos)

@app.route('/about')
def about():
    return render_template('about.html', active_page=request.endpoint)

@app.route('/services')
def services():
    return render_template('services.html', active_page=request.endpoint)

@app.route('/contact')
def contact():
    return render_template('contact.html', active_page=request.endpoint)

@app.route('/gallery')
def gallery():
    gallery_photos = get_db().execute(
        "SELECT * FROM photos WHERE in_gallery = 1 ORDER BY id DESC"
    ).fetchall()
    return render_template('gallery.html', active_page=request.endpoint, gallery_photos=gallery_photos)


# Email sending function
def send_email(name, sender_email, message):
    recipient_email = "boveyroofing@outlook.com"
    subject = "New Contact Form Submission"
    email_body = f"Name: {name}\nEmail: {sender_email}\nMessage:\n{message}"

    # SMTP Configuration (For Outlook)
    smtp_server = "smtp.office365.com"
    smtp_port = 587
    smtp_username = "your_outlook_email@outlook.com"  # Use your Outlook email here
    smtp_password = "your_password"  # Replace with the actual password or use an environment variable

    try:
        server = smtplib.SMTP(smtp_server, smtp_port)
        server.starttls()  # Secure the connection
        server.login(smtp_username, smtp_password)
        email_message = f"Subject: {subject}\n\n{email_body}"
        server.sendmail(smtp_username, recipient_email, email_message)
        server.quit()
        return "Email sent successfully!"
    except Exception as e:
        return f"Error sending email: {e}"

# Route to handle form submission
@app.route("/send-email", methods=["POST"])
def handle_form():
    name = request.form.get("name")
    email = request.form.get("email")
    message = request.form.get("message")

    if name and email and message:
        result = send_email(name, email, message)
        return result
    return "Error: Missing form fields!"


# ---------------------------------------------------------------------------
# Staff area
# ---------------------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def check_csrf():
    if request.method == "POST" and request.path.startswith("/staff"):
        sent = request.form.get("csrf_token", "")
        if not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400, "Your session expired. Please go back, refresh the page and try again.")


@app.after_request
def staff_no_cache(resp):
    if request.path.startswith("/staff"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def staff_required(view):
    from functools import wraps

    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("staff"):
            return redirect(url_for("staff_login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


# Very small in-memory brute-force guard: 5 failures per IP per 15 minutes.
_failed = {}
MAX_FAILS, WINDOW = 5, 15 * 60


def _locked_out(ip):
    now = time.time()
    fails = [t for t in _failed.get(ip, []) if now - t < WINDOW]
    _failed[ip] = fails
    return len(fails) >= MAX_FAILS


# Hash compared against when the username is unknown, so timing doesn't reveal it.
_DUMMY_HASH = generate_password_hash(secrets.token_hex(8))


@app.route("/staff/login", methods=["GET", "POST"])
def staff_login():
    if session.get("staff"):
        return redirect(url_for("staff_dashboard"))

    if request.method == "POST":
        ip = request.remote_addr or "?"
        if _locked_out(ip):
            flash("Too many failed attempts. Please wait 15 minutes and try again.", "error")
            return render_template("staff_login.html"), 429

        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        row = get_db().execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
        ok = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, password)
        if row and ok:
            _failed.pop(ip, None)
            session.clear()
            session.permanent = True
            session["staff"] = row["username"]
            nxt = request.args.get("next", "")
            if not (nxt.startswith("/staff") and not nxt.startswith("//")):
                nxt = url_for("staff_dashboard")
            return redirect(nxt)
        _failed.setdefault(ip, []).append(time.time())
        flash("Incorrect username or password.", "error")
        return render_template("staff_login.html"), 401

    return render_template("staff_login.html")


@app.route("/staff/logout", methods=["POST"])
def staff_logout():
    session.clear()
    flash("You have been logged out.", "ok")
    return redirect(url_for("staff_login"))


@app.route("/staff")
@staff_required
def staff_dashboard():
    photos = get_db().execute("SELECT * FROM photos ORDER BY id DESC").fetchall()
    return render_template("staff_dashboard.html", photos=photos)


# File type check by content (not just the name the browser sends).
def _detect_image_ext(head):
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


def _shrink(path, ext):
    """If Pillow is installed, downscale huge phone photos. Otherwise keep as is."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if max(im.size) <= 2000:
                return
            im.thumbnail((2000, 2000))
            if ext == ".jpg":
                im.convert("RGB").save(path, "JPEG", quality=85, optimize=True)
            elif ext == ".png":
                im.save(path, "PNG", optimize=True)
            else:
                im.save(path, "WEBP", quality=85)
    except Exception:
        pass  # keep the original if anything goes wrong


@app.route("/staff/upload", methods=["POST"])
@staff_required
def staff_upload():
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if not files:
        flash("Please choose at least one photo.", "error")
        return redirect(url_for("staff_dashboard"))

    in_carousel = 1 if request.form.get("in_carousel") else 0
    in_gallery = 1 if request.form.get("in_gallery") else 0
    if not (in_carousel or in_gallery):
        flash("Tick at least one place for the photo to appear (carousel and/or gallery).", "error")
        return redirect(url_for("staff_dashboard"))

    caption = request.form.get("caption", "").strip()[:150] or "Bovey Roofing project photo"
    db = get_db()
    added, rejected = 0, []
    for f in files:
        ext = _detect_image_ext(f.stream.read(16))
        f.stream.seek(0)
        if not ext:
            rejected.append(f.filename)
            continue
        name = uuid.uuid4().hex + ext
        path = os.path.join(UPLOAD_DIR, name)
        f.save(path)
        _shrink(path, ext)
        db.execute(
            "INSERT INTO photos (kind, filename, alt, in_carousel, in_gallery, added_by) "
            "VALUES ('upload', ?, ?, ?, ?, ?)",
            (name, caption, in_carousel, in_gallery, session["staff"]),
        )
        added += 1
    db.commit()

    if added:
        flash(f"{added} photo{'s' if added != 1 else ''} added.", "ok")
    if rejected:
        flash("Not added (only JPG, PNG or WebP photos are accepted): " + ", ".join(rejected), "error")
    return redirect(url_for("staff_dashboard"))


@app.route("/staff/photos/<int:photo_id>/delete", methods=["POST"])
@staff_required
def staff_delete(photo_id):
    db = get_db()
    photo = db.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if not photo:
        abort(404)
    db.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
    db.commit()
    if photo["kind"] == "upload":
        try:
            os.remove(os.path.join(UPLOAD_DIR, photo["filename"]))
        except OSError:  # already gone, or briefly locked: the row is removed so it is no longer shown
            pass
    flash("Photo removed from the site.", "ok")
    return redirect(url_for("staff_dashboard"))


@app.errorhandler(413)
def too_large(_e):
    flash("That upload was too large. Try fewer photos at once (max 40 MB in total).", "error")
    return redirect(url_for("staff_dashboard"))


# ---------------------------------------------------------------------------
# Command line: create / reset staff accounts
#   flask --app wsgi create-staff <username>
# ---------------------------------------------------------------------------
@app.cli.command("create-staff")
@click.argument("username")
@click.password_option()
def create_staff(username, password):
    """Create a staff login (or reset the password if it already exists)."""
    username = username.strip().lower()
    if len(password) < 10:
        raise click.ClickException("Password must be at least 10 characters.")
    conn = connect_db()
    conn.execute(
        "INSERT INTO staff (username, password_hash) VALUES (?, ?) "
        "ON CONFLICT(username) DO UPDATE SET password_hash = excluded.password_hash",
        (username, generate_password_hash(password)),
    )
    conn.commit()
    conn.close()
    click.echo(f"Staff account '{username}' saved.")


@app.cli.command("list-staff")
def list_staff():
    """List staff usernames."""
    conn = connect_db()
    for row in conn.execute("SELECT username FROM staff ORDER BY username"):
        click.echo(row["username"])
    conn.close()
