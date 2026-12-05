"""
database.py
-----------
This file handles everything related to the SQLite database.

1. get_db_connection()  -> opens a connection to the database
2. init_db()            -> creates our tables (only if they do not exist yet)

You can also run this file directly:   python database.py
That creates the database file (ngo.db) and prints the tables created.
"""

import sqlite3
import os
import secrets
from datetime import date, timedelta
from werkzeug.security import generate_password_hash

# Find the folder where this file is saved, and keep the database file there.
BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))
DATABASE_PATH = os.path.join(BASE_FOLDER, "ngo.db")


def get_db_connection():
    """Open a connection to the SQLite database and return it."""
    connection = sqlite3.connect(DATABASE_PATH)

    # This lets us read columns by name, e.g. row["email"] instead of row[2]
    connection.row_factory = sqlite3.Row

    # SQLite does not enforce foreign keys unless we switch this on.
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


def init_db():
    """Create all the tables. 'IF NOT EXISTS' means it is safe to run many times."""
    connection = get_db_connection()

    connection.executescript("""

    -- TABLE 1: Volunteers
    -- One row for every volunteer who registers.
    CREATE TABLE IF NOT EXISTS Volunteers (
        volunteer_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name      TEXT NOT NULL,
        email          TEXT NOT NULL UNIQUE,
        password_hash  TEXT NOT NULL,        -- we never store the real password
        phone          TEXT,
        city           TEXT,
        skills         TEXT,
        volunteer_code TEXT,                 -- unique Volunteer ID, e.g. VOL-7K3PQ2 (made at registration)
        created_at     TEXT DEFAULT CURRENT_TIMESTAMP
    );

    -- TABLE 2: NGOs
    -- One row for every NGO administrator account.
    CREATE TABLE IF NOT EXISTS NGOs (
        ngo_id         INTEGER PRIMARY KEY AUTOINCREMENT,
        ngo_name       TEXT NOT NULL,
        admin_name     TEXT NOT NULL,
        email          TEXT NOT NULL UNIQUE,
        password_hash  TEXT NOT NULL,
        phone          TEXT,
        city           TEXT,
        description    TEXT,
        registration_number  TEXT,            -- the NGO's official registration number
        certificate_file     TEXT,            -- uploaded registration certificate (file name)
        verification_status  TEXT NOT NULL DEFAULT 'Pending',   -- Pending / Verified / Rejected
        verification_note    TEXT,            -- the super admin's reason (shown to the NGO)
        verified_on          TEXT,            -- when the super admin took the decision
        photo_file           TEXT,            -- NGO photo / logo shown to donors and volunteers (file name)
        website_url          TEXT,            -- NGO website link shown to donors and volunteers
        created_at     TEXT DEFAULT CURRENT_TIMESTAMP
    );

    -- Super admin: the person who checks that an NGO is genuine before it can work on the site.
    CREATE TABLE IF NOT EXISTS SuperAdmins (
        admin_id       INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name      TEXT NOT NULL,
        email          TEXT NOT NULL UNIQUE,
        password_hash  TEXT NOT NULL,
        created_at     TEXT DEFAULT CURRENT_TIMESTAMP
    );

    -- TABLE 3: Events
    -- Every event belongs to ONE NGO (foreign key -> NGOs).
    CREATE TABLE IF NOT EXISTS Events (
        event_id             INTEGER PRIMARY KEY AUTOINCREMENT,
        ngo_id               INTEGER NOT NULL,
        title                TEXT NOT NULL,
        description          TEXT NOT NULL,
        category             TEXT,
        location             TEXT NOT NULL,
        event_date           TEXT NOT NULL,   -- stored as YYYY-MM-DD
        duration_hours       REAL NOT NULL DEFAULT 4,
        volunteers_required  INTEGER NOT NULL DEFAULT 1,
        created_at           TEXT DEFAULT CURRENT_TIMESTAMP,
        backup_opened_on     TEXT,            -- TWO-STAGE: when the backup stage opened (NULL = main stage still running)
        FOREIGN KEY (ngo_id) REFERENCES NGOs(ngo_id) ON DELETE CASCADE
    );

    -- TABLE 4: Applications
    -- A volunteer applies for an event. Links Volunteers and Events.
    -- UNIQUE(volunteer_id, event_id) stops the same volunteer applying twice.
    CREATE TABLE IF NOT EXISTS Applications (
        application_id  INTEGER PRIMARY KEY AUTOINCREMENT,
        volunteer_id    INTEGER NOT NULL,
        event_id        INTEGER NOT NULL,
        status          TEXT NOT NULL DEFAULT 'Pending'
                        CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Withdrawn',
                                          'Backup Pending', 'Backup Approved', 'Backup Rejected', 'Promoted')),
        applied_on      TEXT DEFAULT CURRENT_TIMESTAMP,
        withdrawn_on    TEXT,                 -- when an APPROVED volunteer pulled out
        withdraw_reason TEXT,                 -- optional reason given by the volunteer
        -- TWO-STAGE application columns
        is_backup       INTEGER NOT NULL DEFAULT 0,   -- 1 = applied in the BACKUP stage (kept even after promotion)
        reviewed_on     TEXT,                 -- when the NGO approved / rejected it
        promoted_on     TEXT,                 -- when a Backup Approved volunteer became a main volunteer
        replaces_application_id INTEGER,      -- the withdrawn main application this promoted backup replaced
        UNIQUE (volunteer_id, event_id),
        FOREIGN KEY (volunteer_id) REFERENCES Volunteers(volunteer_id) ON DELETE CASCADE,
        FOREIGN KEY (event_id)     REFERENCES Events(event_id)         ON DELETE CASCADE
    );

    -- TABLE 5: Attendance
    -- Attendance is recorded for an approved application when the NGO admin enters the
    -- volunteer's ID at the event ENTRY (check-in) and again at the EXIT (check-out).
    -- hours_worked is calculated from the two times.
    -- One application can have only one attendance record (UNIQUE).
    CREATE TABLE IF NOT EXISTS Attendance (
        attendance_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id  INTEGER NOT NULL UNIQUE,
        status          TEXT NOT NULL
                        CHECK (status IN ('Present', 'Absent')),
        hours_worked    REAL NOT NULL DEFAULT 0,
        check_in_time   TEXT,                 -- 'YYYY-MM-DD HH:MM:SS' (entry)
        check_out_time  TEXT,                 -- 'YYYY-MM-DD HH:MM:SS' (exit), empty while still inside
        marked_on       TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (application_id) REFERENCES Applications(application_id) ON DELETE CASCADE
    );

    -- TABLE 6: Donors  (added later for the Donor dashboard)
    -- One row for every donor who registers.
    CREATE TABLE IF NOT EXISTS Donors (
        donor_id       INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name      TEXT NOT NULL,
        email          TEXT NOT NULL UNIQUE,
        password_hash  TEXT NOT NULL,
        phone          TEXT,
        city           TEXT,
        created_at     TEXT DEFAULT CURRENT_TIMESTAMP
    );

    -- TABLE 7: Donations
    -- A donor gives money to ONE NGO. Links Donors and NGOs.
    -- (The payment is only recorded, no real money moves - this is a college project.)
    CREATE TABLE IF NOT EXISTS Donations (
        donation_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        donor_id      INTEGER NOT NULL,
        ngo_id        INTEGER NOT NULL,
        amount        REAL NOT NULL CHECK (amount > 0),
        message       TEXT,
        donated_on    TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (donor_id) REFERENCES Donors(donor_id) ON DELETE CASCADE,
        FOREIGN KEY (ngo_id)   REFERENCES NGOs(ngo_id)     ON DELETE CASCADE
    );

    -- TABLE 8: EmailCodes
    -- One-time 6-digit codes sent by email, for two purposes:
    --   purpose = 'verify' : confirm the email address after registration
    --   purpose = 'reset'  : reset a forgotten password
    -- We store only a HASH of the code (like a password), never the code itself.
    CREATE TABLE IF NOT EXISTS EmailCodes (
        code_id     INTEGER PRIMARY KEY AUTOINCREMENT,
        role        TEXT NOT NULL CHECK (role IN ('volunteer', 'ngo', 'donor')),
        user_id     INTEGER NOT NULL,
        purpose     TEXT NOT NULL CHECK (purpose IN ('verify', 'reset')),
        code_hash   TEXT NOT NULL,
        expires_at  TEXT NOT NULL,
        attempts    INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL
    );

    -- TABLE 9: VolunteerCertificates
    -- A certificate earned by a volunteer, based on their ACTIVITY and HOURS:
    --   cert_type = 'Event'     : one certificate per attended event (hours worked at that event)
    --   cert_type = 'Milestone' : hours milestone with ONE NGO (10 / 25 / 50 / 100 hours = Bronze / Silver / Gold / Platinum)
    -- title, event_date and hours are saved at the moment the certificate is issued, so the
    -- certificate never changes later. certificate_code is what anyone can use on the public
    -- "Verify a Certificate" page. UNIQUE constraints make double-issuing impossible.
    CREATE TABLE IF NOT EXISTS VolunteerCertificates (
        certificate_id    INTEGER PRIMARY KEY AUTOINCREMENT,
        certificate_code  TEXT NOT NULL UNIQUE,      -- e.g. CERT-7K3PQ2XM
        volunteer_id      INTEGER NOT NULL,
        ngo_id            INTEGER NOT NULL,          -- the NGO that issues (signs) it
        event_id          INTEGER,                   -- only for 'Event' certificates
        cert_type         TEXT NOT NULL CHECK (cert_type IN ('Event', 'Milestone')),
        milestone_hours   INTEGER,                   -- only for 'Milestone' (10, 25, 50, 100)
        tier              TEXT,                      -- only for 'Milestone' (Bronze, Silver, Gold, Platinum)
        title             TEXT NOT NULL,             -- event title, or e.g. 'Gold Volunteer'
        event_date        TEXT,                      -- date of the event (Event certificates)
        hours             REAL NOT NULL,             -- hours shown on the certificate
        issued_on         TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (volunteer_id, event_id),
        UNIQUE (volunteer_id, ngo_id, milestone_hours),
        FOREIGN KEY (volunteer_id) REFERENCES Volunteers(volunteer_id) ON DELETE CASCADE,
        FOREIGN KEY (ngo_id)       REFERENCES NGOs(ngo_id)             ON DELETE CASCADE,
        FOREIGN KEY (event_id)     REFERENCES Events(event_id)         ON DELETE SET NULL
    );

    -- TABLE 10: NGOPhotos
    -- The photo gallery of an NGO. One NGO can have many photos (see MAX_GALLERY_PHOTOS in app.py).
    -- Logged-in volunteers and donors can view them on the NGO's page.
    CREATE TABLE IF NOT EXISTS NGOPhotos (
        photo_id     INTEGER PRIMARY KEY AUTOINCREMENT,
        ngo_id       INTEGER NOT NULL,
        file_name    TEXT NOT NULL,           -- random file name inside uploads/ngo_photos
        caption      TEXT,
        uploaded_on  TEXT DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (ngo_id) REFERENCES NGOs(ngo_id) ON DELETE CASCADE
    );

    """)

    add_email_verified_columns(connection)
    add_volunteer_id_and_check_times(connection)
    add_ngo_verification_columns(connection)
    add_withdrawn_status(connection)
    add_backup_volunteer_stage(connection)
    add_ngo_photo_and_website_columns(connection)

    connection.commit()
    connection.close()


