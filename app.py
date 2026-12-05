"""
app.py
------
This is the main file of our project. Running this file starts the website.

Pages so far:
    /                      -> Home page
    /events                -> List of all upcoming events (public)
    /login                 -> ONE common login page (Volunteer, NGO Admin, Donor)
    /register-volunteer    -> Volunteer registration form
    /register-ngo          -> NGO registration form
    /register-donor        -> Donor registration form
    /logout                -> Log out
    /change-password       -> Change password (all three roles)
    /verify-email          -> Enter the 6-digit code emailed after registration
    /forgot-password       -> Ask for a password-reset code by email
    /reset-password        -> Enter the code + a new password
    /dashboard             -> Sends the user to the correct dashboard
    /volunteer/...         -> Volunteer module (Step 6): dashboard, events, apply,
                              applications, approved events, attendance, profile
    /ngo/...               -> NGO Admin module (Steps 7-9): dashboard, registered
                              volunteers, NGO profile, add / edit / delete events,
                              event details and participation, applications
                              (approve / reject), Entry/Exit desk: attendance and hours
                              from Volunteer IDs (Step 10),
                              donations received
    /donor/...             -> Donor module: dashboard, NGOs, donate, history, profile
    /admin/...             -> Super admin: checks that every NGO is genuine (verify / reject)
    /donor/ngo/<id>, /volunteer/ngo/<id> -> NGO page with photo gallery, website and upcoming events
    /ngo-gallery/<id>      -> one gallery photo (any logged-in user)
    /ngo-photo/<id>        -> NGO photo (any logged-in user; the NGO uploads it on its profile page)
    /volunteer/qr.png      -> the volunteer's own QR code (it contains the Volunteer ID; ?download=1 saves it)
    /admin/volunteers      -> super admin: list volunteers and issue a NEW Volunteer ID / QR code if one is lost
    /certificate/<id>      -> NGO registration certificate (super admin and the NGO itself)
    /volunteer/certificates      -> Volunteer certificates earned from events and hours (generate / view)
    /volunteer-certificate/<code> -> One printable volunteer certificate (the volunteer, the issuing NGO, super admin)
    /ngo/certificates            -> Volunteer certificates issued by this NGO
    /verify-certificate          -> PUBLIC page: anyone can check a certificate ID is genuine
"""

import os
import re
import math
import secrets
import smtplib
import sqlite3
from email.message import EmailMessage
from functools import wraps
from datetime import date, datetime, timedelta, timezone

from flask import (Flask, render_template, request, redirect, url_for, session, flash, send_from_directory, abort,
                   jsonify, make_response, get_flashed_messages)
from werkzeug.security import generate_password_hash, check_password_hash

from qr_code import make_qr_png
from database import (get_db_connection, init_db, seed_sample_data, seed_donor_data, seed_super_admin,
                      generate_volunteer_code, normalize_volunteer_code,
                      generate_certificate_code, normalize_certificate_code)

# Create the Flask application
app = Flask(__name__)

# The secret key is used by Flask to protect (sign) the login session.
# For a real website this should be a long random value kept private.
# (If you set an environment variable called SECRET_KEY it is used instead.)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-for-college-project")

# Email verification switch. 1 = new accounts must verify their email before login (default).
# Set the environment variable  NGO_REQUIRE_VERIFICATION=0  to switch it off (e.g. for a quick demo).
app.config["REQUIRE_EMAIL_VERIFICATION"] = os.environ.get("NGO_REQUIRE_VERIFICATION", "1") != "0"

# NGO registration certificates are saved in this folder (outside "static", so they are NOT public:
# only the super admin and the NGO itself can open them, through the /certificate/<id> page).
BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))
CERTIFICATE_FOLDER = os.path.join(BASE_FOLDER, "uploads", "certificates")
MAX_CERTIFICATE_BYTES = 2 * 1024 * 1024                       # 2 MB per certificate

# NGO photos (logo / picture) are saved here. They are shown to logged-in volunteers and donors.
PHOTO_FOLDER = os.path.join(BASE_FOLDER, "uploads", "ngo_photos")
MAX_PHOTO_BYTES = 2 * 1024 * 1024                             # 2 MB per photo
MAX_GALLERY_PHOTOS = 12                                       # photos in one NGO gallery
MAX_PHOTOS_AT_ONCE = 5                                        # photos chosen in one upload
app.config["MAX_CONTENT_LENGTH"] = 14 * 1024 * 1024           # Flask refuses bigger requests (5 photos x 2 MB + form)

# Create the tables and add demo data when the app starts (safe to run every time)
init_db()
seed_sample_data()
seed_donor_data()
seed_super_admin()


# ============================================================
# HELPER FUNCTIONS
# ============================================================

@app.template_filter("pretty_date")
def pretty_date(date_text):
    """Show dates nicely.  "2026-12-15"  ->  "15 Dec 2026" """
    try:
        return datetime.strptime(date_text, "%Y-%m-%d").strftime("%d %b %Y")
    except (ValueError, TypeError):
        return date_text


@app.template_filter("pretty_time")
def pretty_time(time_text):
    """Show a saved time nicely.  "2026-12-15 14:05:09"  ->  "02:05 PM"  (empty -> "-")"""
    try:
        return datetime.strptime(time_text, "%Y-%m-%d %H:%M:%S").strftime("%I:%M %p")
    except (ValueError, TypeError):
        return "-"


@app.template_filter("money")
def money(amount):
    """Show a number as rupees, e.g. 2500 -> ₹2,500 and 99.5 -> ₹99.50"""
    amount = float(amount or 0)
    if amount == int(amount):
        return "₹" + format(int(amount), ",")
    return "₹" + format(amount, ",.2f")


# ============================================================
# TWO-STAGE VOLUNTEER APPLICATION  (main stage + 50% backup stage)
#
#  Stage 1 (main)  : volunteers apply -> status Pending -> NGO sets Approved / Rejected.
#                    When the number of Approved + Promoted volunteers reaches
#                    Events.volunteers_required, the main stage is COMPLETE and the
#                    backup stage opens automatically (Events.backup_opened_on is saved).
#  Stage 2 (backup): new volunteers apply as backup candidates (Applications.is_backup = 1).
#                    Statuses: Backup Pending -> Backup Approved / Backup Rejected.
#                    Nobody is approved automatically. Capacity = 50% of volunteers_required.
#  Replacement     : if a main volunteer withdraws (status Withdrawn), the NGO picks ONE
#                    'Backup Approved' volunteer -> status Promoted. A Promoted volunteer is a
#                    main volunteer from then on (attendance, hours and certificates work as usual).
#
# Volunteers_required is never changed by any of this.
# ============================================================

BACKUP_PERCENT = 50          # backup capacity = 50% of the volunteers required
MAIN_STATUSES = ("Approved", "Promoted")                       # applications that count as main volunteers
BACKUP_STATUSES = ("Backup Pending", "Backup Approved", "Backup Rejected")


def backup_capacity_for(volunteers_required):
    """50% of the requirement (50 -> 25). An odd number is rounded UP (5 -> 3); minimum 1."""
    return max(1, math.ceil(volunteers_required * BACKUP_PERCENT / 100))


@app.template_filter("status_class")
def status_class(status):
    """'Backup Pending' -> 'backup-pending' (used for the CSS class of a status badge)."""
    return str(status or "").lower().replace(" ", "-")


def get_stage(connection, event_id):
    """
    Everything about the two stages of ONE event, counted from the Applications table.
    Also opens the backup stage (and saves the time) the first time the main stage is complete.
    Returns a dictionary, or None if the event does not exist.
    """
    event = connection.execute(
        "SELECT event_id, volunteers_required, backup_opened_on FROM Events WHERE event_id = ?", (event_id,)
    ).fetchone()
    if event is None:
        return None

    counts = connection.execute(
        """
        SELECT
          COALESCE(SUM(CASE WHEN status IN ('Approved', 'Promoted') THEN 1 ELSE 0 END), 0) AS main_approved,
          COALESCE(SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END), 0)                 AS main_pending,
          COALESCE(SUM(CASE WHEN status = 'Rejected' AND is_backup = 0 THEN 1 ELSE 0 END), 0) AS main_rejected,
          COALESCE(SUM(CASE WHEN is_backup = 1 AND status IN ('Backup Pending', 'Backup Approved', 'Promoted')
                            THEN 1 ELSE 0 END), 0)                                         AS backup_active,
          COALESCE(SUM(CASE WHEN status = 'Backup Pending' THEN 1 ELSE 0 END), 0)         AS backup_pending,
          COALESCE(SUM(CASE WHEN status = 'Backup Approved' THEN 1 ELSE 0 END), 0)        AS backup_approved,
          COALESCE(SUM(CASE WHEN status = 'Backup Rejected' THEN 1 ELSE 0 END), 0)        AS backup_rejected,
          COALESCE(SUM(CASE WHEN status = 'Promoted' THEN 1 ELSE 0 END), 0)               AS backup_promoted,
          COALESCE(SUM(CASE WHEN is_backup = 1 THEN 1 ELSE 0 END), 0)                     AS backup_received
        FROM Applications WHERE event_id = ?
        """,
        (event_id,)
    ).fetchone()

    required = event["volunteers_required"]
    opened_on = event["backup_opened_on"]
    if opened_on is None and counts["main_approved"] >= required:
        opened_on = now_text()
        connection.execute("UPDATE Events SET backup_opened_on = ? WHERE event_id = ? AND backup_opened_on IS NULL",
                           (opened_on, event_id))
        connection.commit()

    capacity = backup_capacity_for(required)
    seats_left = max(0, capacity - counts["backup_active"])
    stage = dict(counts)
    stage.update({
        "required": required,
        "main_complete": counts["main_approved"] >= required,
        "main_status": "Complete" if counts["main_approved"] >= required else "Open",
        "vacancies": max(0, required - counts["main_approved"]),
        "backup_open": opened_on is not None,
        "backup_opened_on": opened_on,
        "backup_capacity": capacity,
        "backup_seats_left": seats_left,
        "backup_status": ("Not open yet" if opened_on is None else ("Full" if seats_left == 0 else "Open")),
    })
    return stage



def is_valid_email(email):
    """Very simple email check: something@something.something"""
    return re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) is not None


def is_valid_registration_number(text):
    """An NGO registration number: 5-30 characters, letters / digits / space / - / . only."""
    text = (text or "").strip()
    return re.match(r"^[A-Za-z0-9][A-Za-z0-9 /.\-]{3,28}[A-Za-z0-9]$", text) is not None


def save_certificate(uploaded_file):
    """
    Check and save the registration certificate an NGO uploaded.
    Returns (saved_file_name, None) or (None, error_message).
    We do not trust the file name the user sent: the extension must be pdf/png/jpg and the
    first bytes of the file must really look like a PDF, PNG or JPEG.
    The file is saved under a random name.
    """
    if uploaded_file is None or uploaded_file.filename == "":
        return None, "Please upload your NGO registration certificate (PDF, PNG or JPG)."

    extension = os.path.splitext(uploaded_file.filename)[1].lower()
    if extension not in (".pdf", ".png", ".jpg", ".jpeg"):
        return None, "The certificate must be a PDF, PNG or JPG file."

    data = uploaded_file.read(MAX_CERTIFICATE_BYTES + 1)
    if len(data) == 0:
        return None, "The certificate file is empty."
    if len(data) > MAX_CERTIFICATE_BYTES:
        return None, "The certificate file is too big (maximum 2 MB)."

    looks_ok = ((extension == ".pdf" and data.startswith(b"%PDF")) or
                (extension == ".png" and data.startswith(b"\x89PNG")) or
                (extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff")))
    if not looks_ok:
        return None, "That file is not a real PDF, PNG or JPG."

    os.makedirs(CERTIFICATE_FOLDER, exist_ok=True)
    saved_name = secrets.token_hex(16) + extension
    with open(os.path.join(CERTIFICATE_FOLDER, saved_name), "wb") as output:
        output.write(data)
    return saved_name, None


def save_ngo_photo(uploaded_file):
    """
    Check and save the photo an NGO uploaded (PNG, JPG or WEBP, max 2 MB).
    Returns (saved_file_name, None) or (None, error_message).
    Same safety rules as save_certificate(): the extension must match the real file content,
    and the file is stored under a random name.
    """
    extension = os.path.splitext(uploaded_file.filename)[1].lower()
    if extension not in (".png", ".jpg", ".jpeg", ".webp"):
        return None, "The photo must be a PNG, JPG or WEBP image."

    data = uploaded_file.read(MAX_PHOTO_BYTES + 1)
    if len(data) == 0:
        return None, "The photo file is empty."
    if len(data) > MAX_PHOTO_BYTES:
        return None, "The photo is too big (maximum 2 MB)."

    looks_ok = ((extension == ".png" and data.startswith(b"\x89PNG")) or
                (extension in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8\xff")) or
                (extension == ".webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP"))
    if not looks_ok:
        return None, "That file is not a real PNG, JPG or WEBP image."

    os.makedirs(PHOTO_FOLDER, exist_ok=True)
    saved_name = secrets.token_hex(16) + extension
    with open(os.path.join(PHOTO_FOLDER, saved_name), "wb") as output:
        output.write(data)
    return saved_name, None


def delete_ngo_photo_file(file_name):
    """Remove an old photo file from the disk (ignore it if it is already gone)."""
    if file_name:
        try:
            os.remove(os.path.join(PHOTO_FOLDER, os.path.basename(file_name)))
        except OSError:
            pass


def clean_website_url(text):
    """
    Check the website link an NGO typed. Returns (clean_url, error_message).
    'www.myngo.org' becomes 'https://www.myngo.org'. Only http / https links are accepted,
    so nobody can save something dangerous like  javascript:...  as a link.
    """
    text = (text or "").strip()
    if text == "":
        return "", None
    if len(text) > 200:
        return None, "The website link can have at most 200 characters."
    if "://" not in text:
        text = "https://" + text
    if re.match(r"^https?://[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9\-]*[A-Za-z0-9])?)+(:[0-9]{1,5})?([/?#]\S*)?$", text) is None:
        return None, "Please enter a valid website link, for example https://www.myngo.org"
    return text, None


def registration_number_in_use(connection, number, except_ngo_id=0):
    """True if another NGO already uses this registration number (compared ignoring case and spaces)."""
    clean = number.strip().upper().replace(" ", "")
    row = connection.execute(
        "SELECT 1 FROM NGOs WHERE UPPER(REPLACE(registration_number, ' ', '')) = ? AND ngo_id != ?",
        (clean, except_ngo_id)
    ).fetchone()
    return row is not None


def validate_registration(form, role):
    """
    Check the registration form. Returns a list of error messages.
    An empty list means everything is fine.
    The same checks run in JavaScript too, but we must ALWAYS check on the
    server, because anyone can switch off JavaScript in their browser.
    """
    errors = []
    email = form.get("email", "").strip().lower()
    phone = form.get("phone", "").strip()
    password = form.get("password", "")
    confirm_password = form.get("confirm_password", "")

    if role in ("volunteer", "donor") and form.get("full_name", "").strip() == "":
        errors.append("Full name is required.")
    if role == "ngo":
        if form.get("ngo_name", "").strip() == "":
            errors.append("NGO name is required.")
        if form.get("admin_name", "").strip() == "":
            errors.append("Admin name is required.")
        if not is_valid_registration_number(form.get("registration_number", "")):
            errors.append("Please enter your NGO's official registration number "
                          "(5 to 30 letters, digits, spaces, - / or .).")

    if not is_valid_email(email):
        errors.append("Please enter a valid email address.")
    if phone != "" and not re.match(r"^[0-9]{10}$", phone):
        errors.append("Phone number must have exactly 10 digits.")
    if len(password) < 6:
        errors.append("Password must be at least 6 characters long.")
    if password != confirm_password:
        errors.append("Password and Confirm Password do not match.")

    return errors


def login_required(role):
    """
    A 'decorator' that protects a page.
    Put  @login_required("volunteer")  above a route and only a logged-in
    volunteer can open it. Use  @login_required(None)  to allow ANY logged-in role. Everyone else is sent away with a message.
    This is called ROLE-BASED ACCESS CONTROL.
    """
    def decorator(page_function):
        @wraps(page_function)
        def protected_page(*args, **kwargs):
            if "user_id" not in session:
                flash("Please login first.", "error")
                return redirect(url_for("login"))
            # role=None means "any logged-in user" (used by the change-password page)
            if role is not None and session.get("role") != role:
                flash("You are not allowed to open that page.", "error")
                return redirect(url_for("dashboard"))
            return page_function(*args, **kwargs)
        return protected_page
    return decorator


def verified_ngo_required(page_function):
    """
    Put this UNDER @login_required("ngo"). An NGO whose registration has not been verified by
    the super admin (Pending or Rejected) can log in and look around, but cannot create events,
    approve volunteers or take attendance.
    """
    @wraps(page_function)
    def checked_page(*args, **kwargs):
        connection = get_db_connection()
        row = connection.execute(
            "SELECT verification_status FROM NGOs WHERE ngo_id = ?", (session["user_id"],)
        ).fetchone()
        connection.close()
        if row is None or row["verification_status"] != "Verified":
            flash("Your NGO must be verified by the super admin before you can do this.", "error")
            return redirect(url_for("ngo_profile"))
        return page_function(*args, **kwargs)
    return checked_page


# ============================================================
# PUBLIC PAGES
# ============================================================

@app.route("/")
def home():
    connection = get_db_connection()
    today = date.today().isoformat()

    # Next 3 upcoming events, together with the name of the NGO that created them.
    # The "?" is a placeholder: the value is passed separately, which protects
    # against SQL injection.
    featured_events = connection.execute(
        """
        SELECT Events.*, NGOs.ngo_name
        FROM Events
        JOIN NGOs ON Events.ngo_id = NGOs.ngo_id
        WHERE Events.event_date >= ? AND NGOs.verification_status = 'Verified'
        ORDER BY Events.event_date ASC
        LIMIT 3
        """,
        (today,)
    ).fetchall()

    # Impact statistics: all numbers are counted from the database.
    stats = {
        "volunteers": connection.execute("SELECT COUNT(*) FROM Volunteers").fetchone()[0],
        "ngos": connection.execute("SELECT COUNT(*) FROM NGOs WHERE verification_status = 'Verified'").fetchone()[0],
        "events": connection.execute(
            "SELECT COUNT(*) FROM Events JOIN NGOs ON Events.ngo_id = NGOs.ngo_id "
            "WHERE NGOs.verification_status = 'Verified'").fetchone()[0],
        # int(x + 0.5) rounds to the nearest whole number (7.5 becomes 8)
        "hours": int(connection.execute(
            "SELECT COALESCE(SUM(hours_worked), 0) FROM Attendance WHERE status = 'Present'"
        ).fetchone()[0] + 0.5),
    }

    connection.close()
    return render_template("index.html", featured_events=featured_events, stats=stats)


@app.route("/events")
def events():
    connection = get_db_connection()
    today = date.today().isoformat()

    all_events = connection.execute(
        """
        SELECT Events.*, NGOs.ngo_name
        FROM Events
        JOIN NGOs ON Events.ngo_id = NGOs.ngo_id
        WHERE Events.event_date >= ? AND NGOs.verification_status = 'Verified'
        ORDER BY Events.event_date ASC
        """,
        (today,)
    ).fetchall()

    connection.close()
    return render_template("events.html", events=all_events)


# ============================================================
# REGISTRATION
# ============================================================

@app.route("/register-volunteer", methods=["GET", "POST"])
def register_volunteer():
    # GET  = the user just opened the page  -> show the empty form
    # POST = the user pressed the Submit button -> process the form
    if request.method == "POST":
        errors = validate_registration(request.form, "volunteer")

        email = request.form.get("email", "").strip().lower()

        if not errors:
            connection = get_db_connection()

            # Is this email already used by another volunteer?
            existing = connection.execute(
                "SELECT volunteer_id FROM Volunteers WHERE email = ?", (email,)
            ).fetchone()

            if existing:
                errors.append("This email is already registered. Please login.")
            else:
                # Save the volunteer. We store the HASH of the password, never the password.
                # Every volunteer gets a UNIQUE Volunteer ID the moment they register.
                # The NGO admin types this ID when the volunteer enters and leaves an event.
                volunteer_code = generate_volunteer_code(connection)
                cursor = connection.execute(
                    "INSERT INTO Volunteers (full_name, email, password_hash, phone, city, skills, volunteer_code) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        request.form["full_name"].strip(),
                        email,
                        generate_password_hash(request.form["password"]),
                        request.form.get("phone", "").strip(),
                        request.form.get("city", "").strip(),
                        request.form.get("skills", "").strip(),
                        volunteer_code,
                    )
                )
                connection.commit()
                flash("Your Volunteer ID is " + volunteer_code + ". Keep it safe - the NGO will ask for it "
                      "when you arrive at an event and when you leave. Your personal QR code (made from this ID) is on your "
                      "dashboard - download it or show it on your phone so the NGO can scan it.",
                      "success")
                response = after_registration(connection, "volunteer", cursor.lastrowid, email)
                connection.close()
                return response

            connection.close()

        # Something was wrong: show the errors and keep what the user typed
        for error in errors:
            flash(error, "error")
        return render_template("register_volunteer.html", form=request.form)

    return render_template("register_volunteer.html", form={})


@app.route("/register-ngo", methods=["GET", "POST"])
def register_ngo():
    if request.method == "POST":
        errors = validate_registration(request.form, "ngo")

        email = request.form.get("email", "").strip().lower()

        if not errors:
            connection = get_db_connection()

            existing = connection.execute(
                "SELECT ngo_id FROM NGOs WHERE email = ?", (email,)
            ).fetchone()

            registration_number = request.form.get("registration_number", "").strip()
            certificate_name = None

            if existing:
                errors.append("This email is already registered. Please login.")
            elif registration_number_in_use(connection, registration_number):
                errors.append("An NGO with this registration number is already registered. "
                              "If this is your NGO, please contact the site's super admin.")
            else:
                certificate_name, certificate_error = save_certificate(request.files.get("certificate"))
                if certificate_error:
                    errors.append(certificate_error)

            if not errors:
                cursor = connection.execute(
                    "INSERT INTO NGOs (ngo_name, admin_name, email, password_hash, phone, city, description, "
                    "registration_number, certificate_file, verification_status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending')",
                    (
                        request.form["ngo_name"].strip(),
                        request.form["admin_name"].strip(),
                        email,
                        generate_password_hash(request.form["password"]),
                        request.form.get("phone", "").strip(),
                        request.form.get("city", "").strip(),
                        request.form.get("description", "").strip(),
                        registration_number,
                        certificate_name,
                    )
                )
                connection.commit()
                flash("Your NGO has been sent to the super admin for verification. You can use your account "
                      "fully (create events, approve volunteers) after it is verified.", "info")
                response = after_registration(connection, "ngo", cursor.lastrowid, email)
                connection.close()
                return response

            connection.close()

        for error in errors:
            flash(error, "error")
        return render_template("register_ngo.html", form=request.form)

    return render_template("register_ngo.html", form={})


# ============================================================
# LOGIN AND LOGOUT  (one common login page for both roles)
# ============================================================

@app.route("/register-donor", methods=["GET", "POST"])
def register_donor():
    if request.method == "POST":
        errors = validate_registration(request.form, "donor")
        email = request.form.get("email", "").strip().lower()

        if not errors:
            connection = get_db_connection()
            existing = connection.execute(
                "SELECT donor_id FROM Donors WHERE email = ?", (email,)
            ).fetchone()

            if existing:
                errors.append("This email is already registered. Please login.")
            else:
                cursor = connection.execute(
                    "INSERT INTO Donors (full_name, email, password_hash, phone, city) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        request.form["full_name"].strip(),
                        email,
                        generate_password_hash(request.form["password"]),
                        request.form.get("phone", "").strip(),
                        request.form.get("city", "").strip(),
                    )
                )
                connection.commit()
                response = after_registration(connection, "donor", cursor.lastrowid, email)
                connection.close()
                return response

            connection.close()

        for error in errors:
            flash(error, "error")
        return render_template("register_donor.html", form=request.form)

    return render_template("register_donor.html", form={})


@app.route("/login", methods=["GET", "POST"])
def login():
    # If the user is already logged in, no need to show the login page.
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "")

        # The role decides which table we search in.
        # (We choose the table name from our own fixed list, never from user text.)
        if role == "volunteer":
            query = "SELECT volunteer_id AS id, full_name AS name, password_hash, email_verified FROM Volunteers WHERE email = ?"
        elif role == "ngo":
            query = "SELECT ngo_id AS id, ngo_name AS name, password_hash, email_verified, verification_status FROM NGOs WHERE email = ?"
        elif role == "donor":
            query = "SELECT donor_id AS id, full_name AS name, password_hash, email_verified FROM Donors WHERE email = ?"
        elif role == "admin":
            # The super admin account is created by us (not by a registration form), so no email check.
            query = "SELECT admin_id AS id, full_name AS name, password_hash, 1 AS email_verified FROM SuperAdmins WHERE email = ?"
        else:
            flash("Please select a role.", "error")
            return render_template("login.html", email=email, role=role)

        connection = get_db_connection()
        user = connection.execute(query, (email,)).fetchone()
        connection.close()

        # check_password_hash compares the typed password with the stored hash.
        if user is not None and check_password_hash(user["password_hash"], password):
            # Correct password, but the email has not been verified yet -> send to the code page.
            if user["email_verified"] == 0 and app.config["REQUIRE_EMAIL_VERIFICATION"]:
                flash("Please verify your email first. Enter the code we emailed you, "
                      "or ask for a new one.", "error")
                return redirect(url_for("verify_email", role=role, email=email))

            session.clear()                      # remove any old login data
            session["user_id"] = user["id"]      # remember who is logged in
            session["user_name"] = user["name"]
            session["role"] = role
            flash("Welcome, " + user["name"] + "!", "success")
            if role == "ngo" and user["verification_status"] == "Pending":
                flash("Your NGO is waiting for verification by the super admin.", "info")
            elif role == "ngo" and user["verification_status"] == "Rejected":
                flash("Your NGO was not verified. Open NGO Profile to see the reason and send your documents again.", "error")
            return redirect(url_for("dashboard"))

        # We show the same message for a wrong email and a wrong password,
        # so that nobody can find out which emails exist in our system.
        flash("Invalid email, password or role.", "error")
        return render_template("login.html", email=email, role=role)

    return render_template("login.html", email="", role="volunteer")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("home"))


