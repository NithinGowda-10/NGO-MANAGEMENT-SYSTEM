"""
add_test_events.py - adds a few UPCOMING events (and 6 test volunteers) so you can try the
two-stage application system straight away.

Run once (stop the server first is not needed):   python add_test_events.py
It is safe to run again: events / volunteers that already exist are skipped.
Dates are always counted from TODAY, so the events are never in the past.

Test volunteers (password for all:  test123)
    test1@example.com ... test6@example.com
"""
from datetime import date, timedelta
from werkzeug.security import generate_password_hash
from database import get_db_connection, init_db, generate_volunteer_code

init_db()                                   # makes sure the two-stage columns exist
connection = get_db_connection()


def day(days_from_today):
    return (date.today() + timedelta(days=days_from_today)).isoformat()


# ---------- 6 test volunteers ----------
volunteer_ids = []
for number in range(1, 7):
    email = "test%d@example.com" % number
    row = connection.execute("SELECT volunteer_id FROM Volunteers WHERE email = ?", (email,)).fetchone()
    if row is None:
        connection.execute(
            "INSERT INTO Volunteers (full_name, email, password_hash, phone, city, volunteer_code, email_verified) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            ("Test Volunteer %d" % number, email, generate_password_hash("test123"),
             "98765432%02d" % number, "Bengaluru", generate_volunteer_code(connection))
        )
        row = connection.execute("SELECT volunteer_id FROM Volunteers WHERE email = ?", (email,)).fetchone()
    volunteer_ids.append(row["volunteer_id"])
v1, v2, v3, v4, v5, v6 = volunteer_ids


def ngo_id_of(email):
    row = connection.execute("SELECT ngo_id FROM NGOs WHERE email = ?", (email,)).fetchone()
    return row["ngo_id"] if row else None


def add_event(ngo_email, title, category, location, days, hours, required, description):
    """Insert the event (once) and return its id."""
    ngo_id = ngo_id_of(ngo_email)
    if ngo_id is None:
        print("  skipped (NGO %s not found): %s" % (ngo_email, title))
        return None
    row = connection.execute("SELECT event_id FROM Events WHERE ngo_id = ? AND title = ?", (ngo_id, title)).fetchone()
    if row is not None:
        print("  already exists:", title)
        return None
    connection.execute(
        "INSERT INTO Events (ngo_id, title, description, category, location, event_date, duration_hours, volunteers_required) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (ngo_id, title, description, category, location, day(days), hours, required)
    )
    event_id = connection.execute("SELECT last_insert_rowid()").fetchone()[0]
    print("  added:", title, "(needs %d)" % required)
    return event_id


def apply(event_id, volunteer_id, status, is_backup=0, extra=""):
    connection.execute(
        "INSERT OR IGNORE INTO Applications (volunteer_id, event_id, status, is_backup) VALUES (?, ?, ?, ?)",
        (volunteer_id, event_id, status, is_backup)
    )
    if extra:
        connection.execute(extra, (volunteer_id, event_id))


def open_backup(event_id):
    connection.execute("UPDATE Events SET backup_opened_on = CURRENT_TIMESTAMP WHERE event_id = ?", (event_id,))


print("Adding test events...")
NGO1 = "ngo@example.com"        # Green Earth Foundation (demo NGO login)
NGO2 = "hope@example.com"       # Hope Education Trust

# 1) EMPTY events: test the whole flow yourself from the beginning (main team of 2 -> backup list of 1)
add_event(NGO1, "Two-Stage Test A - Beach Clean-up", "Environment", "Marina Beach", 7, 4, 2,
          "Empty test event needing 2 volunteers (backup capacity 1). Apply with 3 volunteers and watch the backup stage open.")
add_event(NGO1, "Two-Stage Test B - Tree Planting", "Environment", "Cubbon Park", 9, 3, 3,
          "Empty test event needing 3 volunteers (backup capacity 2).")
add_event(NGO2, "Two-Stage Test C - Reading Camp", "Education", "Community Hall", 12, 5, 5,
          "Empty test event of the second NGO needing 5 volunteers (backup capacity 3).")

# 2) Main team COMPLETE, backup stage OPEN (1 pending + 1 approved backup waiting for a decision / replacement)
event_id = add_event(NGO1, "Two-Stage Test D - Food Drive (main team full)", "Food Drive", "City Shelter", 8, 4, 4,
                     "Main team of 4 is approved. Backup stage is open: one backup is pending, one backup is approved.")
if event_id:
    for volunteer in (v1, v2, v3, v4):
        apply(event_id, volunteer, "Approved")
    apply(event_id, v5, "Backup Pending", 1)
    apply(event_id, v6, "Backup Approved", 1)
    open_backup(event_id)

# 3) REPLACEMENT demo: one main volunteer already withdrew, an approved backup is ready to be promoted
event_id = add_event(NGO1, "Two-Stage Test E - Health Camp (replacement demo)", "Health", "Primary Health Centre", 10, 6, 4,
                     "A main volunteer has withdrawn. Open this event as the NGO and use 'Replace a Main Volunteer' to promote the approved backup.")
if event_id:
    for volunteer in (v1, v2, v3):
        apply(event_id, volunteer, "Approved")
    apply(event_id, v4, "Withdrawn", 0,
          "UPDATE Applications SET withdrawn_on = datetime('now'), withdraw_reason = 'Not well' "
          "WHERE volunteer_id = ? AND event_id = ?")
    apply(event_id, v5, "Backup Approved", 1)
    apply(event_id, v6, "Backup Pending", 1)
    open_backup(event_id)

connection.commit()
connection.close()
print("Done. Test volunteers: test1@example.com ... test6@example.com  (password: test123)")