def add_email_verified_columns(connection):
    """
    Give Volunteers, NGOs and Donors an  email_verified  column (0 = not yet, 1 = verified).
    If your ngo.db was created before this feature, the column is added now and every
    EXISTING account is marked verified (they registered before verification existed),
    so nobody is locked out. New accounts start with 0 until they enter their code.
    """
    for table in ("Volunteers", "NGOs", "Donors"):
        columns = [row["name"] for row in connection.execute("PRAGMA table_info(" + table + ")").fetchall()]
        if "email_verified" not in columns:
            connection.execute(
                "ALTER TABLE " + table + " ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"
            )
            connection.execute("UPDATE " + table + " SET email_verified = 1")


def add_volunteer_id_and_check_times(connection):
    """
    Upgrade an OLD ngo.db to the Volunteer-ID attendance system (safe to run every time):
      * Volunteers gets a  volunteer_code  column and every volunteer without one is given an ID.
      * Attendance gets  check_in_time  and  check_out_time  columns.
    Existing attendance records are kept (their times stay empty).
    """
    volunteer_columns = [row["name"] for row in connection.execute("PRAGMA table_info(Volunteers)").fetchall()]
    if "volunteer_code" not in volunteer_columns:
        connection.execute("ALTER TABLE Volunteers ADD COLUMN volunteer_code TEXT")

    attendance_columns = [row["name"] for row in connection.execute("PRAGMA table_info(Attendance)").fetchall()]
    if "check_in_time" not in attendance_columns:
        connection.execute("ALTER TABLE Attendance ADD COLUMN check_in_time TEXT")
    if "check_out_time" not in attendance_columns:
        connection.execute("ALTER TABLE Attendance ADD COLUMN check_out_time TEXT")

    assign_missing_volunteer_codes(connection)

    # Two volunteers can never share an ID (NULLs are allowed, but we fill them all above).
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_volunteers_code ON Volunteers (volunteer_code)"
    )