# ============================================================
# DASHBOARDS
# ============================================================

# ============================================================
# EMAIL VERIFICATION AND FORGOT PASSWORD  (one-time 6-digit codes)
#
# How it works:
#   1. We make a random 6-digit code and save only its HASH in the EmailCodes table.
#   2. We email the code to the user.
#   3. The user types the code on the website. If it matches (and is not expired,
#      and the user has not made too many wrong tries) the action is allowed.
# ============================================================

CODE_LIFETIME_MINUTES = 10     # a code stops working after this long
MAX_CODE_ATTEMPTS = 5          # wrong tries allowed per code
RESEND_WAIT_SECONDS = 60       # minimum gap between two codes

# role -> (table name, id column). Fixed in OUR code, never typed by the user.
ROLE_TABLES = {
    "volunteer": ("Volunteers", "volunteer_id"),
    "ngo": ("NGOs", "ngo_id"),
    "donor": ("Donors", "donor_id"),
}


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def smtp_configured():
    """True when the SMTP settings (environment variables) are present."""
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASSWORD"))


def send_email(to_address, subject, body):
    """
    Send one email. Returns True if it worked.
    * If SMTP_HOST / SMTP_USER / SMTP_PASSWORD are set, a real email is sent.
    * If not (the normal case on a student laptop), nothing is sent. The email is
      PRINTED in the terminal instead, so you can still read the code and demo the feature.
    """
    if not smtp_configured():
        print("\n" + "=" * 60)
        print("EMAIL (development mode: NOT really sent)")
        print("To     :", to_address)
        print("Subject:", subject)
        print("-" * 60)
        print(body)
        print("=" * 60 + "\n")
        return True

    try:
        message = EmailMessage()
        message["From"] = os.environ.get("SMTP_FROM", os.environ["SMTP_USER"])
        message["To"] = to_address
        message["Subject"] = subject
        message.set_content(body)
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=15) as server:
            server.starttls()
            server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            server.send_message(message)
        return True
    except Exception as error:
        print("Could not send email:", error)
        return False


def issue_code(connection, role, user_id, purpose):
    """Make a new code. Returns (code, None) or (None, error_message)."""
    now = utc_now()
    last = connection.execute(
        "SELECT created_at FROM EmailCodes WHERE role = ? AND user_id = ? AND purpose = ? "
        "ORDER BY code_id DESC LIMIT 1", (role, user_id, purpose)
    ).fetchone()
    if last is not None:
        wait = RESEND_WAIT_SECONDS - (now - datetime.fromisoformat(last["created_at"])).total_seconds()
        if wait > 0:
            return None, "Please wait %d seconds before asking for a new code." % math.ceil(wait)

    # A new code replaces any older one.
    connection.execute("DELETE FROM EmailCodes WHERE role = ? AND user_id = ? AND purpose = ?",
                       (role, user_id, purpose))
    code = "%06d" % secrets.randbelow(1000000)
    connection.execute(
        "INSERT INTO EmailCodes (role, user_id, purpose, code_hash, expires_at, attempts, created_at) "
        "VALUES (?, ?, ?, ?, ?, 0, ?)",
        (role, user_id, purpose, generate_password_hash(code),
         (now + timedelta(minutes=CODE_LIFETIME_MINUTES)).isoformat(), now.isoformat())
    )
    connection.commit()
    return code, None


def check_code(connection, role, user_id, purpose, code):
    """Check a typed code. Returns (True, None) or (False, error_message)."""
    code = code.strip()
    row = connection.execute(
        "SELECT * FROM EmailCodes WHERE role = ? AND user_id = ? AND purpose = ? "
        "ORDER BY code_id DESC LIMIT 1", (role, user_id, purpose)
    ).fetchone()

    if row is None:
        return False, "There is no active code. Please ask for a new one."
    if not re.fullmatch(r"[0-9]{6}", code):
        return False, "Please enter the 6-digit code."
    if utc_now() > datetime.fromisoformat(row["expires_at"]):
        connection.execute("DELETE FROM EmailCodes WHERE code_id = ?", (row["code_id"],))
        connection.commit()
        return False, "This code has expired. Please ask for a new one."
    if row["attempts"] >= MAX_CODE_ATTEMPTS:
        # We KEEP the used-up code (instead of deleting it), so the 60-second wait before
        # a new code still applies. Otherwise someone could keep asking for new codes
        # and guessing without any delay.
        return False, "Too many wrong attempts. Please ask for a new code."

    if check_password_hash(row["code_hash"], code):
        connection.execute("DELETE FROM EmailCodes WHERE code_id = ?", (row["code_id"],))
        connection.commit()
        return True, None

    left = MAX_CODE_ATTEMPTS - row["attempts"] - 1
    connection.execute("UPDATE EmailCodes SET attempts = attempts + 1 WHERE code_id = ?", (row["code_id"],))
    connection.commit()
    if left <= 0:
        return False, "Too many wrong attempts. Please ask for a new code."
    return False, "Incorrect code. You have %d more attempt(s)." % left


def send_code(connection, role, user_id, email, purpose, quiet=False):
    """Make a code and email it. quiet=True hides errors (used by 'forgot password')."""
    code, error = issue_code(connection, role, user_id, purpose)
    if error:
        if not quiet:
            flash(error, "error")
        return False

    if purpose == "verify":
        subject = "Your NGO Management System verification code"
        body = ("Your email verification code is:  " + code + "\n\n"
                "It works for " + str(CODE_LIFETIME_MINUTES) + " minutes. "
                "If you did not register, you can ignore this email.")
    else:
        subject = "Your NGO Management System password reset code"
        body = ("Your password reset code is:  " + code + "\n\n"
                "It works for " + str(CODE_LIFETIME_MINUTES) + " minutes. "
                "If you did not ask for this, you can ignore this email.")

    if not send_email(email, subject, body):
        if not quiet:
            flash("We could not send the email right now. Please try again later.", "error")
        return False
    if not quiet and not smtp_configured():
        flash("Development mode: no email server is set up, so the code was printed "
              "in the terminal window where the app is running.", "info")
    return True


def find_user(connection, role, email):
    """Find an account by role + email. Returns the row or None."""
    if role not in ROLE_TABLES:
        return None
    table, id_column = ROLE_TABLES[role]
    return connection.execute(
        "SELECT " + id_column + " AS id, email_verified FROM " + table + " WHERE email = ?", (email,)
    ).fetchone()


def after_registration(connection, role, user_id, email):
    """Called right after a new account is saved. Returns the page to show next."""
    table, id_column = ROLE_TABLES[role]
    if not app.config["REQUIRE_EMAIL_VERIFICATION"]:
        connection.execute("UPDATE " + table + " SET email_verified = 1 WHERE " + id_column + " = ?", (user_id,))
        connection.commit()
        flash("Registration successful! Please login.", "success")
        return redirect(url_for("login"))

    flash("Registration successful! We sent a 6-digit code to " + email + ". Enter it below to verify your email.",
          "success")
    send_code(connection, role, user_id, email, "verify")
    return redirect(url_for("verify_email", role=role, email=email))


@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    role = request.values.get("role", "")
    email = request.values.get("email", "").strip().lower()
    if role not in ROLE_TABLES or email == "":
        flash("Please login to verify your email.", "error")
        return redirect(url_for("login"))

    table, id_column = ROLE_TABLES[role]
    connection = get_db_connection()
    user = find_user(connection, role, email)

    if user is not None and user["email_verified"] == 1:
        connection.close()
        flash("Your email is already verified. Please login.", "success")
        return redirect(url_for("login"))

    if request.method == "POST":
        if request.form.get("action") == "resend":
            if user is not None:
                send_code(connection, role, user["id"], email, "verify")
            else:
                flash("If this account exists, a new code has been sent.", "success")
            connection.close()
            return redirect(url_for("verify_email", role=role, email=email))

        ok, error = False, "That code is not correct or has expired."
        if user is not None:
            ok, error = check_code(connection, role, user["id"], "verify", request.form.get("code", ""))
        if ok:
            connection.execute("UPDATE " + table + " SET email_verified = 1 WHERE " + id_column + " = ?",
                               (user["id"],))
            connection.commit()
            connection.close()
            flash("Email verified! You can now login.", "success")
            return redirect(url_for("login"))
        flash(error, "error")

    connection.close()
    return render_template("verify_email.html", role=role, email=email)


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        role = request.form.get("role", "")
        email = request.form.get("email", "").strip().lower()
        if role not in ROLE_TABLES:
            flash("Please select a role.", "error")
            return render_template("forgot_password.html", email=email, role=role)

        connection = get_db_connection()
        user = find_user(connection, role, email)
        if user is not None:
            send_code(connection, role, user["id"], email, "reset", quiet=True)
        connection.close()

        # The SAME message whether or not the account exists, so nobody can
        # use this page to find out which emails are registered.
        flash("If an account exists for that email and role, a 6-digit reset code has been sent.", "success")
        if not smtp_configured():
            flash("Development mode: no email server is set up, so the code is printed "
                  "in the terminal window where the app is running.", "info")
        return redirect(url_for("reset_password", role=role, email=email))

    return render_template("forgot_password.html", email=request.args.get("email", ""),
                           role=request.args.get("role", "volunteer"))