def add_ngo_verification_columns(connection):
    """
    Upgrade an OLD ngo.db to the super-admin verification system (safe to run every time).
    NGOs that already exist are marked Verified, so nobody is locked out by the upgrade.
    Only NGOs that register AFTER the upgrade have to wait for the super admin.
    """
    columns = [row["name"] for row in connection.execute("PRAGMA table_info(NGOs)").fetchall()]
    first_time = "verification_status" not in columns

    if "registration_number" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN registration_number TEXT")
    if "certificate_file" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN certificate_file TEXT")
    if "verification_status" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'Pending'")
    if "verification_note" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN verification_note TEXT")
    if "verified_on" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN verified_on TEXT")

    if first_time:
        connection.execute(
            "UPDATE NGOs SET verification_status = 'Verified', "
            "verification_note = 'Existing NGO (verified automatically when the system was upgraded)', "
            "verified_on = CURRENT_TIMESTAMP"
        )


def add_ngo_photo_and_website_columns(connection):
    """
    Upgrade an OLD ngo.db so an NGO can show a photo and a website link (safe to run every time).
    Existing NGOs simply have both fields empty until they fill them in on their profile page.
    """
    columns = [row["name"] for row in connection.execute("PRAGMA table_info(NGOs)").fetchall()]
    if "photo_file" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN photo_file TEXT")
    if "website_url" not in columns:
        connection.execute("ALTER TABLE NGOs ADD COLUMN website_url TEXT")