@app.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    role = request.values.get("role", "")
    email = request.values.get("email", "").strip().lower()
    if role not in ROLE_TABLES or email == "":
        flash("Please enter your email to reset your password.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        # Check the password rules first, so a typing mistake does not use up a code attempt.
        errors = []
        if len(new_password) < 6:
            errors.append("New password must be at least 6 characters long.")
        if new_password != confirm_password:
            errors.append("New password and confirm password do not match.")
        for error in errors:
            flash(error, "error")

        if not errors:
            table, id_column = ROLE_TABLES[role]
            connection = get_db_connection()
            user = find_user(connection, role, email)
            ok, error = False, "That code is not correct or has expired."
            if user is not None:
                ok, error = check_code(connection, role, user["id"], "reset", request.form.get("code", ""))
            if ok:
                # Receiving the code proves the user owns the email, so we mark it verified too.
                connection.execute(
                    "UPDATE " + table + " SET password_hash = ?, email_verified = 1 WHERE " + id_column + " = ?",
                    (generate_password_hash(new_password), user["id"])
                )
                connection.commit()
                connection.close()
                flash("Password reset successfully. Please login with your new password.", "success")
                return redirect(url_for("login"))
            connection.close()
            flash(error, "error")

    return render_template("reset_password.html", role=role, email=email)


# ============================================================
# CHANGE PASSWORD (one page shared by Volunteer, NGO Admin and Donor)
# ============================================================

# Each role keeps its password in a different table. These names are fixed here
# in our own code (never typed by the user), so using them in the SQL is safe.
PASSWORD_TABLES = {
    "volunteer": ("Volunteers", "volunteer_id"),
    "ngo": ("NGOs", "ngo_id"),
    "donor": ("Donors", "donor_id"),
    "admin": ("SuperAdmins", "admin_id"),
}

PASSWORD_LAYOUTS = {
    "volunteer": "volunteer/layout.html",
    "ngo": "ngo/layout.html",
    "donor": "donor/layout.html",
    "admin": "admin/layout.html",
}


@app.route("/change-password", methods=["GET", "POST"])
@login_required(None)
def change_password():
    role = session["role"]
    table, id_column = PASSWORD_TABLES[role]

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        connection = get_db_connection()
        user = connection.execute(
            "SELECT password_hash FROM " + table + " WHERE " + id_column + " = ?",
            (session["user_id"],)
        ).fetchone()

        errors = []
        if user is None or not check_password_hash(user["password_hash"], current_password):
            errors.append("Your current password is not correct.")
        if len(new_password) < 6:
            errors.append("New password must be at least 6 characters long.")
        if new_password != confirm_password:
            errors.append("New password and confirm password do not match.")
        if new_password != "" and new_password == current_password:
            errors.append("New password must be different from the current password.")

        if errors:
            connection.close()
            for error in errors:
                flash(error, "error")
        else:
            connection.execute(
                "UPDATE " + table + " SET password_hash = ? WHERE " + id_column + " = ?",
                (generate_password_hash(new_password), session["user_id"])
            )
            connection.commit()
            connection.close()
            flash("Password changed successfully.", "success")
            return redirect(url_for("change_password"))

    return render_template("change_password.html", layout_file=PASSWORD_LAYOUTS[role])


@app.route("/dashboard")
def dashboard():
    """Send the logged-in user to the dashboard that matches their role."""
    if "user_id" not in session:
        flash("Please login first.", "error")
        return redirect(url_for("login"))
    if session["role"] == "volunteer":
        return redirect(url_for("volunteer_dashboard"))
    if session["role"] == "donor":
        return redirect(url_for("donor_dashboard"))
    if session["role"] == "admin":
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("ngo_dashboard"))


# ============================================================
# VOLUNTEER MODULE  (Step 6)
# Every page below is protected with @login_required("volunteer").
# Every query uses session["user_id"], so a volunteer can only ever
# see his or her OWN applications and attendance.
# ============================================================

@app.route("/volunteer/dashboard")
@login_required("volunteer")
def volunteer_dashboard():
    volunteer_id = session["user_id"]
    today = date.today().isoformat()
    connection = get_db_connection()

    # ---- The four statistics cards (all counted from the database) ----
    total_applications = connection.execute(
        "SELECT COUNT(*) FROM Applications WHERE volunteer_id = ?", (volunteer_id,)
    ).fetchone()[0]

    approved_events = connection.execute(
        "SELECT COUNT(*) FROM Applications WHERE volunteer_id = ? AND status IN ('Approved', 'Promoted')",
        (volunteer_id,)
    ).fetchone()[0]

    # "Completed" = the NGO marked this volunteer Present for the event
    completed_events = connection.execute(
        """
        SELECT COUNT(*)
        FROM Attendance
        JOIN Applications ON Attendance.application_id = Applications.application_id
        WHERE Applications.volunteer_id = ? AND Attendance.status = 'Present'
        """,
        (volunteer_id,)
    ).fetchone()[0]

    total_hours = connection.execute(
        """
        SELECT COALESCE(SUM(Attendance.hours_worked), 0)
        FROM Attendance
        JOIN Applications ON Attendance.application_id = Applications.application_id
        WHERE Applications.volunteer_id = ? AND Attendance.status = 'Present'
        """,
        (volunteer_id,)
    ).fetchone()[0]

    # ---- Last 5 applications ----
    recent_applications = connection.execute(
        """
        SELECT Applications.application_id, Applications.status, Applications.applied_on,
               Events.event_id, Events.title, Events.event_date, NGOs.ngo_name
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN NGOs   ON Events.ngo_id = NGOs.ngo_id
        WHERE Applications.volunteer_id = ?
        ORDER BY Applications.application_id DESC
        LIMIT 5
        """,
        (volunteer_id,)
    ).fetchall()

    # ---- My approved events that are still in the future ----
    upcoming_events = connection.execute(
        """
        SELECT Events.event_id, Events.title, Events.event_date, Events.location,
               NGOs.ngo_name
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN NGOs   ON Events.ngo_id = NGOs.ngo_id
        WHERE Applications.volunteer_id = ?
          AND Applications.status IN ('Approved', 'Promoted')
          AND Events.event_date >= ?
        ORDER BY Events.event_date ASC
        LIMIT 5
        """,
        (volunteer_id, today)
    ).fetchall()

    volunteer_code = connection.execute(
        "SELECT volunteer_code FROM Volunteers WHERE volunteer_id = ?", (volunteer_id,)
    ).fetchone()["volunteer_code"]

    connection.close()
    return render_template(
        "volunteer/dashboard.html",
        volunteer_code=volunteer_code,
        total_applications=total_applications,
        approved_events=approved_events,
        completed_events=completed_events,
        total_hours=total_hours,
        recent_applications=recent_applications,
        upcoming_events=upcoming_events,
    )


# ---------- Browse events (with search and filter) ----------

@app.route("/volunteer/events")
@login_required("volunteer")
def volunteer_events():
    volunteer_id = session["user_id"]
    today = date.today().isoformat()
    search = request.args.get("q", "").strip()
    category = request.args.get("category", "").strip()

    # We build the query in pieces. The SQL text pieces are written by us;
    # whatever the user typed goes ONLY into the 'params' list (safe from SQL injection).
    sql = """
        SELECT Events.*, NGOs.ngo_name, NGOs.photo_file AS ngo_photo, NGOs.website_url AS ngo_website,
               Applications.status AS my_status,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count
        FROM Events
        JOIN NGOs ON Events.ngo_id = NGOs.ngo_id
        LEFT JOIN Applications
               ON Applications.event_id = Events.event_id
              AND Applications.volunteer_id = ?
        WHERE Events.event_date >= ? AND NGOs.verification_status = 'Verified'
    """
    params = [volunteer_id, today]

    if search != "":
        sql += " AND (Events.title LIKE ? OR Events.location LIKE ? OR NGOs.ngo_name LIKE ?)"
        like_text = "%" + search + "%"
        params.extend([like_text, like_text, like_text])

    if category != "":
        sql += " AND Events.category = ?"
        params.append(category)

    sql += " ORDER BY Events.event_date ASC"

    connection = get_db_connection()
    event_list = []
    for row in connection.execute(sql, params).fetchall():
        event = dict(row)
        event["stage"] = get_stage(connection, event["event_id"])      # main / backup information
        event_list.append(event)
    categories = connection.execute(
        "SELECT DISTINCT category FROM Events WHERE category IS NOT NULL AND category != '' ORDER BY category"
    ).fetchall()
    connection.close()

    return render_template(
        "volunteer/events.html",
        events=event_list, categories=categories, search=search, selected_category=category
    )


# ---------- Event details ----------

@app.route("/volunteer/events/<int:event_id>")
@login_required("volunteer")
def volunteer_event_detail(event_id):
    connection = get_db_connection()
    event = connection.execute(
        """
        SELECT Events.*, NGOs.ngo_name, NGOs.city AS ngo_city, NGOs.description AS ngo_description,
               NGOs.photo_file AS ngo_photo, NGOs.website_url AS ngo_website,
               Applications.status AS my_status, Applications.application_id AS my_application_id,
               (SELECT COUNT(*) FROM Attendance
                WHERE Attendance.application_id = Applications.application_id) AS my_attendance,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count
        FROM Events
        JOIN NGOs ON Events.ngo_id = NGOs.ngo_id
        LEFT JOIN Applications
               ON Applications.event_id = Events.event_id
              AND Applications.volunteer_id = ?
        WHERE Events.event_id = ? AND NGOs.verification_status = 'Verified'
        """,
        (session["user_id"], event_id)
    ).fetchone()
    stage = get_stage(connection, event_id) if event is not None else None
    connection.close()

    if event is None:
        flash("That event does not exist.", "error")
        return redirect(url_for("volunteer_events"))

    is_past = event["event_date"] < date.today().isoformat()
    return render_template("volunteer/event_detail.html", event=event, is_past=is_past, stage=stage)


# ---------- Apply for an event ----------

@app.route("/volunteer/events/<int:event_id>/apply", methods=["POST"])
@login_required("volunteer")
def apply_for_event(event_id):
    volunteer_id = session["user_id"]

    # After applying we go back to the page the user came from.
    if request.form.get("from") == "list":
        go_back_to = url_for("volunteer_events")
    else:
        go_back_to = url_for("volunteer_event_detail", event_id=event_id)

    connection = get_db_connection()
    event = connection.execute(
        "SELECT Events.* FROM Events JOIN NGOs ON Events.ngo_id = NGOs.ngo_id "
        "WHERE Events.event_id = ? AND NGOs.verification_status = 'Verified'", (event_id,)
    ).fetchone()

    if event is None:
        connection.close()
        flash("That event does not exist.", "error")
        return redirect(url_for("volunteer_events"))

    if event["event_date"] < date.today().isoformat():
        connection.close()
        flash("This event is already over. You cannot apply.", "error")
        return redirect(go_back_to)

    # TWO-STAGE: while the main team is not complete the volunteer applies for a MAIN position.
    # After the main team is complete the backup stage is open and every new application is a BACKUP application.
    stage = get_stage(connection, event_id)
    as_backup = stage["backup_open"]

    if as_backup and stage["backup_seats_left"] <= 0:
        connection.close()
        flash("Sorry, all main positions are filled and the backup list is full too ("
              + str(stage["backup_capacity"]) + " backup places).", "error")
        return redirect(go_back_to)

    new_status = "Backup Pending" if as_backup else "Pending"
    new_flag = 1 if as_backup else 0
    success_text = ("Backup application submitted! The main team is complete, so the NGO will review you as a backup volunteer."
                    if as_backup else "Application submitted! The NGO will review it soon.")

    # Prevent a duplicate application.
    already_applied = connection.execute(
        "SELECT status FROM Applications WHERE volunteer_id = ? AND event_id = ?",
        (volunteer_id, event_id)
    ).fetchone()
    if already_applied and already_applied["status"] == "Withdrawn":
        # The volunteer withdrew earlier and changed their mind: send a fresh application to the NGO.
        connection.execute(
            "UPDATE Applications SET status = ?, is_backup = ?, applied_on = CURRENT_TIMESTAMP, "
            "withdrawn_on = NULL, withdraw_reason = NULL, reviewed_on = NULL, promoted_on = NULL, "
            "replaces_application_id = NULL WHERE volunteer_id = ? AND event_id = ?",
            (new_status, new_flag, volunteer_id, event_id)
        )
        connection.commit()
        connection.close()
        flash(success_text, "success")
        return redirect(go_back_to)
    if already_applied:
        connection.close()
        flash("You have already applied for this event (status: " + already_applied["status"] + ").", "info")
        return redirect(go_back_to)

    try:
        connection.execute(
            "INSERT INTO Applications (volunteer_id, event_id, status, is_backup) VALUES (?, ?, ?, ?)",
            (volunteer_id, event_id, new_status, new_flag)
        )
        connection.commit()
        flash(success_text, "success")
    except sqlite3.IntegrityError:
        # Second safety net: the database's UNIQUE rule refused a duplicate.
        flash("You have already applied for this event.", "info")
    finally:
        connection.close()

    return redirect(go_back_to)


# ---------- My applications / approved events ----------

def show_applications(status_filter, page_title, page_key):
    """
    Shared by two pages:
      /volunteer/applications -> all my applications (with tabs)
      /volunteer/approved     -> only my approved events
    """
    volunteer_id = session["user_id"]

    sql = """
        SELECT Applications.application_id, Applications.status, Applications.applied_on,
               Events.event_id, Events.title, Events.event_date, Events.location,
               Events.duration_hours, NGOs.ngo_name,
               Attendance.status AS attendance_status, Attendance.hours_worked
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN NGOs   ON Events.ngo_id = NGOs.ngo_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Applications.volunteer_id = ?
    """
    params = [volunteer_id]

    if status_filter == "Approved":                   # main volunteers = Approved + Promoted
        sql += " AND Applications.status IN ('Approved', 'Promoted')"
    elif status_filter == "Backup":                   # all backup-stage applications
        sql += " AND Applications.status IN ('Backup Pending', 'Backup Approved', 'Backup Rejected')"
    elif status_filter:
        sql += " AND Applications.status = ?"
        params.append(status_filter)

    sql += " ORDER BY Events.event_date DESC"

    connection = get_db_connection()
    rows = connection.execute(sql, params).fetchall()

    # How many applications of each status (shown on the tabs)
    counts = {"All": 0, "Pending": 0, "Approved": 0, "Rejected": 0, "Withdrawn": 0, "Backup": 0}
    for row in connection.execute(
        "SELECT status, COUNT(*) AS total FROM Applications WHERE volunteer_id = ? GROUP BY status",
        (volunteer_id,)
    ).fetchall():
        if row["status"] == "Promoted":
            counts["Approved"] += row["total"]
        elif row["status"] in BACKUP_STATUSES:
            counts["Backup"] += row["total"]
        else:
            counts[row["status"]] = row["total"]
        counts["All"] += row["total"]
    connection.close()

    return render_template(
        "volunteer/applications.html",
        applications=rows, counts=counts, active_status=status_filter or "All",
        page_title=page_title, page_key=page_key, today=date.today().isoformat()
    )


@app.route("/volunteer/applications")
@login_required("volunteer")
def volunteer_applications():
    status = request.args.get("status", "")
    if status not in ("Pending", "Approved", "Rejected", "Withdrawn", "Backup"):
        status = ""                         # anything else means "show all"
    return show_applications(status, "My Applications", "applications")


@app.route("/volunteer/approved")
@login_required("volunteer")
def volunteer_approved():
    return show_applications("Approved", "My Approved Events", "approved")


@app.route("/volunteer/applications/<int:application_id>/withdraw", methods=["POST"])
@login_required("volunteer")
def withdraw_application(application_id):
    """
    A volunteer can withdraw:
      * a PENDING application  -> the application is simply removed
      * an APPROVED application -> kept in the database with status 'Withdrawn' (so the NGO
        can see who pulled out and why). The place is freed for other volunteers.
    Approved volunteers cannot withdraw once the event is over or once the NGO has
    recorded their check-in / attendance.
    """
    go_back_to = url_for("volunteer_applications")
    if request.form.get("from") == "event":
        go_back_to = url_for("volunteer_event_detail", event_id=request.form.get("event_id", type=int) or 0)

    reason = request.form.get("reason", "").strip()[:300]

    connection = get_db_connection()
    # The WHERE makes sure it is MY application.
    application = connection.execute(
        """
        SELECT Applications.status, Events.title, Events.event_date,
               (SELECT COUNT(*) FROM Attendance
                WHERE Attendance.application_id = Applications.application_id) AS attendance_marked
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Applications.application_id = ? AND Applications.volunteer_id = ?
        """,
        (application_id, session["user_id"])
    ).fetchone()

    if application is None:
        flash("This application cannot be withdrawn.", "error")

    elif application["status"] in ("Pending", "Backup Pending"):
        connection.execute(
            "DELETE FROM Applications WHERE application_id = ? AND volunteer_id = ? "
            "AND status IN ('Pending', 'Backup Pending')",
            (application_id, session["user_id"])
        )
        connection.commit()
        flash("Your application has been withdrawn.", "success")

    elif application["status"] in ("Approved", "Promoted", "Backup Approved"):
        if application["event_date"] < date.today().isoformat():
            flash("This event is already over, so you cannot withdraw from it.", "error")
        elif application["attendance_marked"] > 0:
            flash("Your attendance is already recorded for this event, so you cannot withdraw.", "error")
        else:
            connection.execute(
                "UPDATE Applications SET status = 'Withdrawn', withdrawn_on = ?, withdraw_reason = ? "
                "WHERE application_id = ? AND volunteer_id = ? AND status = ?",
                (now_text(), reason or None, application_id, session["user_id"], application["status"])
            )
            connection.commit()
            flash("You have withdrawn from '" + application["title"] + "'. The NGO can see this.", "success")

    else:
        flash("This application cannot be withdrawn.", "error")

    connection.close()
    return redirect(go_back_to)


# ---------- Attendance and hours ----------

@app.route("/volunteer/attendance")
@login_required("volunteer")
def volunteer_attendance():
    volunteer_id = session["user_id"]
    connection = get_db_connection()

    # All my approved events. The LEFT JOIN keeps events whose attendance
    # has not been marked yet (their attendance columns are simply empty).
    records = connection.execute(
        """
        SELECT Events.title, Events.event_date, Events.duration_hours, NGOs.ngo_name,
               Attendance.status AS attendance_status, Attendance.hours_worked,
               Attendance.check_in_time, Attendance.check_out_time
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN NGOs   ON Events.ngo_id = NGOs.ngo_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Applications.volunteer_id = ? AND Applications.status IN ('Approved', 'Promoted')
        ORDER BY Events.event_date DESC
        """,
        (volunteer_id,)
    ).fetchall()
    volunteer_code = connection.execute(
        "SELECT volunteer_code FROM Volunteers WHERE volunteer_id = ?", (volunteer_id,)
    ).fetchone()["volunteer_code"]
    connection.close()

    total_hours = 0
    present_count = 0
    absent_count = 0
    for record in records:
        if record["attendance_status"] == "Present":
            present_count += 1
            total_hours += record["hours_worked"]
        elif record["attendance_status"] == "Absent":
            absent_count += 1

    return render_template(
        "volunteer/attendance.html",
        records=records, total_hours=total_hours, volunteer_code=volunteer_code,
        present_count=present_count, absent_count=absent_count
    )


# ---------- Profile ----------

@app.route("/volunteer/profile", methods=["GET", "POST"])
@login_required("volunteer")
def volunteer_profile():
    volunteer_id = session["user_id"]
    connection = get_db_connection()

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        skills = request.form.get("skills", "").strip()

        errors = []
        if full_name == "":
            errors.append("Full name is required.")
        if phone != "" and not re.match(r"^[0-9]{10}$", phone):
            errors.append("Phone number must have exactly 10 digits.")

        if errors:
            for error in errors:
                flash(error, "error")
        else:
            connection.execute(
                "UPDATE Volunteers SET full_name = ?, phone = ?, city = ?, skills = ? "
                "WHERE volunteer_id = ?",
                (full_name, phone, city, skills, volunteer_id)
            )
            connection.commit()
            session["user_name"] = full_name        # update the name shown in the navbar
            connection.close()
            flash("Profile updated successfully.", "success")
            return redirect(url_for("volunteer_profile"))

    volunteer = connection.execute(
        "SELECT * FROM Volunteers WHERE volunteer_id = ?", (volunteer_id,)
    ).fetchone()
    connection.close()
    return render_template("volunteer/profile.html", volunteer=volunteer)