def add_withdrawn_status(connection):
    """
    Upgrade an OLD ngo.db so an approved volunteer can withdraw from an event (safe to run every time).
    Applications.status may now also be 'Withdrawn', and two new columns record when / why.
    SQLite cannot change a CHECK rule in place, so an old table is rebuilt (the official
    "make a new table, copy, drop, rename" steps). All existing rows and IDs are kept.
    """
    sql_row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'Applications'"
    ).fetchone()
    if sql_row is None or "Withdrawn" in sql_row["sql"]:
        return

    connection.commit()                                   # PRAGMA below only works outside a transaction
    connection.execute("PRAGMA foreign_keys = OFF")       # so DROP does not cascade-delete Attendance
    connection.executescript("""
        BEGIN;
        CREATE TABLE Applications_new (
            application_id  INTEGER PRIMARY KEY AUTOINCREMENT,
            volunteer_id    INTEGER NOT NULL,
            event_id        INTEGER NOT NULL,
            status          TEXT NOT NULL DEFAULT 'Pending'
                            CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Withdrawn')),
            applied_on      TEXT DEFAULT CURRENT_TIMESTAMP,
            withdrawn_on    TEXT,
            withdraw_reason TEXT,
            UNIQUE (volunteer_id, event_id),
            FOREIGN KEY (volunteer_id) REFERENCES Volunteers(volunteer_id) ON DELETE CASCADE,
            FOREIGN KEY (event_id)     REFERENCES Events(event_id)         ON DELETE CASCADE
        );
        INSERT INTO Applications_new (application_id, volunteer_id, event_id, status, applied_on)
            SELECT application_id, volunteer_id, event_id, status, applied_on FROM Applications;
        DROP TABLE Applications;
        ALTER TABLE Applications_new RENAME TO Applications;
        COMMIT;
    """)
    connection.execute("PRAGMA foreign_keys = ON")


def add_backup_volunteer_stage(connection):
    """
    Upgrade an OLD ngo.db for the TWO-STAGE application system (safe to run every time).
      * Events.backup_opened_on   : when the backup stage opened (NULL = not opened yet)
      * Applications.status       : may now also be 'Backup Pending', 'Backup Approved',
                                    'Backup Rejected' and 'Promoted'
      * Applications.is_backup, reviewed_on, promoted_on, replaces_application_id : new columns
    SQLite cannot change a CHECK rule in place, so the Applications table is rebuilt with the
    official "make a new table, copy, drop, rename" steps. All rows, IDs and attendance are kept.
    """
    event_columns = [row["name"] for row in connection.execute("PRAGMA table_info(Events)").fetchall()]
    column_added = "backup_opened_on" not in event_columns
    if column_added:
        connection.execute("ALTER TABLE Events ADD COLUMN backup_opened_on TEXT")

    sql_row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'Applications'"
    ).fetchone()
    if sql_row is not None and "Backup Pending" not in sql_row["sql"]:
        connection.commit()                                   # PRAGMA below only works outside a transaction
        connection.execute("PRAGMA foreign_keys = OFF")       # so DROP does not cascade-delete Attendance
        connection.executescript("""
            BEGIN;
            CREATE TABLE Applications_new (
                application_id  INTEGER PRIMARY KEY AUTOINCREMENT,
                volunteer_id    INTEGER NOT NULL,
                event_id        INTEGER NOT NULL,
                status          TEXT NOT NULL DEFAULT 'Pending'
                                CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Withdrawn',
                                                  'Backup Pending', 'Backup Approved', 'Backup Rejected', 'Promoted')),
                applied_on      TEXT DEFAULT CURRENT_TIMESTAMP,
                withdrawn_on    TEXT,
                withdraw_reason TEXT,
                is_backup       INTEGER NOT NULL DEFAULT 0,
                reviewed_on     TEXT,
                promoted_on     TEXT,
                replaces_application_id INTEGER,
                UNIQUE (volunteer_id, event_id),
                FOREIGN KEY (volunteer_id) REFERENCES Volunteers(volunteer_id) ON DELETE CASCADE,
                FOREIGN KEY (event_id)     REFERENCES Events(event_id)         ON DELETE CASCADE
            );
            INSERT INTO Applications_new (application_id, volunteer_id, event_id, status, applied_on,
                                          withdrawn_on, withdraw_reason)
                SELECT application_id, volunteer_id, event_id, status, applied_on,
                       withdrawn_on, withdraw_reason FROM Applications;
            DROP TABLE Applications;
            ALTER TABLE Applications_new RENAME TO Applications;
            COMMIT;
        """)
        connection.execute("PRAGMA foreign_keys = ON")

    if column_added:
        # Events that were already full before this upgrade open their backup stage now.
        connection.execute(
            """
            UPDATE Events SET backup_opened_on = CURRENT_TIMESTAMP
            WHERE backup_opened_on IS NULL
              AND volunteers_required <= (SELECT COUNT(*) FROM Applications AS a
                                          WHERE a.event_id = Events.event_id
                                            AND a.status IN ('Approved', 'Promoted'))
            """
        )


def seed_super_admin():
    """
    Make sure one super admin exists.
    Default login:  admin@example.com / admin123   (change it from the Change Password page!)
    For a real site set the environment variables SUPER_ADMIN_EMAIL and SUPER_ADMIN_PASSWORD
    BEFORE the first start and they are used instead of the defaults.
    """
    connection = get_db_connection()
    if connection.execute("SELECT COUNT(*) FROM SuperAdmins").fetchone()[0] == 0:
        connection.execute(
            "INSERT INTO SuperAdmins (full_name, email, password_hash) VALUES (?, ?, ?)",
            ("Super Admin",
             os.environ.get("SUPER_ADMIN_EMAIL", "admin@example.com").strip().lower(),
             generate_password_hash(os.environ.get("SUPER_ADMIN_PASSWORD", "admin123")))
        )
        connection.commit()
    connection.close()


# Letters and digits that are easy to read aloud and type (no 0/O, 1/I/L confusion).
VOLUNTEER_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
VOLUNTEER_CODE_PREFIX = "VOL-"
VOLUNTEER_CODE_LENGTH = 6


def generate_volunteer_code(connection):
    """
    Make a NEW unique Volunteer ID such as  VOL-7K3PQ2.
    It is random (not 1, 2, 3...) so nobody can guess another volunteer's ID,
    and it is checked against the database so it can never repeat.
    """
    while True:
        random_part = "".join(secrets.choice(VOLUNTEER_CODE_ALPHABET) for _ in range(VOLUNTEER_CODE_LENGTH))
        code = VOLUNTEER_CODE_PREFIX + random_part
        taken = connection.execute(
            "SELECT 1 FROM Volunteers WHERE volunteer_code = ?", (code,)
        ).fetchone()
        if taken is None:
            return code