# ---------- My QR code ----------
# The QR code is not stored as a file. It is drawn from the Volunteer ID every time it is asked for,
# so every volunteer always has exactly ONE QR code (the ID never changes) and there is nothing to
# lose, duplicate or get out of date. The only way it changes is when the super admin issues a new
# Volunteer ID (see "admin_regenerate_qr" below).

def qr_png_response(volunteer_code, download):
    """Make the PNG answer for a Volunteer ID. download=True makes the browser save the file."""
    picture = make_qr_png(volunteer_code, scale=10 if download else 8, border=4, ecc="Q")
    response = make_response(picture)
    response.headers["Content-Type"] = "image/png"
    response.headers["Cache-Control"] = "private, no-cache"      # a regenerated ID must show up at once
    if download:
        response.headers["Content-Disposition"] = 'attachment; filename="' + volunteer_code + '-QR.png"'
    return response


@app.route("/volunteer/qr.png")
@login_required("volunteer")
def volunteer_qr():
    connection = get_db_connection()
    row = connection.execute(
        "SELECT volunteer_code FROM Volunteers WHERE volunteer_id = ?", (session["user_id"],)
    ).fetchone()
    connection.close()
    if row is None or not row["volunteer_code"]:
        abort(404)
    return qr_png_response(row["volunteer_code"], request.args.get("download") == "1")


# ============================================================
# NGO ADMIN MODULE  (Step 7)
# Every page below is protected with @login_required("ngo").
# Every query is limited to session["user_id"] (the logged-in NGO's id), so one
# NGO can never see another NGO's events, applications or volunteers.
# ============================================================

@app.route("/ngo/dashboard")
@login_required("ngo")
def ngo_dashboard():
    ngo_id = session["user_id"]
    today = date.today().isoformat()
    connection = get_db_connection()

    # ---- The four statistics cards (all counted from the database) ----

    # Volunteers = different people that this NGO has approved at least once
    total_volunteers = connection.execute(
        """
        SELECT COUNT(DISTINCT Applications.volunteer_id)
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ? AND Applications.status IN ('Approved', 'Promoted')
        """,
        (ngo_id,)
    ).fetchone()[0]

    total_events = connection.execute(
        "SELECT COUNT(*) FROM Events WHERE ngo_id = ?", (ngo_id,)
    ).fetchone()[0]

    pending_applications = connection.execute(
        """
        SELECT COUNT(*)
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ? AND Applications.status IN ('Pending', 'Backup Pending')
        """,
        (ngo_id,)
    ).fetchone()[0]

    approved_applications = connection.execute(
        """
        SELECT COUNT(*)
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ? AND Applications.status IN ('Approved', 'Promoted')
        """,
        (ngo_id,)
    ).fetchone()[0]

    # ---- Attendance statistics ----
    # CASE WHEN ... THEN 1 ELSE 0 END turns a condition into 1 or 0, so SUM() can count it.
    attendance_row = connection.execute(
        """
        SELECT COALESCE(SUM(CASE WHEN Attendance.status = 'Present' THEN 1 ELSE 0 END), 0) AS present,
               COALESCE(SUM(CASE WHEN Attendance.status = 'Absent'  THEN 1 ELSE 0 END), 0) AS absent,
               COALESCE(SUM(CASE WHEN Attendance.status = 'Present' THEN Attendance.hours_worked ELSE 0 END), 0) AS hours
        FROM Attendance
        JOIN Applications ON Attendance.application_id = Applications.application_id
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ?
        """,
        (ngo_id,)
    ).fetchone()

    present_count = attendance_row["present"]
    absent_count = attendance_row["absent"]
    hours_given = attendance_row["hours"]

    marked_total = present_count + absent_count
    attendance_rate = round(present_count * 100 / marked_total) if marked_total > 0 else 0

    # Approved volunteers of events that are already over, but attendance is not marked yet
    awaiting_attendance = connection.execute(
        """
        SELECT COUNT(*)
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Events.ngo_id = ? AND Applications.status IN ('Approved', 'Promoted')
          AND Events.event_date < ? AND Attendance.attendance_id IS NULL
        """,
        (ngo_id, today)
    ).fetchone()[0]

    # ---- Recent activity: applications received + attendance marked, newest first ----
    recent_activity = connection.execute(
        """
        SELECT 'applied' AS kind, Volunteers.full_name, Events.title,
               Applications.applied_on AS happened_on, Applications.status AS detail,
               Applications.application_id AS ref_id
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ?

        UNION ALL

        SELECT 'attendance' AS kind, Volunteers.full_name, Events.title,
               Attendance.marked_on AS happened_on, Attendance.status AS detail,
               Attendance.attendance_id AS ref_id
        FROM Attendance
        JOIN Applications ON Attendance.application_id = Applications.application_id
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ?

        ORDER BY happened_on DESC, ref_id DESC
        LIMIT 8
        """,
        (ngo_id, ngo_id)
    ).fetchall()

    # ---- My next 5 upcoming events, with how many volunteers are approved so far ----
    upcoming_rows = connection.execute(
        """
        SELECT Events.event_id, Events.title, Events.event_date, Events.location,
               Events.volunteers_required,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status = 'Pending') AS pending_count
        FROM Events
        WHERE Events.ngo_id = ? AND Events.event_date >= ?
        ORDER BY Events.event_date ASC
        LIMIT 5
        """,
        (ngo_id, today)
    ).fetchall()

    # ---- TWO-STAGE overview: main + backup numbers for every upcoming event ----
    stage_events = []
    for row in connection.execute(
        "SELECT event_id, title, event_date, volunteers_required FROM Events "
        "WHERE ngo_id = ? AND event_date >= ? ORDER BY event_date ASC", (ngo_id, today)
    ).fetchall():
        item = dict(row)
        item["stage"] = get_stage(connection, row["event_id"])
        stage_events.append(item)

    # ---- Donations received by this NGO ----
    donation_summary = connection.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS count, "
        "COUNT(DISTINCT donor_id) AS donors FROM Donations WHERE ngo_id = ?",
        (ngo_id,)
    ).fetchone()
    recent_donations = connection.execute(
        """
        SELECT Donors.full_name, Donations.amount, Donations.message, Donations.donated_on
        FROM Donations
        JOIN Donors ON Donations.donor_id = Donors.donor_id
        WHERE Donations.ngo_id = ?
        ORDER BY Donations.donated_on DESC, Donations.donation_id DESC
        LIMIT 3
        """,
        (ngo_id,)
    ).fetchall()
    connection.close()

    # Work out the progress-bar percentage for each event (never above 100)
    upcoming_events = []
    for row in upcoming_rows:
        event = dict(row)
        if event["volunteers_required"] > 0:
            event["percent"] = min(100, round(event["approved_count"] * 100 / event["volunteers_required"]))
        else:
            event["percent"] = 0
        upcoming_events.append(event)

    return render_template(
        "ngo/dashboard.html",
        total_volunteers=total_volunteers, total_events=total_events,
        pending_applications=pending_applications, approved_applications=approved_applications,
        present_count=present_count, absent_count=absent_count, hours_given=hours_given,
        attendance_rate=attendance_rate, awaiting_attendance=awaiting_attendance,
        recent_activity=recent_activity, upcoming_events=upcoming_events, stage_events=stage_events,
        donation_summary=donation_summary, recent_donations=recent_donations,
    )


# ---------- Registered volunteers (volunteers this NGO has approved) ----------

@app.route("/ngo/volunteers")
@login_required("ngo")
def ngo_volunteers():
    ngo_id = session["user_id"]
    search = request.args.get("q", "").strip()

    # One row per volunteer. GROUP BY joins all of a volunteer's approved
    # applications into a single row, and COUNT / SUM add them up.
    sql = """
        SELECT Volunteers.volunteer_id, Volunteers.volunteer_code, Volunteers.full_name, Volunteers.email,
               Volunteers.phone, Volunteers.city, Volunteers.skills,
               COUNT(Applications.application_id) AS approved_events,
               COALESCE(SUM(CASE WHEN Attendance.status = 'Present' THEN 1 ELSE 0 END), 0) AS attended,
               COALESCE(SUM(CASE WHEN Attendance.status = 'Present' THEN Attendance.hours_worked ELSE 0 END), 0) AS hours
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        JOIN Events ON Applications.event_id = Events.event_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Events.ngo_id = ? AND Applications.status IN ('Approved', 'Promoted')
    """
    params = [ngo_id]

    if search != "":
        sql += (" AND (Volunteers.full_name LIKE ? OR Volunteers.email LIKE ? OR Volunteers.city LIKE ? "
                "OR Volunteers.skills LIKE ? OR Volunteers.volunteer_code LIKE ?)")
        like_text = "%" + search + "%"
        params.extend([like_text, like_text, like_text, like_text, like_text])

    sql += " GROUP BY Volunteers.volunteer_id ORDER BY Volunteers.full_name"

    connection = get_db_connection()
    volunteers = connection.execute(sql, params).fetchall()
    connection.close()

    return render_template("ngo/volunteers.html", volunteers=volunteers, search=search)


# ---------- NGO profile ----------

@app.route("/ngo/profile", methods=["GET", "POST"])
@login_required("ngo")
def ngo_profile():
    ngo_id = session["user_id"]
    connection = get_db_connection()

    if request.method == "POST":
        ngo_name = request.form.get("ngo_name", "").strip()
        admin_name = request.form.get("admin_name", "").strip()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        description = request.form.get("description", "").strip()
        website_url, website_error = clean_website_url(request.form.get("website_url", ""))
        remove_photo = request.form.get("remove_photo") == "1"
        photo = request.files.get("photo")

        errors = []
        if ngo_name == "":
            errors.append("NGO name is required.")
        if admin_name == "":
            errors.append("Admin name is required.")
        if phone != "" and not re.match(r"^[0-9]{10}$", phone):
            errors.append("Phone number must have exactly 10 digits.")
        if website_error:
            errors.append(website_error)

        # A new photo is checked and saved only when everything else is valid.
        new_photo_name = None
        if not errors and photo is not None and photo.filename != "":
            new_photo_name, photo_error = save_ngo_photo(photo)
            if photo_error:
                errors.append(photo_error)

        if errors:
            for error in errors:
                flash(error, "error")
        else:
            old_photo = connection.execute(
                "SELECT photo_file FROM NGOs WHERE ngo_id = ?", (ngo_id,)
            ).fetchone()["photo_file"]

            if new_photo_name:
                photo_file = new_photo_name
            elif remove_photo:
                photo_file = None
            else:
                photo_file = old_photo

            connection.execute(
                "UPDATE NGOs SET ngo_name = ?, admin_name = ?, phone = ?, city = ?, description = ?, "
                "website_url = ?, photo_file = ? WHERE ngo_id = ?",
                (ngo_name, admin_name, phone, city, description, website_url, photo_file, ngo_id)
            )
            connection.commit()
            if photo_file != old_photo:
                delete_ngo_photo_file(old_photo)
            session["user_name"] = ngo_name          # the navbar shows the NGO name
            connection.close()
            flash("NGO profile updated successfully.", "success")
            return redirect(url_for("ngo_profile"))

    ngo = connection.execute("SELECT * FROM NGOs WHERE ngo_id = ?", (ngo_id,)).fetchone()
    gallery = connection.execute(
        "SELECT photo_id, caption FROM NGOPhotos WHERE ngo_id = ? ORDER BY photo_id", (ngo_id,)
    ).fetchall()
    connection.close()
    return render_template("ngo/profile.html", ngo=ngo, gallery=gallery,
                           max_gallery=MAX_GALLERY_PHOTOS, max_at_once=MAX_PHOTOS_AT_ONCE)


# ---------- Send the registration documents again (after a rejection, or to fix a mistake) ----------

@app.route("/ngo/verification", methods=["POST"])
@login_required("ngo")
def ngo_resubmit_verification():
    ngo_id = session["user_id"]
    connection = get_db_connection()
    ngo = connection.execute("SELECT * FROM NGOs WHERE ngo_id = ?", (ngo_id,)).fetchone()

    if ngo["verification_status"] == "Verified":
        connection.close()
        flash("Your NGO is already verified.", "info")
        return redirect(url_for("ngo_profile"))

    number = request.form.get("registration_number", "").strip()
    if not is_valid_registration_number(number):
        connection.close()
        flash("Please enter your NGO's official registration number (5 to 30 letters, digits, spaces, - / or .).", "error")
        return redirect(url_for("ngo_profile"))
    if registration_number_in_use(connection, number, ngo_id):
        connection.close()
        flash("Another NGO already uses this registration number.", "error")
        return redirect(url_for("ngo_profile"))

    certificate_name = ngo["certificate_file"]
    uploaded = request.files.get("certificate")
    if uploaded is not None and uploaded.filename != "":      # a new certificate is optional here
        certificate_name, error = save_certificate(uploaded)
        if error:
            connection.close()
            flash(error, "error")
            return redirect(url_for("ngo_profile"))

    connection.execute(
        "UPDATE NGOs SET registration_number = ?, certificate_file = ?, verification_status = 'Pending', "
        "verification_note = NULL, verified_on = NULL WHERE ngo_id = ?",
        (number, certificate_name, ngo_id)
    )
    connection.commit()
    connection.close()
    flash("Your documents were sent to the super admin again.", "success")
    return redirect(url_for("ngo_profile"))


# ============================================================
# NGO EVENT MANAGEMENT  (Step 8)
# Add, edit, delete and view events.
# "Ownership check": every query that reads or changes ONE event also has
# "AND ngo_id = ?" so an NGO can never touch another NGO's event, even if
# it types that event's id into the address bar.
# ============================================================

# The categories an NGO can choose from (also used for the filter on the volunteer side)
EVENT_CATEGORIES = ["Environment", "Education", "Health", "Food Drive", "Community", "Other"]


def validate_event_form(form, old_event=None, approved_count=0):
    """
    Check the add/edit event form.
    Returns (errors, cleaned_values).  An empty 'errors' list means all is fine.
      old_event      -> the existing event when editing (None when adding)
      approved_count -> how many volunteers are already approved (when editing)
    """
    errors = []

    title = form.get("title", "").strip()
    description = form.get("description", "").strip()
    category = form.get("category", "").strip()
    location = form.get("location", "").strip()
    event_date = form.get("event_date", "").strip()
    hours_text = form.get("duration_hours", "").strip()
    needed_text = form.get("volunteers_required", "").strip()

    if title == "":
        errors.append("Event title is required.")
    elif len(title) > 100:
        errors.append("Event title must be 100 characters or less.")

    if description == "":
        errors.append("Event description is required.")
    if location == "":
        errors.append("Event location is required.")
    if category not in EVENT_CATEGORIES:
        errors.append("Please choose a category.")

    # Date: must be a real date. A NEW date cannot be in the past
    # (but when editing an old event we allow its existing date to stay).
    try:
        parsed_date = datetime.strptime(event_date, "%Y-%m-%d").date()
        date_is_new = old_event is None or event_date != old_event["event_date"]
        if date_is_new and parsed_date < date.today():
            errors.append("Event date cannot be in the past.")
    except ValueError:
        errors.append("Please choose a valid event date.")

    # Duration in hours: a number between 0.5 and 24
    duration_hours = 0
    try:
        duration_hours = float(hours_text)
        if not (0.5 <= duration_hours <= 24):
            errors.append("Duration must be between 0.5 and 24 hours.")
    except ValueError:
        errors.append("Duration must be a number (for example 4 or 2.5).")

    # Volunteers needed: a whole number from 1 to 1000
    volunteers_required = 0
    try:
        volunteers_required = int(needed_text)
        if volunteers_required < 1 or volunteers_required > 1000:
            errors.append("Volunteers required must be between 1 and 1000.")
        elif volunteers_required < approved_count:
            errors.append(
                "You have already approved " + str(approved_count) +
                " volunteers, so 'Volunteers required' cannot be less than " + str(approved_count) + "."
            )
    except ValueError:
        errors.append("Volunteers required must be a whole number.")

    cleaned = {
        "title": title, "description": description, "category": category,
        "location": location, "event_date": event_date,
        "duration_hours": duration_hours, "volunteers_required": volunteers_required,
    }
    return errors, cleaned


def get_my_event(connection, event_id):
    """Return the event ONLY if it belongs to the logged-in NGO, otherwise None."""
    return connection.execute(
        "SELECT * FROM Events WHERE event_id = ? AND ngo_id = ?",
        (event_id, session["user_id"])
    ).fetchone()


# ---------- List of my events ----------

@app.route("/ngo/events")
@login_required("ngo")
def ngo_events():
    ngo_id = session["user_id"]
    today = date.today().isoformat()

    when = request.args.get("when", "")
    if when not in ("upcoming", "past"):
        when = ""                                  # anything else means "all"

    sql = """
        SELECT Events.*,
               (SELECT COUNT(*) FROM Applications AS a WHERE a.event_id = Events.event_id) AS total_apps,
               (SELECT COUNT(*) FROM Applications AS a WHERE a.event_id = Events.event_id AND a.status = 'Pending') AS pending_count,
               (SELECT COUNT(*) FROM Applications AS a WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count
        FROM Events
        WHERE Events.ngo_id = ?
    """
    params = [ngo_id]

    if when == "upcoming":
        sql += " AND Events.event_date >= ? ORDER BY Events.event_date ASC"
        params.append(today)
    elif when == "past":
        sql += " AND Events.event_date < ? ORDER BY Events.event_date DESC"
        params.append(today)
    else:
        sql += " ORDER BY Events.event_date DESC"

    connection = get_db_connection()
    event_list = []
    for row in connection.execute(sql, params).fetchall():
        event = dict(row)
        event["stage"] = get_stage(connection, event["event_id"])      # main / backup numbers
        event_list.append(event)

    counts = {
        "all": connection.execute("SELECT COUNT(*) FROM Events WHERE ngo_id = ?", (ngo_id,)).fetchone()[0],
        "upcoming": connection.execute(
            "SELECT COUNT(*) FROM Events WHERE ngo_id = ? AND event_date >= ?", (ngo_id, today)).fetchone()[0],
        "past": connection.execute(
            "SELECT COUNT(*) FROM Events WHERE ngo_id = ? AND event_date < ?", (ngo_id, today)).fetchone()[0],
    }
    connection.close()

    return render_template("ngo/events.html", events=event_list, counts=counts, when=when, today=today)