def assign_missing_volunteer_codes(connection):
    """Give an ID to every volunteer that does not have one yet (old accounts, demo volunteer)."""
    rows = connection.execute(
        "SELECT volunteer_id FROM Volunteers WHERE volunteer_code IS NULL OR volunteer_code = ''"
    ).fetchall()
    for row in rows:
        connection.execute(
            "UPDATE Volunteers SET volunteer_code = ? WHERE volunteer_id = ?",
            (generate_volunteer_code(connection), row["volunteer_id"])
        )


def normalize_volunteer_code(text):
    """
    Clean what the NGO admin typed:  ' vol-7k3pq2 ' -> 'VOL-7K3PQ2'.
    The admin may also type only the 6 characters ('7k3pq2') and the VOL- part is added.
    """
    text = (text or "").strip().upper().replace(" ", "")
    if text == "":
        return ""
    if not text.startswith(VOLUNTEER_CODE_PREFIX):
        if text.startswith("VOL") and len(text) == len(VOLUNTEER_CODE_PREFIX) + VOLUNTEER_CODE_LENGTH - 1:
            text = VOLUNTEER_CODE_PREFIX + text[3:]
        else:
            text = VOLUNTEER_CODE_PREFIX + text
    return text


# Certificate IDs look like  CERT-7K3PQ2XM  (same easy-to-read letters as Volunteer IDs).
CERTIFICATE_CODE_PREFIX = "CERT-"
CERTIFICATE_CODE_LENGTH = 8


def generate_certificate_code(connection):
    """Make a NEW unique, unguessable certificate ID such as  CERT-7K3PQ2XM."""
    while True:
        random_part = "".join(secrets.choice(VOLUNTEER_CODE_ALPHABET) for _ in range(CERTIFICATE_CODE_LENGTH))
        code = CERTIFICATE_CODE_PREFIX + random_part
        taken = connection.execute(
            "SELECT 1 FROM VolunteerCertificates WHERE certificate_code = ?", (code,)
        ).fetchone()
        if taken is None:
            return code


def normalize_certificate_code(text):
    """' cert-7k3pq2xm ' -> 'CERT-7K3PQ2XM'. The CERT- part is optional when someone types the ID."""
    text = (text or "").strip().upper().replace(" ", "")
    if text == "":
        return ""
    if not text.startswith(CERTIFICATE_CODE_PREFIX):
        text = CERTIFICATE_CODE_PREFIX + text
    return text