# ---------- Add a new event ----------

@app.route("/ngo/events/add", methods=["GET", "POST"])
@login_required("ngo")
@verified_ngo_required
def ngo_event_add():
    if request.method == "POST":
        errors, cleaned = validate_event_form(request.form)

        if errors:
            for error in errors:
                flash(error, "error")
            return render_template(
                "ngo/event_form.html", mode="add", form=request.form,
                categories=EVENT_CATEGORIES, today=date.today().isoformat()
            )

        connection = get_db_connection()
        connection.execute(
            """
            INSERT INTO Events (ngo_id, title, description, category, location,
                                event_date, duration_hours, volunteers_required)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session["user_id"], cleaned["title"], cleaned["description"], cleaned["category"],
             cleaned["location"], cleaned["event_date"], cleaned["duration_hours"],
             cleaned["volunteers_required"])
        )
        connection.commit()
        connection.close()
        flash("Event created successfully. Volunteers can now see and apply for it.", "success")
        return redirect(url_for("ngo_events"))

    # GET: show an empty form with sensible starting values
    starting_values = {"duration_hours": "4", "volunteers_required": "10"}
    return render_template(
        "ngo/event_form.html", mode="add", form=starting_values,
        categories=EVENT_CATEGORIES, today=date.today().isoformat()
    )


# ---------- Edit an event ----------

@app.route("/ngo/events/<int:event_id>/edit", methods=["GET", "POST"])
@login_required("ngo")
@verified_ngo_required
def ngo_event_edit(event_id):
    connection = get_db_connection()
    event = get_my_event(connection, event_id)

    if event is None:
        connection.close()
        flash("Event not found.", "error")
        return redirect(url_for("ngo_events"))

    approved_count = connection.execute(
        "SELECT COUNT(*) FROM Applications WHERE event_id = ? AND status IN ('Approved', 'Promoted')", (event_id,)
    ).fetchone()[0]

    if request.method == "POST":
        errors, cleaned = validate_event_form(request.form, old_event=event, approved_count=approved_count)

        if errors:
            connection.close()
            for error in errors:
                flash(error, "error")
            return render_template(
                "ngo/event_form.html", mode="edit", event_id=event_id, form=request.form,
                categories=EVENT_CATEGORIES, today=date.today().isoformat()
            )

        connection.execute(
            """
            UPDATE Events
            SET title = ?, description = ?, category = ?, location = ?,
                event_date = ?, duration_hours = ?, volunteers_required = ?
            WHERE event_id = ? AND ngo_id = ?
            """,
            (cleaned["title"], cleaned["description"], cleaned["category"], cleaned["location"],
             cleaned["event_date"], cleaned["duration_hours"], cleaned["volunteers_required"],
             event_id, session["user_id"])
        )
        connection.commit()
        connection.close()
        flash("Event updated successfully.", "success")
        return redirect(url_for("ngo_event_detail", event_id=event_id))

    connection.close()

    # GET: fill the form with the event's current values
    current_values = {
        "title": event["title"],
        "description": event["description"],
        "category": event["category"] or "Other",
        "location": event["location"],
        "event_date": event["event_date"],
        "duration_hours": "%g" % event["duration_hours"],
        "volunteers_required": str(event["volunteers_required"]),
    }
    return render_template(
        "ngo/event_form.html", mode="edit", event_id=event_id, form=current_values,
        categories=EVENT_CATEGORIES, today=date.today().isoformat()
    )


# ---------- Delete an event ----------

@app.route("/ngo/events/<int:event_id>/delete", methods=["POST"])
@login_required("ngo")
def ngo_event_delete(event_id):
    connection = get_db_connection()
    event = get_my_event(connection, event_id)

    if event is None:
        connection.close()
        flash("Event not found.", "error")
        return redirect(url_for("ngo_events"))

    application_count = connection.execute(
        "SELECT COUNT(*) FROM Applications WHERE event_id = ?", (event_id,)
    ).fetchone()[0]

    # Because of ON DELETE CASCADE in the database, this one line also removes
    # the event's applications and their attendance records.
    connection.execute("DELETE FROM Events WHERE event_id = ? AND ngo_id = ?", (event_id, session["user_id"]))
    connection.commit()
    connection.close()

    message = "Event '" + event["title"] + "' deleted."
    if application_count > 0:
        message += " " + str(application_count) + " related application(s) were removed too."
    flash(message, "success")
    return redirect(url_for("ngo_events"))


# ---------- Event details and participation ----------

@app.route("/ngo/events/<int:event_id>")
@login_required("ngo")
def ngo_event_detail(event_id):
    connection = get_db_connection()
    event = get_my_event(connection, event_id)

    if event is None:
        connection.close()
        flash("Event not found.", "error")
        return redirect(url_for("ngo_events"))

    # Everyone who applied for this event. Pending ones are listed first.
    applicants = connection.execute(
        """
        SELECT Applications.application_id, Applications.status, Applications.applied_on,
               Applications.withdrawn_on, Applications.withdraw_reason, Applications.is_backup,
               Applications.reviewed_on, Applications.promoted_on, Applications.replaces_application_id,
               Volunteers.full_name, Volunteers.email, Volunteers.phone, Volunteers.city,
               Volunteers.volunteer_code,
               Attendance.status AS attendance_status, Attendance.hours_worked,
               Attendance.check_in_time, Attendance.check_out_time,
               (SELECT rv.full_name FROM Applications AS r JOIN Volunteers AS rv ON r.volunteer_id = rv.volunteer_id
                WHERE r.application_id = Applications.replaces_application_id) AS replaces_name,
               (SELECT bv.full_name FROM Applications AS b JOIN Volunteers AS bv ON b.volunteer_id = bv.volunteer_id
                WHERE b.replaces_application_id = Applications.application_id) AS replaced_by_name
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Applications.event_id = ?
        ORDER BY CASE Applications.status WHEN 'Pending' THEN 0 WHEN 'Backup Pending' THEN 0
                                          WHEN 'Approved' THEN 1 WHEN 'Promoted' THEN 1
                                          WHEN 'Backup Approved' THEN 1 ELSE 2 END,
                 Applications.application_id
        """,
        (event_id,)
    ).fetchall()
    stage = get_stage(connection, event_id)
    waiting_replacement = withdrawn_main_volunteers(connection, event_id)
    connection.close()

    # TWO SEPARATE LISTS: main volunteers (incl. promoted ones) and backup applicants.
    # A withdrawn volunteer is shown in the list where they applied.
    main_people = [p for p in applicants if p["is_backup"] == 0 or p["status"] == "Promoted" or p["promoted_on"]]
    backup_people = [p for p in applicants if p["is_backup"] == 1 and p["status"] != "Promoted" and not p["promoted_on"]]
    # Backup volunteers the NGO may choose as a replacement (approved ones first, then pending ones)
    ready_backups = ([p for p in backup_people if p["status"] == "Backup Approved"]
                     + [p for p in backup_people if p["status"] == "Backup Pending"])

    summary = {"total": len(applicants), "Pending": stage["main_pending"], "Approved": stage["main_approved"],
               "Rejected": 0, "Withdrawn": 0, "present": 0, "hours": 0}
    for person in applicants:
        if person["status"] == "Rejected":
            summary["Rejected"] += 1
        elif person["status"] == "Withdrawn":
            summary["Withdrawn"] += 1
        if person["attendance_status"] == "Present":
            summary["present"] += 1
            summary["hours"] += person["hours_worked"]

    is_past = event["event_date"] < date.today().isoformat()
    can_mark_attendance = summary["Approved"] > 0 and event["event_date"] <= date.today().isoformat()
    return render_template("ngo/event_detail.html", event=event, applicants=applicants,
                           main_people=main_people, backup_people=backup_people, ready_backups=ready_backups,
                           waiting_replacement=waiting_replacement, stage=stage,
                           summary=summary, is_past=is_past, can_mark_attendance=can_mark_attendance)


# ============================================================
# APPLICATION APPROVAL  (Step 9)
# The NGO reviews volunteer applications and clicks Approve or Reject.
# ============================================================

# ---------------------------------------------------------------------------
# Automatic clean-up of outdated applications.
# An application that is still 'Pending' after its event date has passed can no
# longer be approved or rejected, so it is deleted automatically. Approved,
# Rejected and Withdrawn applications are never touched (they are history).
# The clean-up runs at most once per day (and once at start-up).
# ---------------------------------------------------------------------------
_last_cleanup_day = None


def remove_outdated_applications():
    connection = get_db_connection()
    try:
        cursor = connection.execute(
            """
            DELETE FROM Applications
            WHERE status IN ('Pending', 'Backup Pending')
              AND event_id IN (SELECT event_id FROM Events WHERE event_date < ?)
            """,
            (date.today().isoformat(),)
        )
        connection.commit()
        return cursor.rowcount
    finally:
        connection.close()


@app.before_request
def auto_cleanup_outdated_applications():
    global _last_cleanup_day
    today = date.today().isoformat()
    if _last_cleanup_day != today and request.endpoint != "static":
        _last_cleanup_day = today
        remove_outdated_applications()


@app.context_processor
def inject_pending_badge():
    """
    A 'context processor' adds extra variables to EVERY template.
    Here it gives the NGO sidebar the number of pending applications (the red
    badge next to "Applications"). For volunteers and visitors it is simply 0.
    """
    if session.get("role") == "ngo" and "user_id" in session:
        connection = get_db_connection()
        pending_total = connection.execute(
            """
            SELECT COUNT(*)
            FROM Applications
            JOIN Events ON Applications.event_id = Events.event_id
            WHERE Events.ngo_id = ? AND Applications.status IN ('Pending', 'Backup Pending')
            """,
            (session["user_id"],)
        ).fetchone()[0]
        status_row = connection.execute(
            "SELECT verification_status FROM NGOs WHERE ngo_id = ?", (session["user_id"],)
        ).fetchone()
        connection.close()
        return {"pending_badge": pending_total,
                "ngo_status": status_row["verification_status"] if status_row else "Verified"}
    return {"pending_badge": 0, "ngo_status": "Verified"}


# ---------- All applications for my events ----------

@app.route("/ngo/applications")
@login_required("ngo")
def ngo_applications():
    ngo_id = session["user_id"]

    status = request.args.get("status", "")
    if status not in ("Pending", "Approved", "Rejected", "Withdrawn", "Backup"):
        status = ""                                   # anything else means "all"

    connection = get_db_connection()

    # The events of this NGO (they fill the "filter by event" drop-down)
    my_events = connection.execute(
        "SELECT event_id, title FROM Events WHERE ngo_id = ? ORDER BY event_date DESC", (ngo_id,)
    ).fetchall()
    my_event_ids = [event["event_id"] for event in my_events]

    # Optional filter: show only one event. Ignore ids that are not mine.
    try:
        event_filter = int(request.args.get("event", ""))
    except ValueError:
        event_filter = 0
    if event_filter not in my_event_ids:
        event_filter = 0

    # Build the query in pieces (user values go only into 'params')
    sql = """
        SELECT Applications.application_id, Applications.status, Applications.applied_on,
               Applications.withdrawn_on, Applications.withdraw_reason,
               Volunteers.full_name, Volunteers.email, Volunteers.phone,
               Volunteers.city, Volunteers.skills,
               Events.event_id, Events.title, Events.event_date, Events.volunteers_required,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count,
               Attendance.status AS attendance_status
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        JOIN Events ON Applications.event_id = Events.event_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Events.ngo_id = ?
    """
    params = [ngo_id]

    if status == "Approved":                          # main volunteers = Approved + Promoted
        sql += " AND Applications.status IN ('Approved', 'Promoted')"
    elif status == "Backup":                          # every backup-stage application
        sql += " AND Applications.status IN ('Backup Pending', 'Backup Approved', 'Backup Rejected')"
    elif status != "":
        sql += " AND Applications.status = ?"
        params.append(status)
    if event_filter != 0:
        sql += " AND Events.event_id = ?"
        params.append(event_filter)

    # Pending applications first (they need a decision), then the newest
    sql += (" ORDER BY CASE Applications.status WHEN 'Pending' THEN 0 WHEN 'Backup Pending' THEN 0 ELSE 1 END,"
            " Applications.application_id DESC")
    applications = connection.execute(sql, params).fetchall()

    # Numbers shown on the tabs (they respect the event filter)
    count_sql = """
        SELECT Applications.status, COUNT(*) AS total
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        WHERE Events.ngo_id = ?
    """
    count_params = [ngo_id]
    if event_filter != 0:
        count_sql += " AND Events.event_id = ?"
        count_params.append(event_filter)
    count_sql += " GROUP BY Applications.status"

    counts = {"All": 0, "Pending": 0, "Approved": 0, "Rejected": 0, "Withdrawn": 0, "Backup": 0}
    for row in connection.execute(count_sql, count_params).fetchall():
        if row["status"] == "Promoted":
            counts["Approved"] += row["total"]
        elif row["status"] in BACKUP_STATUSES:
            counts["Backup"] += row["total"]
        else:
            counts[row["status"]] = row["total"]
        counts["All"] += row["total"]
    connection.close()

    return render_template(
        "ngo/applications.html",
        applications=applications, counts=counts, my_events=my_events,
        active_status=status, event_filter=event_filter, today=date.today().isoformat()
    )


# ---------- Approve or reject ----------

def review_redirect_url(form):
    """Decide where to send the NGO after a decision (back to the page it came from)."""
    if form.get("from") == "event":
        try:
            return url_for("ngo_event_detail", event_id=int(form.get("event_id", "")))
        except ValueError:
            pass

    status = form.get("status", "")
    if status not in ("Pending", "Approved", "Rejected", "Withdrawn", "Backup"):
        status = None
    try:
        event_filter = int(form.get("event", ""))
    except ValueError:
        event_filter = None
    # url_for leaves out values that are None
    return url_for("ngo_applications", status=status, event=event_filter)


@app.route("/ngo/applications/<int:application_id>/review", methods=["POST"])
@login_required("ngo")
@verified_ngo_required
def review_application(application_id):
    """
    Approve or reject ONE application. Main applications (Pending) and backup applications
    (Backup Pending) have separate statuses, so a backup applicant is never counted as a main volunteer.
    """
    go_back_to = review_redirect_url(request.form)

    decision = request.form.get("decision", "")
    if decision not in ("approve", "reject"):
        flash("Invalid action.", "error")
        return redirect(go_back_to)

    connection = get_db_connection()

    # Ownership check: the application must belong to one of MY events.
    application = connection.execute(
        """
        SELECT Applications.application_id, Applications.status, Applications.event_id,
               Events.title, Events.event_date, Events.volunteers_required,
               Volunteers.full_name,
               (SELECT COUNT(*) FROM Attendance
                WHERE Attendance.application_id = Applications.application_id) AS attendance_marked
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        WHERE Applications.application_id = ? AND Events.ngo_id = ?
        """,
        (application_id, session["user_id"])
    ).fetchone()

    if application is None:
        connection.close()
        flash("Application not found.", "error")
        return redirect(go_back_to)

    name = application["full_name"]
    title = application["title"]
    current = application["status"]
    is_over = application["event_date"] < date.today().isoformat()

    # ---------------- BACKUP STAGE applications ----------------
    if current in BACKUP_STATUSES:
        new_status = "Backup Approved" if decision == "approve" else "Backup Rejected"
        if current == new_status:
            flash(name + " is already " + new_status.lower() + ".", "info")
        elif is_over:
            flash("This event is already over, so the backup application cannot be changed.", "error")
        else:
            stage = get_stage(connection, application["event_id"])
            if new_status == "Backup Approved" and current == "Backup Rejected" and stage["backup_seats_left"] <= 0:
                flash("The backup list of '" + title + "' is full (" + str(stage["backup_capacity"]) +
                      " places), so a rejected backup application cannot be approved again.", "error")
            else:
                connection.execute(
                    "UPDATE Applications SET status = ?, reviewed_on = ? WHERE application_id = ?",
                    (new_status, now_text(), application_id)
                )
                connection.commit()
                if new_status == "Backup Approved":
                    flash(name + " is now an approved BACKUP volunteer for '" + title + "'.", "success")
                else:
                    flash("Rejected " + name + "'s backup application for '" + title + "'.", "success")

    # ---------------- cannot be reviewed ----------------
    elif current == "Withdrawn":
        flash(name + " withdrew from this event. They have to apply again before you can approve them.", "error")

    elif current == "Promoted":
        flash(name + " was promoted from the backup list and is a main volunteer now. "
              "Use 'Mark unavailable' if they cannot attend.", "error")

    # ---------------- MAIN STAGE applications ----------------
    else:
        new_status = "Approved" if decision == "approve" else "Rejected"
        if current == new_status:
            flash(name + " is already " + new_status.lower() + ".", "info")

        elif new_status == "Approved":
            stage = get_stage(connection, application["event_id"])
            if is_over:
                flash("This event is already over, so the application cannot be approved.", "error")
            elif stage["main_approved"] >= application["volunteers_required"]:
                flash("All " + str(application["volunteers_required"]) + " main positions for '" + title +
                      "' are filled. Volunteers who apply now join the backup list.", "error")
            else:
                connection.execute(
                    "UPDATE Applications SET status = 'Approved', reviewed_on = ?, "
                    "withdrawn_on = NULL, withdraw_reason = NULL WHERE application_id = ?",
                    (now_text(), application_id)
                )
                connection.commit()
                flash("Approved " + name + " for '" + title + "'.", "success")
                # This approval may have completed the main team -> the backup stage opens by itself.
                was_open = stage["backup_open"]
                stage = get_stage(connection, application["event_id"])
                if stage["backup_open"] and not was_open:
                    flash("All " + str(stage["required"]) + " main positions are filled. The BACKUP stage is now open ("
                          + str(stage["backup_capacity"]) + " backup places).", "info")

        else:  # new_status == "Rejected"
            if application["attendance_marked"] > 0:
                flash("Attendance is already recorded for " + name + ", so this application cannot be rejected.", "error")
            else:
                was_approved = current == "Approved"
                connection.execute(
                    "UPDATE Applications SET status = 'Rejected', reviewed_on = ?, "
                    "withdrawn_on = ?, withdraw_reason = ? WHERE application_id = ?",
                    (now_text(), now_text() if was_approved else None,
                     "Rejected by the NGO after approval" if was_approved else None, application_id)
                )
                connection.commit()
                flash("Rejected " + name + "'s application for '" + title + "'.", "success")
                if was_approved:
                    flash("A main position is free now. You can replace " + name +
                          " with a backup volunteer (see 'Replace a Main Volunteer' on the event page).", "info")

    connection.close()
    return redirect(go_back_to)


# ---------- Main volunteer cancels / becomes unavailable (NGO side) ----------

@app.route("/ngo/applications/<int:application_id>/unavailable", methods=["POST"])
@login_required("ngo")
@verified_ngo_required
def mark_unavailable(application_id):
    """
    The NGO records that an approved MAIN volunteer can no longer come. The application becomes
    'Withdrawn' (history is kept) and the position is free, so a backup volunteer can replace them.
    """
    go_back_to = review_redirect_url(request.form)
    reason = request.form.get("reason", "").strip()[:300] or "Marked unavailable by the NGO"

    connection = get_db_connection()
    application = connection.execute(
        """
        SELECT Applications.status, Events.title, Events.event_date, Volunteers.full_name,
               (SELECT COUNT(*) FROM Attendance
                WHERE Attendance.application_id = Applications.application_id) AS attendance_marked
        FROM Applications
        JOIN Events ON Applications.event_id = Events.event_id
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        WHERE Applications.application_id = ? AND Events.ngo_id = ?
        """,
        (application_id, session["user_id"])
    ).fetchone()

    if application is None:
        flash("Application not found.", "error")
    elif application["status"] not in MAIN_STATUSES:
        flash("Only an approved main volunteer can be marked unavailable.", "error")
    elif application["event_date"] < date.today().isoformat():
        flash("This event is already over.", "error")
    elif application["attendance_marked"] > 0:
        flash("Attendance is already recorded for " + application["full_name"] + ", so this cannot be changed.", "error")
    else:
        connection.execute(
            "UPDATE Applications SET status = 'Withdrawn', withdrawn_on = ?, withdraw_reason = ? "
            "WHERE application_id = ? AND status IN ('Approved', 'Promoted')",
            (now_text(), reason, application_id)
        )
        connection.commit()
        flash(application["full_name"] + " is marked unavailable for '" + application["title"] +
              "'. You can now replace them with an approved backup volunteer.", "success")

    connection.close()
    return redirect(go_back_to)


# ---------- Promote an approved backup volunteer to the main team ----------

@app.route("/ngo/events/<int:event_id>/promote", methods=["POST"])
@login_required("ngo")
@verified_ngo_required
def promote_backup(event_id):
    """
    Replace a withdrawn main volunteer with ONE 'Backup Approved' volunteer.
      * the backup application becomes 'Promoted' (it keeps its own application_id, so attendance and
        hours are recorded for the new volunteer only; the original volunteer stays 'Withdrawn')
      * the NGO chooses the backup volunteer itself (nobody is promoted automatically). A 'Backup Pending'
        applicant chosen here is approved and promoted in one step; a 'Backup Rejected' one can never be promoted
      * promotion needs a free main position, so the original requirement is never exceeded
    """
    go_back_to = url_for("ngo_event_detail", event_id=event_id)
    backup_id = request.form.get("backup_application_id", type=int)
    replaced_id = request.form.get("replaces_application_id", type=int)

    connection = get_db_connection()
    event = get_my_event(connection, event_id)
    if event is None:
        connection.close()
        flash("Event not found.", "error")
        return redirect(url_for("ngo_events"))

    if event["event_date"] < date.today().isoformat():
        connection.close()
        flash("This event is already over, so nobody can be promoted.", "error")
        return redirect(go_back_to)

    backup = connection.execute(
        """
        SELECT Applications.application_id, Applications.status, Volunteers.full_name
        FROM Applications JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        WHERE Applications.application_id = ? AND Applications.event_id = ?
        """,
        (backup_id, event_id)
    ).fetchone()
    if backup is None:
        connection.close()
        flash("Please choose a backup volunteer.", "error")
        return redirect(go_back_to)
    if backup["status"] not in ("Backup Approved", "Backup Pending"):
        connection.close()
        flash("This backup application cannot be promoted. " + backup["full_name"] +
              " is '" + backup["status"] + "'. Only a pending or approved backup can replace a main volunteer.", "error")
        return redirect(go_back_to)

    stage = get_stage(connection, event_id)
    if stage["vacancies"] <= 0:
        connection.close()
        flash("There is no free main position. A backup volunteer can only replace a main volunteer who has withdrawn.", "error")
        return redirect(go_back_to)

    # Main volunteers who withdrew and have not been replaced yet.
    open_replacements = [row["application_id"] for row in withdrawn_main_volunteers(connection, event_id)]
    if replaced_id is not None and replaced_id not in open_replacements:
        connection.close()
        flash("That volunteer is not waiting for a replacement.", "error")
        return redirect(go_back_to)
    if replaced_id is None and open_replacements:
        connection.close()
        flash("Please choose which withdrawn volunteer is being replaced.", "error")
        return redirect(go_back_to)

    connection.execute(
        "UPDATE Applications SET status = 'Promoted', promoted_on = ?, reviewed_on = COALESCE(reviewed_on, ?), "
        "replaces_application_id = ? WHERE application_id = ? AND status IN ('Backup Approved', 'Backup Pending')",
        (now_text(), now_text(), replaced_id, backup_id)
    )
    connection.commit()
    connection.close()
    flash(backup["full_name"] + (" is approved and promoted" if backup["status"] == "Backup Pending" else " is promoted")
          + " to the main team of '" + event["title"] + "'.", "success")
    return redirect(go_back_to)


def withdrawn_main_volunteers(connection, event_id):
    """
    Main volunteers (original or promoted) whose place is empty and not replaced yet:
    they withdrew, were marked unavailable, or were REJECTED by the NGO after being approved.
    (Rejecting a plain pending application does not empty a place, so it is not listed.)
    """
    return connection.execute(
        """
        SELECT Applications.application_id, Applications.withdrawn_on, Applications.withdraw_reason,
               Volunteers.full_name, Volunteers.volunteer_code
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        WHERE Applications.event_id = ? AND Applications.status IN ('Withdrawn', 'Rejected')
          AND Applications.withdrawn_on IS NOT NULL
          AND (Applications.is_backup = 0 OR Applications.promoted_on IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM Applications AS r WHERE r.replaces_application_id = Applications.application_id)
          AND NOT EXISTS (SELECT 1 FROM Attendance WHERE Attendance.application_id = Applications.application_id)
        ORDER BY Applications.withdrawn_on
        """,
        (event_id,)
    ).fetchall()


# ============================================================
# ATTENDANCE AND VOLUNTEER HOURS  (Step 10) - Volunteer ID system
# Every volunteer gets a unique Volunteer ID (e.g. VOL-7K3PQ2) when registering.
# On the day of the event the NGO admin opens the "Entry / Exit desk" and
#   * types the ID when the volunteer ARRIVES  -> Check In  (time saved)
#   * types the ID when the volunteer LEAVES   -> Check Out (hours = exit time - entry time)
#   * OR scans the volunteer's QR code with the camera. The QR code only contains the Volunteer ID,
#     so a scan is simply another way to "type" the ID: the SAME check-in / check-out code runs.
# The volunteer's total hours = the sum of hours_worked of the Present records.
# Volunteers who never arrived are marked Absent when the NGO clicks "Finish event".
# ============================================================

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def now_text():
    """The current date and time as text, the way we store it in the database."""
    return datetime.now().strftime(TIME_FORMAT)


def hours_between(start_text, end_text):
    """Hours between two saved times, rounded to 2 decimals (never negative, at most 24)."""
    seconds = (datetime.strptime(end_text, TIME_FORMAT) - datetime.strptime(start_text, TIME_FORMAT)).total_seconds()
    return round(min(max(seconds / 3600, 0), 24), 2)


def attendance_state(row):
    """
    Which stage is this volunteer at?
        Not arrived  -> no record yet
        Inside       -> checked in, not checked out yet
        Checked out  -> checked in and out (hours calculated)
        Present      -> an old record made before IDs existed (no times)
        Absent       -> marked absent when the event was finished
    """
    if row["attendance_status"] is None:
        return "Not arrived"
    if row["attendance_status"] == "Absent":
        return "Absent"
    if row["check_in_time"] and not row["check_out_time"]:
        return "Inside"
    if row["check_in_time"] and row["check_out_time"]:
        return "Checked out"
    return "Present"


# ---------- List of events that have approved volunteers ----------

@app.route("/ngo/attendance")
@login_required("ngo")
def ngo_attendance():
    ngo_id = session["user_id"]
    today = date.today().isoformat()

    connection = get_db_connection()
    rows = connection.execute(
        """
        SELECT Events.event_id, Events.title, Events.event_date, Events.location,
               (SELECT COUNT(*) FROM Applications AS a
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS approved_count,
               (SELECT COUNT(*) FROM Applications AS a
                JOIN Attendance AS t ON t.application_id = a.application_id
                WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted')) AS marked_count,
               (SELECT COALESCE(SUM(t.hours_worked), 0) FROM Applications AS a
                JOIN Attendance AS t ON t.application_id = a.application_id
                WHERE a.event_id = Events.event_id AND t.status = 'Present') AS hours
        FROM Events
        WHERE Events.ngo_id = ?
        ORDER BY Events.event_date DESC
        """,
        (ngo_id,)
    ).fetchall()
    connection.close()

    # Only events that have at least one approved volunteer are interesting here.
    needs_attention = []
    others = []
    for row in rows:
        if row["approved_count"] == 0:
            continue
        event = dict(row)

        if event["event_date"] > today:
            event["state"] = "Upcoming"
        elif event["marked_count"] == event["approved_count"]:
            event["state"] = "Complete"
        elif event["marked_count"] == 0:
            event["state"] = "Not marked"
        else:
            event["state"] = "Partly marked"

        if event["state"] in ("Not marked", "Partly marked"):
            needs_attention.append(event)
        else:
            others.append(event)

    # Events that still need attendance are shown first
    return render_template("ngo/attendance.html", events=needs_attention + others,
                           attention_count=len(needs_attention))


# ---------- The Entry / Exit desk of one event ----------

def get_event_roster(connection, event_id):
    """Approved volunteers of the event with their attendance record (if any)."""
    return connection.execute(
        """
        SELECT Applications.application_id, Volunteers.full_name, Volunteers.email, Volunteers.volunteer_code,
               Attendance.status AS attendance_status, Attendance.hours_worked,
               Attendance.check_in_time, Attendance.check_out_time
        FROM Applications
        JOIN Volunteers ON Applications.volunteer_id = Volunteers.volunteer_id
        LEFT JOIN Attendance ON Attendance.application_id = Applications.application_id
        WHERE Applications.event_id = ? AND Applications.status IN ('Approved', 'Promoted')
        ORDER BY Volunteers.full_name
        """,
        (event_id,)
    ).fetchall()


def scan_details(connection, event_id, code):
    """
    The volunteer's details that the Entry / Exit desk shows right after a QR scan.
    Returns None when no volunteer has this ID.
    """
    volunteer = connection.execute(
        "SELECT full_name, email, phone, city, skills, volunteer_code FROM Volunteers WHERE volunteer_code = ?",
        (code,)
    ).fetchone()
    if volunteer is None:
        return None

    details = {
        "name": volunteer["full_name"], "code": volunteer["volunteer_code"], "email": volunteer["email"],
        "phone": volunteer["phone"] or "-", "city": volunteer["city"] or "-", "skills": volunteer["skills"] or "-",
        "approved": False, "state": "Not approved for this event",
        "check_in": "-", "check_out": "-", "hours": None,
    }
    for person in get_event_roster(connection, event_id):
        if person["volunteer_code"] == volunteer["volunteer_code"]:
            details["approved"] = True
            details["state"] = attendance_state(person)
            details["check_in"] = pretty_time(person["check_in_time"])
            details["check_out"] = pretty_time(person["check_out_time"])
            if details["state"] in ("Checked out", "Present"):
                details["hours"] = person["hours_worked"]
    return details


def desk_reply(connection, event_id, code, desk_url):
    """
    End of a Check In / Check Out request.
      * Typed ID (normal form): go back to the desk page, which shows the flash message (as before).
      * QR scan (the page's JavaScript sends the header  X-Requested-With: fetch ): answer with JSON
        holding the same message plus the volunteer's details, so the page can show them without reloading.
    """
    if request.headers.get("X-Requested-With") == "fetch":
        messages = get_flashed_messages(with_categories=True)     # the message the code above just flashed
        details = scan_details(connection, event_id, code) if code else None
        connection.close()
        category, message = messages[-1] if messages else ("error", "Nothing was done.")
        return jsonify(ok=(category == "success"), category=category, message=message, volunteer=details)
    connection.close()
    return redirect(desk_url)


@app.route("/ngo/attendance/<int:event_id>", methods=["GET", "POST"])
@login_required("ngo")
@verified_ngo_required
def ngo_attendance_sheet(event_id):
    connection = get_db_connection()
    event = get_my_event(connection, event_id)         # ownership check

    if event is None:
        connection.close()
        flash("Event not found.", "error")
        return redirect(url_for("ngo_attendance"))

    today = date.today().isoformat()

    # The desk opens on the day of the event.
    if event["event_date"] > today:
        connection.close()
        flash("The Entry / Exit desk opens on the event date (" +
              datetime.strptime(event["event_date"], "%Y-%m-%d").strftime("%d %b %Y") + ").", "info")
        return redirect(url_for("ngo_attendance"))

    is_event_day = event["event_date"] == today

    if request.method == "POST":
        action = request.form.get("action", "")
        desk_url = url_for("ngo_attendance_sheet", event_id=event_id,
                           mode="out" if action in ("check_out", "out_all") else "in")

        # ---------- Check In / Check Out: the admin typed a Volunteer ID ----------
        if action in ("check_in", "check_out"):
            if not is_event_day:
                flash("Check-in and check-out can only be done on the day of the event.", "error")
                return desk_reply(connection, event_id, "", desk_url)

            code = normalize_volunteer_code(request.form.get("volunteer_code", ""))
            if code == "":
                flash("Please enter the Volunteer ID.", "error")
                return desk_reply(connection, event_id, "", desk_url)

            # Find the volunteer by ID, and (if any) his or her application for THIS event.
            person = connection.execute(
                """
                SELECT Volunteers.full_name, Volunteers.volunteer_code,
                       Applications.application_id, Applications.status AS application_status
                FROM Volunteers
                LEFT JOIN Applications ON Applications.volunteer_id = Volunteers.volunteer_id
                                      AND Applications.event_id = ?
                WHERE Volunteers.volunteer_code = ?
                """,
                (event_id, code)
            ).fetchone()

            if person is None:
                flash("No volunteer found with ID " + code + ". Please check the ID and try again.", "error")
                return desk_reply(connection, event_id, code, desk_url)

            label = person["full_name"] + " (" + person["volunteer_code"] + ")"

            # Only volunteers APPROVED for this NGO's event can be checked in or out.
            if person["application_id"] is None or person["application_status"] not in ("Approved", "Promoted"):
                flash(label + " is not approved for this event.", "error")
                return desk_reply(connection, event_id, code, desk_url)

            record = connection.execute(
                "SELECT * FROM Attendance WHERE application_id = ?", (person["application_id"],)
            ).fetchone()
            now = now_text()

            if action == "check_in":
                if record is not None and record["status"] == "Present":
                    when = pretty_time(record["check_in_time"])
                    flash(label + " is already checked in" + (" at " + when if when != "-" else "") + ".", "error")
                elif record is not None:
                    # Was marked Absent when the event was finished, but arrived after all.
                    connection.execute(
                        "UPDATE Attendance SET status = 'Present', hours_worked = 0, check_in_time = ?, "
                        "check_out_time = NULL, marked_on = CURRENT_TIMESTAMP WHERE application_id = ?",
                        (now, person["application_id"])
                    )
                    connection.commit()
                    flash("✔ " + label + " checked IN at " + pretty_time(now) + ".", "success")
                else:
                    connection.execute(
                        "INSERT INTO Attendance (application_id, status, hours_worked, check_in_time) "
                        "VALUES (?, 'Present', 0, ?)",
                        (person["application_id"], now)
                    )
                    connection.commit()
                    flash("✔ " + label + " checked IN at " + pretty_time(now) + ".", "success")

            else:  # check_out
                if record is None or record["status"] != "Present" or not record["check_in_time"]:
                    flash(label + " has not checked in yet, so cannot check out.", "error")
                elif record["check_out_time"]:
                    flash(label + " has already checked out at " + pretty_time(record["check_out_time"]) + ".", "error")
                else:
                    hours = hours_between(record["check_in_time"], now)
                    connection.execute(
                        "UPDATE Attendance SET check_out_time = ?, hours_worked = ?, marked_on = CURRENT_TIMESTAMP "
                        "WHERE application_id = ?",
                        (now, hours, person["application_id"])
                    )
                    connection.commit()
                    flash("✔ " + label + " checked OUT at " + pretty_time(now) +
                          ". Hours worked: " + ("%g" % hours) + ".", "success")

            return desk_reply(connection, event_id, code, desk_url)

        # ---------- Check out everyone who is still inside (someone forgot the exit scan) ----------
        if action == "out_all":
            if not is_event_day:
                connection.close()
                flash("Check-out can only be done on the day of the event.", "error")
                return redirect(desk_url)

            now = now_text()
            count = 0
            for person in get_event_roster(connection, event_id):
                if attendance_state(person) == "Inside":
                    connection.execute(
                        "UPDATE Attendance SET check_out_time = ?, hours_worked = ?, marked_on = CURRENT_TIMESTAMP "
                        "WHERE application_id = ?",
                        (now, hours_between(person["check_in_time"], now), person["application_id"])
                    )
                    count += 1
            connection.commit()
            connection.close()
            if count == 0:
                flash("Nobody is inside right now.", "info")
            else:
                flash(str(count) + " volunteer(s) checked out at " + pretty_time(now) + ".", "success")
            return redirect(desk_url)

        # ---------- Finish the event: everyone who never arrived becomes Absent ----------
        if action == "finish":
            roster = get_event_roster(connection, event_id)
            still_inside = [p for p in roster if attendance_state(p) == "Inside"]
            if still_inside:
                connection.close()
                flash(str(len(still_inside)) + " volunteer(s) are still checked in. Check them out first "
                      "(use \"Check out everyone inside\"), then finish the event.", "error")
                return redirect(desk_url)

            count = 0
            for person in roster:
                if attendance_state(person) == "Not arrived":
                    connection.execute(
                        "INSERT INTO Attendance (application_id, status, hours_worked) VALUES (?, 'Absent', 0)",
                        (person["application_id"],)
                    )
                    count += 1
            connection.commit()
            connection.close()
            if count == 0:
                flash("Everyone already has an attendance record. Nothing to finish.", "info")
            else:
                flash("Event finished. " + str(count) + " volunteer(s) who did not arrive were marked Absent.", "success")
            return redirect(desk_url)

        connection.close()
        flash("Unknown action.", "error")
        return redirect(desk_url)

    # ---------- GET: show the desk ----------
    roster = get_event_roster(connection, event_id)
    connection.close()

    rows = []
    summary = {"approved": len(roster), "inside": 0, "done": 0, "waiting": 0, "absent": 0, "hours": 0}
    for person in roster:
        state = attendance_state(person)
        if state == "Inside":
            summary["inside"] += 1
        elif state in ("Checked out", "Present"):
            summary["done"] += 1
            summary["hours"] += person["hours_worked"]
        elif state == "Absent":
            summary["absent"] += 1
        else:
            summary["waiting"] += 1
        rows.append({
            "full_name": person["full_name"], "email": person["email"],
            "volunteer_code": person["volunteer_code"], "state": state,
            "check_in_time": person["check_in_time"], "check_out_time": person["check_out_time"],
            "hours": person["hours_worked"],
        })

    # The mode (Entry or Exit) is remembered between scans so the admin can keep typing IDs.
    mode = "out" if request.args.get("mode") == "out" else "in"
    return render_template("ngo/attendance_sheet.html", event=event, rows=rows, summary=summary,
                           is_event_day=is_event_day, mode=mode)


# ============================================================
# SUPER ADMIN MODULE
# The super admin checks the registration number and certificate of every NGO and then
# VERIFIES or REJECTS it. Only verified NGOs can create events, approve volunteers and take
# attendance, and only their events and donation pages are shown to volunteers and donors.
# Every page is protected with @login_required("admin").
# ============================================================

NGO_STATUSES = ("Pending", "Verified", "Rejected")


@app.route("/admin/dashboard")
@login_required("admin")
def admin_dashboard():
    connection = get_db_connection()
    counts = {status: connection.execute(
        "SELECT COUNT(*) FROM NGOs WHERE verification_status = ?", (status,)).fetchone()[0]
        for status in NGO_STATUSES}
    totals = {
        "ngos": sum(counts.values()),
        "volunteers": connection.execute("SELECT COUNT(*) FROM Volunteers").fetchone()[0],
        "donors": connection.execute("SELECT COUNT(*) FROM Donors").fetchone()[0],
    }
    waiting = connection.execute(
        "SELECT ngo_id, ngo_name, registration_number, city, created_at FROM NGOs "
        "WHERE verification_status = 'Pending' ORDER BY created_at ASC, ngo_id ASC LIMIT 10"
    ).fetchall()
    connection.close()
    return render_template("admin/dashboard.html", counts=counts, totals=totals, waiting=waiting)


@app.route("/admin/ngos")
@login_required("admin")
def admin_ngos():
    status = request.args.get("status", "")
    if status not in NGO_STATUSES:
        status = ""
    search = request.args.get("q", "").strip()

    sql = """
        SELECT ngo_id, ngo_name, admin_name, email, city, registration_number,
               verification_status, created_at
        FROM NGOs WHERE 1 = 1
    """
    params = []
    if status != "":
        sql += " AND verification_status = ?"
        params.append(status)
    if search != "":
        sql += (" AND (ngo_name LIKE ? OR email LIKE ? OR city LIKE ? OR registration_number LIKE ?)")
        like_text = "%" + search + "%"
        params.extend([like_text] * 4)
    sql += " ORDER BY CASE verification_status WHEN 'Pending' THEN 0 ELSE 1 END, created_at DESC, ngo_id DESC"

    connection = get_db_connection()
    ngos = connection.execute(sql, params).fetchall()
    connection.close()
    return render_template("admin/ngos.html", ngos=ngos, status=status, search=search)


@app.route("/admin/ngos/<int:ngo_id>")
@login_required("admin")
def admin_ngo_detail(ngo_id):
    connection = get_db_connection()
    ngo = connection.execute("SELECT * FROM NGOs WHERE ngo_id = ?", (ngo_id,)).fetchone()
    if ngo is None:
        connection.close()
        flash("That NGO was not found.", "error")
        return redirect(url_for("admin_ngos"))

    # A registration number can belong to ONE real NGO. A repeat is a warning sign.
    same_number = []
    if ngo["registration_number"]:
        same_number = connection.execute(
            "SELECT ngo_id, ngo_name, verification_status FROM NGOs "
            "WHERE UPPER(REPLACE(registration_number, ' ', '')) = ? AND ngo_id != ?",
            (ngo["registration_number"].upper().replace(" ", ""), ngo_id)
        ).fetchall()
    same_name = connection.execute(
        "SELECT ngo_id, ngo_name, verification_status FROM NGOs "
        "WHERE LOWER(TRIM(ngo_name)) = ? AND ngo_id != ?", (ngo["ngo_name"].strip().lower(), ngo_id)
    ).fetchall()

    activity = {
        "events": connection.execute("SELECT COUNT(*) FROM Events WHERE ngo_id = ?", (ngo_id,)).fetchone()[0],
        "donations": connection.execute("SELECT COUNT(*) FROM Donations WHERE ngo_id = ?", (ngo_id,)).fetchone()[0],
    }
    connection.close()
    return render_template("admin/ngo_detail.html", ngo=ngo, same_number=same_number,
                           same_name=same_name, activity=activity)


@app.route("/admin/ngos/<int:ngo_id>/decision", methods=["POST"])
@login_required("admin")
def admin_ngo_decision(ngo_id):
    decision = request.form.get("decision", "")
    note = request.form.get("note", "").strip()
    go_back = url_for("admin_ngo_detail", ngo_id=ngo_id)

    if decision not in ("verify", "reject"):
        flash("Unknown decision.", "error")
        return redirect(go_back)
    if decision == "reject" and len(note) < 5:
        flash("Please write the reason for rejecting (at least 5 characters). The NGO will see it.", "error")
        return redirect(go_back)
    if len(note) > 300:
        flash("The note can have at most 300 characters.", "error")
        return redirect(go_back)

    connection = get_db_connection()
    ngo = connection.execute("SELECT ngo_name FROM NGOs WHERE ngo_id = ?", (ngo_id,)).fetchone()
    if ngo is None:
        connection.close()
        flash("That NGO was not found.", "error")
        return redirect(url_for("admin_ngos"))

    new_status = "Verified" if decision == "verify" else "Rejected"
    connection.execute(
        "UPDATE NGOs SET verification_status = ?, verification_note = ?, verified_on = CURRENT_TIMESTAMP "
        "WHERE ngo_id = ?",
        (new_status, note, ngo_id)
    )
    connection.commit()
    connection.close()
    flash(ngo["ngo_name"] + " is now " + new_status + ".", "success")
    return redirect(go_back)


@app.route("/admin/volunteers")
@login_required("admin")
def admin_volunteers():
    search = request.args.get("q", "").strip()
    sql = "SELECT volunteer_id, full_name, email, city, volunteer_code, created_at FROM Volunteers"
    params = []
    if search != "":
        sql += " WHERE full_name LIKE ? OR email LIKE ? OR volunteer_code LIKE ?"
        params = ["%" + search + "%"] * 3
    sql += " ORDER BY full_name"
    connection = get_db_connection()
    volunteers = connection.execute(sql, params).fetchall()
    connection.close()
    return render_template("admin/volunteers.html", volunteers=volunteers, search=search)


@app.route("/admin/volunteers/<int:volunteer_id>/regenerate-qr", methods=["POST"])
@login_required("admin")
def admin_regenerate_qr(volunteer_id):
    """
    Issue a NEW Volunteer ID (and so a new QR code) - for example when the volunteer lost the phone
    or shared the QR code. The old ID / QR stops working at once. Past attendance, applications and
    certificates are linked to the volunteer's number (volunteer_id), not to the code, so nothing is lost.
    """
    connection = get_db_connection()
    row = connection.execute(
        "SELECT full_name, volunteer_code FROM Volunteers WHERE volunteer_id = ?", (volunteer_id,)
    ).fetchone()
    if row is None:
        connection.close()
        flash("Volunteer not found.", "error")
        return redirect(url_for("admin_volunteers"))

    new_code = generate_volunteer_code(connection)
    connection.execute("UPDATE Volunteers SET volunteer_code = ? WHERE volunteer_id = ?", (new_code, volunteer_id))
    connection.commit()
    connection.close()
    flash("New QR code issued for " + row["full_name"] + ". Volunteer ID changed from "
          + (row["volunteer_code"] or "-") + " to " + new_code + ". The old QR code no longer works.", "success")
    return redirect(url_for("admin_volunteers"))


@app.route("/certificate/<int:ngo_id>")
@login_required(None)
def ngo_certificate(ngo_id):
    """Only the super admin, or the NGO that uploaded it, can open a certificate."""
    allowed = session.get("role") == "admin" or (session.get("role") == "ngo" and session.get("user_id") == ngo_id)
    if not allowed:
        abort(403)
    connection = get_db_connection()
    row = connection.execute("SELECT certificate_file FROM NGOs WHERE ngo_id = ?", (ngo_id,)).fetchone()
    connection.close()
    if row is None or not row["certificate_file"]:
        abort(404)
    return send_from_directory(CERTIFICATE_FOLDER, row["certificate_file"])


# ---------- NGO photo gallery (many photos per NGO) ----------

@app.route("/ngo/gallery/upload", methods=["POST"])
@login_required("ngo")
def ngo_gallery_upload():
    ngo_id = session["user_id"]
    files = [f for f in request.files.getlist("photos") if f and f.filename != ""]
    caption = request.form.get("caption", "").strip()[:100]

    if not files:
        flash("Please choose at least one photo.", "error")
        return redirect(url_for("ngo_profile") + "#gallery")
    if len(files) > MAX_PHOTOS_AT_ONCE:
        flash("You can upload at most " + str(MAX_PHOTOS_AT_ONCE) + " photos at a time.", "error")
        return redirect(url_for("ngo_profile") + "#gallery")

    connection = get_db_connection()
    already = connection.execute("SELECT COUNT(*) FROM NGOPhotos WHERE ngo_id = ?", (ngo_id,)).fetchone()[0]
    if already + len(files) > MAX_GALLERY_PHOTOS:
        connection.close()
        flash("Your gallery can have at most " + str(MAX_GALLERY_PHOTOS) + " photos (you have "
              + str(already) + "). Delete some photos first.", "error")
        return redirect(url_for("ngo_profile") + "#gallery")

    saved = 0
    for uploaded in files:
        file_name, error = save_ngo_photo(uploaded)
        if error:
            flash(uploaded.filename + ": " + error, "error")
            continue
        connection.execute(
            "INSERT INTO NGOPhotos (ngo_id, file_name, caption) VALUES (?, ?, ?)",
            (ngo_id, file_name, caption)
        )
        saved += 1
    connection.commit()
    connection.close()

    if saved:
        flash(str(saved) + " photo" + ("s" if saved != 1 else "") + " added to your gallery.", "success")
    return redirect(url_for("ngo_profile") + "#gallery")


@app.route("/ngo/gallery/<int:photo_id>/delete", methods=["POST"])
@login_required("ngo")
def ngo_gallery_delete(photo_id):
    connection = get_db_connection()
    # "AND ngo_id = ?" makes sure an NGO can only delete its OWN photos.
    row = connection.execute(
        "SELECT file_name FROM NGOPhotos WHERE photo_id = ? AND ngo_id = ?", (photo_id, session["user_id"])
    ).fetchone()
    if row is None:
        connection.close()
        flash("That photo was not found.", "error")
        return redirect(url_for("ngo_profile") + "#gallery")
    connection.execute("DELETE FROM NGOPhotos WHERE photo_id = ?", (photo_id,))
    connection.commit()
    connection.close()
    delete_ngo_photo_file(row["file_name"])
    flash("Photo deleted.", "success")
    return redirect(url_for("ngo_profile") + "#gallery")


@app.route("/ngo-gallery/<int:photo_id>")
@login_required(None)
def ngo_gallery_photo(photo_id):
    """Show one gallery photo to any logged-in user (only for verified NGOs, or to the owner / super admin)."""
    connection = get_db_connection()
    row = connection.execute(
        "SELECT NGOPhotos.file_name, NGOPhotos.ngo_id, NGOs.verification_status "
        "FROM NGOPhotos JOIN NGOs ON NGOs.ngo_id = NGOPhotos.ngo_id WHERE NGOPhotos.photo_id = ?", (photo_id,)
    ).fetchone()
    connection.close()
    if row is None:
        abort(404)
    is_owner_or_admin = session.get("role") == "admin" or (session.get("role") == "ngo" and session.get("user_id") == row["ngo_id"])
    if row["verification_status"] != "Verified" and not is_owner_or_admin:
        abort(404)
    return send_from_directory(PHOTO_FOLDER, row["file_name"])


def load_ngo_page(ngo_id):
    """Everything the donor / volunteer 'NGO page' shows: the NGO, its photos and its upcoming events."""
    connection = get_db_connection()
    ngo = connection.execute(
        "SELECT ngo_id, ngo_name, city, description, photo_file, website_url, created_at "
        "FROM NGOs WHERE ngo_id = ? AND verification_status = 'Verified'", (ngo_id,)
    ).fetchone()
    photos, upcoming = [], []
    if ngo is not None:
        photos = connection.execute(
            "SELECT photo_id, caption FROM NGOPhotos WHERE ngo_id = ? ORDER BY photo_id", (ngo_id,)
        ).fetchall()
        upcoming = connection.execute(
            "SELECT event_id, title, event_date, location FROM Events "
            "WHERE ngo_id = ? AND event_date >= ? ORDER BY event_date LIMIT 5",
            (ngo_id, date.today().isoformat())
        ).fetchall()
    connection.close()
    return ngo, photos, upcoming


@app.route("/donor/ngo/<int:ngo_id>")
@login_required("donor")
def donor_ngo_page(ngo_id):
    ngo, photos, upcoming = load_ngo_page(ngo_id)
    if ngo is None:
        flash("That NGO was not found.", "error")
        return redirect(url_for("donor_ngos"))
    return render_template("donor/ngo_page.html", ngo=ngo, photos=photos, upcoming=upcoming)


@app.route("/volunteer/ngo/<int:ngo_id>")
@login_required("volunteer")
def volunteer_ngo_page(ngo_id):
    ngo, photos, upcoming = load_ngo_page(ngo_id)
    if ngo is None:
        flash("That NGO was not found.", "error")
        return redirect(url_for("volunteer_events"))
    return render_template("volunteer/ngo_page.html", ngo=ngo, photos=photos, upcoming=upcoming)


@app.route("/ngo-photo/<int:ngo_id>")
@login_required(None)
def ngo_photo(ngo_id):
    """
    Show an NGO's photo. Any logged-in user (volunteer, donor, NGO, super admin) can see it,
    but only for an NGO the super admin has verified - or to the NGO itself / the super admin.
    """
    connection = get_db_connection()
    row = connection.execute(
        "SELECT photo_file, verification_status FROM NGOs WHERE ngo_id = ?", (ngo_id,)
    ).fetchone()
    connection.close()
    if row is None or not row["photo_file"]:
        abort(404)
    is_owner_or_admin = session.get("role") == "admin" or (session.get("role") == "ngo" and session.get("user_id") == ngo_id)
    if row["verification_status"] != "Verified" and not is_owner_or_admin:
        abort(404)
    return send_from_directory(PHOTO_FOLDER, row["photo_file"])


@app.errorhandler(413)
def file_too_big(error):
    flash("The upload is too big. Each file can be at most 2 MB (and at most 5 photos at a time).", "error")
    return redirect(request.referrer or url_for("home"))


# ============================================================
# DONOR MODULE
# Every donor page is protected with @login_required("donor").
# Every query uses session["user_id"], so a donor only sees his or her OWN donations.
# NOTE: a donation is only RECORDED here. No real payment gateway is connected,
# so no money moves (this is a college project).
# ============================================================

MIN_DONATION = 10
MAX_DONATION = 1000000


def parse_amount(text):
    """Turn the typed amount into a number. Returns (amount, error_message)."""
    text = text.strip().replace(",", "")
    try:
        amount = float(text)
    except ValueError:
        return None, "Please enter the donation amount as a number."
    if math.isnan(amount) or math.isinf(amount):
        return None, "Please enter a valid donation amount."
    if amount < MIN_DONATION or amount > MAX_DONATION:
        return None, "Donation must be between ₹%d and ₹%s." % (MIN_DONATION, format(MAX_DONATION, ","))
    return round(amount, 2), None


@app.route("/donor/dashboard")
@login_required("donor")
def donor_dashboard():
    donor_id = session["user_id"]
    connection = get_db_connection()

    summary = connection.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS count, "
        "COUNT(DISTINCT ngo_id) AS ngos, COALESCE(MAX(amount), 0) AS largest "
        "FROM Donations WHERE donor_id = ?",
        (donor_id,)
    ).fetchone()

    recent_donations = connection.execute(
        """
        SELECT Donations.amount, Donations.message, Donations.donated_on,
               NGOs.ngo_id, NGOs.ngo_name
        FROM Donations
        JOIN NGOs ON Donations.ngo_id = NGOs.ngo_id
        WHERE Donations.donor_id = ?
        ORDER BY Donations.donated_on DESC, Donations.donation_id DESC
        LIMIT 5
        """,
        (donor_id,)
    ).fetchall()

    top_ngos = connection.execute(
        """
        SELECT NGOs.ngo_id, NGOs.ngo_name, NGOs.city,
               SUM(Donations.amount) AS total, COUNT(*) AS times
        FROM Donations
        JOIN NGOs ON Donations.ngo_id = NGOs.ngo_id
        WHERE Donations.donor_id = ?
        GROUP BY NGOs.ngo_id
        ORDER BY total DESC
        LIMIT 5
        """,
        (donor_id,)
    ).fetchall()
    connection.close()

    return render_template("donor/dashboard.html", summary=summary,
                           recent_donations=recent_donations, top_ngos=top_ngos)


@app.route("/donor/ngos")
@login_required("donor")
def donor_ngos():
    donor_id = session["user_id"]
    search = request.args.get("q", "").strip()

    sql = """
        SELECT NGOs.ngo_id, NGOs.ngo_name, NGOs.city, NGOs.description, NGOs.photo_file, NGOs.website_url,
               (SELECT COUNT(*) FROM NGOPhotos WHERE NGOPhotos.ngo_id = NGOs.ngo_id) AS gallery_count,
               (SELECT COUNT(*) FROM Events WHERE Events.ngo_id = NGOs.ngo_id) AS event_count,
               (SELECT COALESCE(SUM(amount), 0) FROM Donations
                WHERE Donations.ngo_id = NGOs.ngo_id AND Donations.donor_id = ?) AS my_total
        FROM NGOs
        WHERE NGOs.verification_status = 'Verified'
    """
    values = [donor_id]
    if search != "":
        sql += " AND (NGOs.ngo_name LIKE ? OR NGOs.city LIKE ? OR NGOs.description LIKE ?)"
        like_text = "%" + search + "%"
        values += [like_text, like_text, like_text]
    sql += " ORDER BY NGOs.ngo_name"

    connection = get_db_connection()
    ngos = connection.execute(sql, values).fetchall()
    connection.close()
    return render_template("donor/ngos.html", ngos=ngos, search=search)


@app.route("/donor/donate/<int:ngo_id>", methods=["GET", "POST"])
@login_required("donor")
def donor_donate(ngo_id):
    connection = get_db_connection()
    ngo = connection.execute(
        "SELECT ngo_id, ngo_name, city, description, photo_file, website_url FROM NGOs WHERE ngo_id = ? AND verification_status = 'Verified'", (ngo_id,)
    ).fetchone()

    if ngo is None:
        connection.close()
        flash("That NGO was not found.", "error")
        return redirect(url_for("donor_ngos"))

    if request.method == "POST":
        amount, error = parse_amount(request.form.get("amount", ""))
        message = request.form.get("message", "").strip()

        if error is None and len(message) > 200:
            error = "The message can have at most 200 characters."

        if error:
            connection.close()
            flash(error, "error")
            return render_template("donor/donate.html", ngo=ngo, form=request.form,
                                   min_donation=MIN_DONATION, max_donation=MAX_DONATION)

        connection.execute(
            "INSERT INTO Donations (donor_id, ngo_id, amount, message) VALUES (?, ?, ?, ?)",
            (session["user_id"], ngo_id, amount, message)
        )
        connection.commit()
        connection.close()
        flash("Thank you! Your donation of ₹" + format(amount, ",.2f") + " to "
              + ngo["ngo_name"] + " was recorded.", "success")
        return redirect(url_for("donor_history"))

    connection.close()
    return render_template("donor/donate.html", ngo=ngo, form={},
                           min_donation=MIN_DONATION, max_donation=MAX_DONATION)


@app.route("/donor/donations")
@login_required("donor")
def donor_history():
    donor_id = session["user_id"]
    connection = get_db_connection()
    donations = connection.execute(
        """
        SELECT Donations.donation_id, Donations.amount, Donations.message, Donations.donated_on,
               NGOs.ngo_id, NGOs.ngo_name
        FROM Donations
        JOIN NGOs ON Donations.ngo_id = NGOs.ngo_id
        WHERE Donations.donor_id = ?
        ORDER BY Donations.donated_on DESC, Donations.donation_id DESC
        """,
        (donor_id,)
    ).fetchall()
    total = connection.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM Donations WHERE donor_id = ?", (donor_id,)
    ).fetchone()[0]
    connection.close()
    return render_template("donor/history.html", donations=donations, total=total)


@app.route("/donor/profile", methods=["GET", "POST"])
@login_required("donor")
def donor_profile():
    donor_id = session["user_id"]
    connection = get_db_connection()

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()

        errors = []
        if full_name == "":
            errors.append("Full name is required.")
        if phone != "" and not re.match(r"^[0-9]{10}$", phone):
            errors.append("Phone number must have exactly 10 digits.")

        if errors:
            for error in errors:
                flash(error, "error")
        else:
            connection.execute(
                "UPDATE Donors SET full_name = ?, phone = ?, city = ? WHERE donor_id = ?",
                (full_name, phone, city, donor_id)
            )
            connection.commit()
            session["user_name"] = full_name
            connection.close()
            flash("Profile updated successfully.", "success")
            return redirect(url_for("donor_profile"))

    donor = connection.execute("SELECT * FROM Donors WHERE donor_id = ?", (donor_id,)).fetchone()
    connection.close()
    return render_template("donor/profile.html", donor=donor)


# ---------- NGO side: all donations received ----------

@app.route("/ngo/donations")
@login_required("ngo")
def ngo_donations():
    ngo_id = session["user_id"]
    connection = get_db_connection()
    summary = connection.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS count, "
        "COUNT(DISTINCT donor_id) AS donors, COALESCE(MAX(amount), 0) AS largest "
        "FROM Donations WHERE ngo_id = ?",
        (ngo_id,)
    ).fetchone()
    donations = connection.execute(
        """
        SELECT Donors.full_name, Donors.city, Donations.amount, Donations.message, Donations.donated_on
        FROM Donations
        JOIN Donors ON Donations.donor_id = Donors.donor_id
        WHERE Donations.ngo_id = ?
        ORDER BY Donations.donated_on DESC, Donations.donation_id DESC
        """,
        (ngo_id,)
    ).fetchall()
    connection.close()
    return render_template("ngo/donations.html", summary=summary, donations=donations)


# ============================================================
# VOLUNTEER CERTIFICATES  (based on activity and hours)
# A volunteer earns certificates in two ways, both calculated from the Attendance table:
#   1. EVENT certificate    - one for every event where the NGO recorded the volunteer as Present
#                             with hours worked (the Entry / Exit desk).
#   2. MILESTONE certificate - when the volunteer's total hours with ONE NGO reach
#                             10 / 25 / 50 / 100 hours (Bronze / Silver / Gold / Platinum).
# The volunteer clicks "Generate" when eligible. The server re-checks eligibility, saves the
# certificate with a unique ID (so it can be verified publicly) and shows a printable page
# (Print -> Save as PDF). The certificate is signed by the NGO that recorded the hours.
# Only a VERIFIED NGO's records count, the same rule as the rest of the site.
# ============================================================

CERTIFICATE_TIERS = ((10, "Bronze"), (25, "Silver"), (50, "Gold"), (100, "Platinum"))
TIER_NAMES = dict(CERTIFICATE_TIERS)


def completed_event_records(connection, volunteer_id):
    """
    Every event this volunteer REALLY worked at: approved, marked Present with hours worked
    (more than 0), the event day has come, and the NGO is verified.
    certificate_code is filled when a certificate was already generated for that event.
    """
    return connection.execute(
        """
        SELECT Events.event_id, Events.title, Events.event_date, Events.ngo_id, NGOs.ngo_name,
               Attendance.hours_worked AS hours,
               VolunteerCertificates.certificate_code
        FROM Applications
        JOIN Events     ON Applications.event_id = Events.event_id
        JOIN NGOs       ON Events.ngo_id = NGOs.ngo_id
        JOIN Attendance ON Attendance.application_id = Applications.application_id
        LEFT JOIN VolunteerCertificates
               ON VolunteerCertificates.volunteer_id = Applications.volunteer_id
              AND VolunteerCertificates.event_id = Events.event_id
        WHERE Applications.volunteer_id = ?
          AND Applications.status IN ('Approved', 'Promoted')
          AND Attendance.status = 'Present'
          AND Attendance.hours_worked > 0
          AND Events.event_date <= ?
          AND NGOs.verification_status = 'Verified'
        ORDER BY Events.event_date DESC, Events.event_id DESC
        """,
        (volunteer_id, date.today().isoformat())
    ).fetchall()


def hours_by_ngo(records):
    """Add the hours up per NGO.  Returns {ngo_id: {"ngo_name": ..., "hours": ...}}"""
    totals = {}
    for record in records:
        entry = totals.setdefault(record["ngo_id"], {"ngo_name": record["ngo_name"], "hours": 0.0})
        entry["hours"] += record["hours"]
    for entry in totals.values():
        entry["hours"] = round(entry["hours"], 2)
    return totals


def issue_event_certificate(connection, volunteer_id, record):
    """Save the certificate of one event (or return the one that already exists). Returns its ID."""
    existing = connection.execute(
        "SELECT certificate_code FROM VolunteerCertificates WHERE volunteer_id = ? AND event_id = ?",
        (volunteer_id, record["event_id"])
    ).fetchone()
    if existing is not None:
        return existing["certificate_code"]
    code = generate_certificate_code(connection)
    try:
        connection.execute(
            "INSERT INTO VolunteerCertificates (certificate_code, volunteer_id, ngo_id, event_id, cert_type, "
            "title, event_date, hours) VALUES (?, ?, ?, ?, 'Event', ?, ?, ?)",
            (code, volunteer_id, record["ngo_id"], record["event_id"],
             record["title"], record["event_date"], round(record["hours"], 2))
        )
        connection.commit()
    except sqlite3.IntegrityError:
        # a double click created it a moment ago: use that one
        connection.rollback()
        return connection.execute(
            "SELECT certificate_code FROM VolunteerCertificates WHERE volunteer_id = ? AND event_id = ?",
            (volunteer_id, record["event_id"])
        ).fetchone()["certificate_code"]
    return code


def issue_milestone_certificate(connection, volunteer_id, ngo_id, threshold):
    """
    Save the hours-milestone certificate (or return the one that already exists). Returns its ID.
    A Bronze certificate says "10+ hours", Gold says "50+ hours" ... so the milestone itself is saved
    as the hours (not the running total), and a volunteer can hold several tiers without contradictions.
    """
    existing = connection.execute(
        "SELECT certificate_code FROM VolunteerCertificates "
        "WHERE volunteer_id = ? AND ngo_id = ? AND milestone_hours = ?",
        (volunteer_id, ngo_id, threshold)
    ).fetchone()
    if existing is not None:
        return existing["certificate_code"]
    tier = TIER_NAMES[threshold]
    code = generate_certificate_code(connection)
    try:
        connection.execute(
            "INSERT INTO VolunteerCertificates (certificate_code, volunteer_id, ngo_id, cert_type, "
            "milestone_hours, tier, title, hours) VALUES (?, ?, ?, 'Milestone', ?, ?, ?, ?)",
            (code, volunteer_id, ngo_id, threshold, tier, tier + " Volunteer", threshold)
        )
        connection.commit()
    except sqlite3.IntegrityError:
        connection.rollback()
        return connection.execute(
            "SELECT certificate_code FROM VolunteerCertificates "
            "WHERE volunteer_id = ? AND ngo_id = ? AND milestone_hours = ?",
            (volunteer_id, ngo_id, threshold)
        ).fetchone()["certificate_code"]
    return code


def load_certificate(connection, code):
    """One certificate with the volunteer's and NGO's details (None if the ID does not exist)."""
    if code == "":
        return None
    return connection.execute(
        """
        SELECT VolunteerCertificates.*, Volunteers.full_name AS volunteer_name,
               Volunteers.volunteer_code, NGOs.ngo_name, NGOs.admin_name AS signatory,
               NGOs.verification_status AS ngo_status
        FROM VolunteerCertificates
        JOIN Volunteers ON VolunteerCertificates.volunteer_id = Volunteers.volunteer_id
        JOIN NGOs       ON VolunteerCertificates.ngo_id = NGOs.ngo_id
        WHERE VolunteerCertificates.certificate_code = ?
        """,
        (code,)
    ).fetchone()


# ---------- Volunteer: my certificates ----------

@app.route("/volunteer/certificates")
@login_required("volunteer")
def volunteer_certificates():
    volunteer_id = session["user_id"]
    connection = get_db_connection()

    records = completed_event_records(connection, volunteer_id)
    ngo_totals = hours_by_ngo(records)

    issued = connection.execute(
        """
        SELECT VolunteerCertificates.*, NGOs.ngo_name
        FROM VolunteerCertificates
        JOIN NGOs ON VolunteerCertificates.ngo_id = NGOs.ngo_id
        WHERE VolunteerCertificates.volunteer_id = ?
        ORDER BY VolunteerCertificates.issued_on DESC, VolunteerCertificates.certificate_id DESC
        """,
        (volunteer_id,)
    ).fetchall()
    connection.close()

    issued_milestones = {(row["ngo_id"], row["milestone_hours"]): row["certificate_code"]
                         for row in issued if row["cert_type"] == "Milestone"}

    # Events that earned a certificate which has not been generated yet
    ready_events = [record for record in records if record["certificate_code"] is None]

    # Hours milestones, per NGO: which tiers are earned / already generated / still locked
    ngo_progress = []
    ready_milestones = []
    for ngo_id, entry in ngo_totals.items():
        tiers = []
        next_tier = None
        for threshold, tier in CERTIFICATE_TIERS:
            code = issued_milestones.get((ngo_id, threshold))
            earned = entry["hours"] >= threshold
            tiers.append({"threshold": threshold, "tier": tier, "earned": earned, "code": code})
            if earned and code is None:
                ready_milestones.append({"ngo_id": ngo_id, "ngo_name": entry["ngo_name"], "threshold": threshold,
                                         "tier": tier, "hours": entry["hours"]})
            if not earned and next_tier is None:
                next_tier = {"threshold": threshold, "tier": tier, "remaining": round(threshold - entry["hours"], 2)}
        percent = 100 if next_tier is None else int(entry["hours"] * 100 / next_tier["threshold"])
        ngo_progress.append({"ngo_id": ngo_id, "ngo_name": entry["ngo_name"], "hours": entry["hours"],
                             "tiers": tiers, "next": next_tier, "percent": percent})
    ngo_progress.sort(key=lambda item: -item["hours"])

    total_hours = round(sum(entry["hours"] for entry in ngo_totals.values()), 2)
    return render_template(
        "volunteer/certificates.html",
        issued=issued, ready_events=ready_events, ready_milestones=ready_milestones,
        ngo_progress=ngo_progress, total_hours=total_hours,
        ready_count=len(ready_events) + len(ready_milestones)
    )


@app.route("/volunteer/certificates/generate", methods=["POST"])
@login_required("volunteer")
def generate_certificate():
    volunteer_id = session["user_id"]
    kind = request.form.get("kind", "")
    connection = get_db_connection()

    # Eligibility is ALWAYS re-calculated here from the database; nothing sent by the form is trusted.
    records = completed_event_records(connection, volunteer_id)
    code = None

    if kind == "event":
        event_id = request.form.get("event_id", type=int)
        record = next((r for r in records if r["event_id"] == event_id), None)
        if record is not None:
            code = issue_event_certificate(connection, volunteer_id, record)

    elif kind == "milestone":
        ngo_id = request.form.get("ngo_id", type=int)
        threshold = request.form.get("milestone", type=int)
        entry = hours_by_ngo(records).get(ngo_id)
        if entry is not None and threshold in TIER_NAMES and entry["hours"] >= threshold:
            code = issue_milestone_certificate(connection, volunteer_id, ngo_id, threshold)

    connection.close()

    if code is None:
        flash("You are not eligible for that certificate yet. Certificates need hours recorded by a verified NGO.", "error")
        return redirect(url_for("volunteer_certificates"))
    flash("Your certificate is ready. Use Print / Save as PDF to download it.", "success")
    return redirect(url_for("view_certificate", code=code))


# ---------- One printable certificate (volunteer, issuing NGO, super admin) ----------

@app.route("/volunteer-certificate/<code>")
@login_required(None)
def view_certificate(code):
    connection = get_db_connection()
    certificate = load_certificate(connection, normalize_certificate_code(code))
    connection.close()

    role = session.get("role")
    user_id = session["user_id"]
    allowed = certificate is not None and (
        role == "admin"
        or (role == "volunteer" and certificate["volunteer_id"] == user_id)
        or (role == "ngo" and certificate["ngo_id"] == user_id)
    )
    if not allowed:
        # same message whether it does not exist or belongs to someone else (reveals nothing)
        flash("Certificate not found.", "error")
        return redirect(url_for("dashboard"))

    back_pages = {"volunteer": "volunteer_certificates", "ngo": "ngo_certificates", "admin": "admin_dashboard"}
    return render_template("certificate.html", certificate=certificate,
                           back_url=url_for(back_pages[role]),
                           verify_url=url_for("verify_certificate", code=certificate["certificate_code"], _external=True))


# ---------- PUBLIC: anyone can check that a certificate ID is genuine ----------

@app.route("/verify-certificate")
def verify_certificate():
    entered = request.args.get("code", "").strip()[:40]
    certificate = None
    if entered != "":
        connection = get_db_connection()
        certificate = load_certificate(connection, normalize_certificate_code(entered))
        connection.close()
    return render_template("verify_certificate.html", entered=entered, certificate=certificate)


# ---------- NGO: certificates issued to its volunteers ----------

@app.route("/ngo/certificates")
@login_required("ngo")
def ngo_certificates():
    ngo_id = session["user_id"]
    search = request.args.get("q", "").strip()

    sql = """
        SELECT VolunteerCertificates.*, Volunteers.full_name AS volunteer_name, Volunteers.volunteer_code
        FROM VolunteerCertificates
        JOIN Volunteers ON VolunteerCertificates.volunteer_id = Volunteers.volunteer_id
        WHERE VolunteerCertificates.ngo_id = ?
    """
    params = [ngo_id]
    if search != "":
        sql += (" AND (Volunteers.full_name LIKE ? OR Volunteers.volunteer_code LIKE ? "
                "OR VolunteerCertificates.certificate_code LIKE ? OR VolunteerCertificates.title LIKE ?)")
        like_text = "%" + search + "%"
        params.extend([like_text] * 4)
    sql += " ORDER BY VolunteerCertificates.issued_on DESC, VolunteerCertificates.certificate_id DESC"

    connection = get_db_connection()
    certificates = connection.execute(sql, params).fetchall()
    counts = connection.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(cert_type = 'Event'), 0) AS events, "
        "COALESCE(SUM(cert_type = 'Milestone'), 0) AS milestones "
        "FROM VolunteerCertificates WHERE ngo_id = ?", (ngo_id,)
    ).fetchone()
    connection.close()
    return render_template("ngo/certificates.html", certificates=certificates, counts=counts, search=search)


if __name__ == "__main__":
    # Normal start:  python app.py   (debug=True restarts the server automatically when you edit code)
    #
    # QR scanning with a PHONE camera: browsers only allow the camera on https:// pages (or localhost).
    # To open the site from a phone on the same Wi-Fi, start it like this instead:
    #     pip install cryptography          (one time)
    #     set NGO_HTTPS=1                   (Windows;  Mac/Linux: export NGO_HTTPS=1)
    #     set NGO_HOST=0.0.0.0              (lets other devices on the Wi-Fi connect)
    #     python app.py                     then open  https://<your-computer-IP>:5000  and accept the warning
    run_options = {}
    if os.environ.get("NGO_HTTPS") == "1":
        run_options["ssl_context"] = "adhoc"
    if os.environ.get("NGO_HOST"):
        run_options["host"] = os.environ["NGO_HOST"]
    app.run(debug=True, **run_options)