def seed_sample_data():
    """
    Add demo data (2 NGOs, 1 volunteer, 6 events) so the website is not empty.
    It runs only when the NGOs table is empty, so it never creates duplicates.

    Demo logins (used from Step 5):
        NGO Admin : ngo@example.com        password: ngo123
        NGO Admin : hope@example.com       password: hope123
        Volunteer : volunteer@example.com  password: vol123
    """
    connection = get_db_connection()

    already_has_data = connection.execute("SELECT COUNT(*) FROM NGOs").fetchone()[0]
    if already_has_data > 0:
        connection.close()
        return

    # generate_password_hash turns "ngo123" into a long scrambled text.
    # Even we cannot read the original password from it.
    connection.execute(
        "INSERT INTO NGOs (ngo_name, admin_name, email, password_hash, phone, city, description) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("Green Earth Foundation", "Anita Rao", "ngo@example.com",
         generate_password_hash("ngo123"), "9876500001", "Bengaluru",
         "We plant trees, clean lakes and spread environmental awareness.")
    )
    connection.execute(
        "INSERT INTO NGOs (ngo_name, admin_name, email, password_hash, phone, city, description) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("Hope Education Trust", "Ravi Kumar", "hope@example.com",
         generate_password_hash("hope123"), "9876500002", "Mysuru",
         "We provide free education and food support to underprivileged children.")
    )
    connection.execute(
        "INSERT INTO Volunteers (full_name, email, password_hash, phone, city, skills) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        ("Demo Volunteer", "volunteer@example.com", generate_password_hash("vol123"),
         "9876543210", "Bengaluru", "Teaching, First Aid")
    )

    # Dates are calculated from today so the events are always in the future.
    today = date.today()
    sample_events = [
        # ngo_id, title, description, category, location, days_from_today, hours, volunteers_required
        (1, "Lake Cleaning Drive",
         "Join us to clean the lake shore, collect plastic waste and sort it for recycling. Gloves and bags are provided.",
         "Environment", "Ulsoor Lake, Bengaluru", 7, 4, 25),
        (1, "Tree Plantation Day",
         "Plant 500 saplings with us and learn how to look after them. A great way to give back to nature.",
         "Environment", "Cubbon Park, Bengaluru", 14, 5, 40),
        (2, "Weekend Teaching Camp",
         "Teach basic maths and English to school children. No teaching experience needed, just patience and a smile.",
         "Education", "Government School, Mysuru", 10, 3, 15),
        (2, "Food Distribution Drive",
         "Help us pack and distribute meals to families in need. Volunteers will work in small teams.",
         "Food Drive", "Community Hall, Mysuru", 5, 4, 20),
        (1, "Free Health Check-up Camp",
         "Assist doctors with registration, queue management and guiding patients at our free health camp.",
         "Health", "Jayanagar, Bengaluru", 20, 6, 12),
        (2, "Library Setup for Children",
         "Help us arrange books, make reading corners and organise a story-telling session for kids.",
         "Community", "Village Library, Mysuru", 28, 5, 10),
    ]

    for ngo_id, title, description, category, location, days, hours, needed in sample_events:
        event_date = (today + timedelta(days=days)).isoformat()   # gives YYYY-MM-DD
        connection.execute(
            "INSERT INTO Events (ngo_id, title, description, category, location, "
            "event_date, duration_hours, volunteers_required) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ngo_id, title, description, category, location, event_date, hours, needed)
        )

    # The demo accounts are already verified (they have no real inbox to check).
    connection.execute("UPDATE NGOs SET email_verified = 1")
    connection.execute("UPDATE Volunteers SET email_verified = 1")
    # The demo NGOs are already verified by the (imaginary) super admin.
    connection.execute(
        "UPDATE NGOs SET verification_status = 'Verified', verified_on = CURRENT_TIMESTAMP, "
        "verification_note = 'Demo NGO', registration_number = 'DEMO-REG-' || ngo_id"
    )
    assign_missing_volunteer_codes(connection)
    connection.commit()
    connection.close()


def seed_donor_data():
    """
    Add one demo donor and a few sample donations.
    It runs only when the Donors table is empty AND the sample NGOs exist,
    so it also works on a database that was created before donors were added.

    Demo login:  Donor : donor@example.com   password: donor123
    """
    connection = get_db_connection()

    donors_exist = connection.execute("SELECT COUNT(*) FROM Donors").fetchone()[0]
    ngo_ids = [row["ngo_id"] for row in connection.execute(
        "SELECT ngo_id FROM NGOs WHERE email IN ('ngo@example.com', 'hope@example.com') ORDER BY ngo_id"
    ).fetchall()]

    if donors_exist > 0 or len(ngo_ids) < 2:
        connection.close()
        return

    cursor = connection.execute(
        "INSERT INTO Donors (full_name, email, password_hash, phone, city) VALUES (?, ?, ?, ?, ?)",
        ("Demo Donor", "donor@example.com", generate_password_hash("donor123"),
         "9876543211", "Bengaluru")
    )
    donor_id = cursor.lastrowid

    today = date.today()
    sample_donations = [
        # ngo_id, amount, message, days_ago
        (ngo_ids[0], 1000, "Happy to support the lake cleaning work.", 12),
        (ngo_ids[1], 2500, "For the children's education. Keep up the good work!", 6),
        (ngo_ids[0], 500, "", 2),
    ]
    for ngo_id, amount, message, days_ago in sample_donations:
        donated_on = (today - timedelta(days=days_ago)).isoformat() + " 10:00:00"
        connection.execute(
            "INSERT INTO Donations (donor_id, ngo_id, amount, message, donated_on) VALUES (?, ?, ?, ?, ?)",
            (donor_id, ngo_id, amount, message, donated_on)
        )

    # The demo accounts are already verified (they have no real inbox to check).
    connection.execute("UPDATE Donors SET email_verified = 1")
    connection.commit()
    connection.close()


# This block runs only when you type:  python database.py
if __name__ == "__main__":
    init_db()
    connection = get_db_connection()
    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    connection.close()
    print("Database created at:", DATABASE_PATH)
    print("Tables created:")
    for table in tables:
        print("  -", table["name"])
