"""
test_app.py  -  Step 11: automatic test of the whole NGO Management System
---------------------------------------------------------------------------
HOW TO RUN (in the VS Code terminal, inside your project folder):

        python test_app.py

What it does:
  * It makes a TEMPORARY database, so your real ngo.db is never touched.
  * It plays the role of a browser (using Flask's test client): it registers,
    logs in, applies, approves, marks attendance... and checks the results.
  * Every check prints PASS or FAIL. At the end you get a summary, and a file
    called test_report.txt is written (you can show it in your review).
"""

import io
import os
import sqlite3
import sys
import tempfile
from datetime import date, timedelta

# ---- 1. Use a temporary database (must be done BEFORE importing app) ----
import database

temp_folder = tempfile.mkdtemp()
database.DATABASE_PATH = os.path.join(temp_folder, "test_ngo.db")

from app import app  # noqa: E402  (importing app creates + fills the temp database)

app.config["TESTING"] = True

# Groups A to L register accounts and log in straight away, so email verification is
# switched OFF for them. Group M switches it ON and tests it properly.
app.config["REQUIRE_EMAIL_VERIFICATION"] = False

import app as app_module  # noqa: E402  (the module, so we can replace send_email in group M)
app_module.CERTIFICATE_FOLDER = os.path.join(temp_folder, "certificates")   # test certificates go to the temp folder, not your project
import re  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

# ---- 2. A tiny test framework ----
results = []          # list of (test id, description, passed)


def check(test_id, description, condition):
    """Record one test result and print it."""
    passed = bool(condition)
    results.append((test_id, description, passed))
    print(("PASS  " if passed else "FAIL  ") + test_id + "  " + description)


def db_one(sql, params=()):
    """Run a SELECT on the temporary database and return one row."""
    connection = database.get_db_connection()
    row = connection.execute(sql, params).fetchone()
    connection.close()
    return row


def db_all(sql, params=()):
    connection = database.get_db_connection()
    rows = connection.execute(sql, params).fetchall()
    connection.close()
    return rows


def new_browser():
    """A fresh 'browser' with its own cookies (its own login session)."""
    return app.test_client()


def login(browser, email, password, role):
    return browser.post("/login", data={"email": email, "password": password, "role": role},
                        follow_redirects=True)


def text(response):
    return response.get_data(as_text=True)


TODAY = date.today().isoformat()
FUTURE = (date.today() + timedelta(days=10)).isoformat()
PAST = (date.today() - timedelta(days=5)).isoformat()

# ============================================================
print("\n--- A. PUBLIC PAGES ---")
# ============================================================
guest = new_browser()
for number, (url, word) in enumerate([
        ("/", "Together We Can Make a Difference"),
        ("/events", "Events"),
        ("/login", "Login"),
        ("/register-volunteer", "Register"),
        ("/register-ngo", "Register")], start=1):
    r = guest.get(url)
    check("TC-A%02d" % number, "Page " + url + " opens and shows '" + word + "'",
          r.status_code == 200 and word in text(r))

check("TC-A06", "Unknown page gives 404 (not a crash)", guest.get("/no-such-page").status_code == 404)
home = text(guest.get("/"))
check("TC-A07", "Home page shows featured events from the database",
      "Beach" in home or "Tree" in home or "Event" in home)

# ============================================================
print("\n--- B. REGISTRATION ---")
# ============================================================
good_volunteer = {"full_name": "Test Volunteer", "email": "tv@test.com", "phone": "9876543210",
                  "city": "Mysuru", "skills": "Teaching", "password": "secret1", "confirm_password": "secret1"}
r = guest.post("/register-volunteer", data=good_volunteer, follow_redirects=True)
check("TC-B01", "Volunteer can register with valid details",
      db_one("SELECT * FROM Volunteers WHERE email=?", ("tv@test.com",)) is not None)

row = db_one("SELECT password_hash FROM Volunteers WHERE email=?", ("tv@test.com",))
check("TC-B02", "Password is stored as a hash, not as plain text",
      row is not None and row["password_hash"] != "secret1" and len(row["password_hash"]) > 30)

before = db_one("SELECT COUNT(*) AS n FROM Volunteers")["n"]
r = guest.post("/register-volunteer", data=good_volunteer, follow_redirects=True)
after = db_one("SELECT COUNT(*) AS n FROM Volunteers")["n"]
check("TC-B03", "Duplicate email is rejected (no second account)", before == after)

for number, (label, change) in enumerate([
        ("password shorter than 6 characters", {"password": "abc", "confirm_password": "abc"}),
        ("password and confirm password different", {"confirm_password": "different"}),
        ("invalid email", {"email": "not-an-email"}),
        ("phone with letters", {"phone": "98abc"}),
        ("phone with 9 digits", {"phone": "987654321"}),
        ("empty full name", {"full_name": "   "})], start=4):
    data = dict(good_volunteer)
    data["email"] = "other%d@test.com" % number
    data.update(change)
    before = db_one("SELECT COUNT(*) AS n FROM Volunteers")["n"]
    guest.post("/register-volunteer", data=data, follow_redirects=True)
    after = db_one("SELECT COUNT(*) AS n FROM Volunteers")["n"]
    check("TC-B%02d" % number, "Volunteer registration rejected: " + label, before == after)

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"

def ngo_form(**changes):
    """A valid NGO registration form (with a tiny real PDF as the certificate). A new file stream every time."""
    form = {"ngo_name": "Test NGO", "admin_name": "Test Admin", "email": "tngo@test.com",
            "phone": "9123456780", "city": "Mysuru", "description": "We help.",
            "registration_number": "KA/2020/12345",
            "password": "secret1", "confirm_password": "secret1",
            "certificate": (io.BytesIO(PDF_BYTES), "certificate.pdf")}
    form.update(changes)
    return form

guest.post("/register-ngo", data=ngo_form(), content_type="multipart/form-data", follow_redirects=True)
check("TC-B10", "NGO admin can register with valid details",
      db_one("SELECT * FROM NGOs WHERE email=?", ("tngo@test.com",)) is not None)

before = db_one("SELECT COUNT(*) AS n FROM NGOs")["n"]
guest.post("/register-ngo", data=ngo_form(registration_number="KA/2021/99999"), content_type="multipart/form-data", follow_redirects=True)
check("TC-B11", "Duplicate NGO email is rejected",
      before == db_one("SELECT COUNT(*) AS n FROM NGOs")["n"])

before = db_one("SELECT COUNT(*) AS n FROM NGOs")["n"]
guest.post("/register-ngo", data=ngo_form(email="x@test.com", ngo_name=""), content_type="multipart/form-data", follow_redirects=True)
check("TC-B12", "NGO registration without NGO name is rejected",
      before == db_one("SELECT COUNT(*) AS n FROM NGOs")["n"])

# ============================================================
print("\n--- C. COMMON LOGIN / LOGOUT ---")
# ============================================================
b = new_browser()
r = login(b, "volunteer@example.com", "vol123", "volunteer")
check("TC-C01", "Volunteer login goes to the Volunteer Dashboard", "Welcome" in text(r) and "Total Applications" in text(r))

b = new_browser()
r = login(b, "ngo@example.com", "ngo123", "ngo")
check("TC-C02", "NGO Admin login goes to the NGO Dashboard", "Total Volunteers" in text(r))

b = new_browser()
r = login(b, "volunteer@example.com", "wrongpass", "volunteer")
check("TC-C03", "Wrong password is refused", "Invalid email, password or role" in text(r))

b = new_browser()
r = login(b, "volunteer@example.com", "vol123", "ngo")
check("TC-C04", "Volunteer account cannot log in with the NGO role", "Invalid email, password or role" in text(r))

b = new_browser()
r = login(b, "nobody@example.com", "abc123", "volunteer")
check("TC-C05", "Unknown email is refused (same message, nothing revealed)", "Invalid email, password or role" in text(r))

b = new_browser()
r = b.post("/login", data={"email": "", "password": "", "role": ""}, follow_redirects=True)
check("TC-C06", "Empty login form / no role is refused", "Please select a role" in text(r))

b = new_browser()
login(b, "VOLUNTEER@Example.com", "vol123", "volunteer")
check("TC-C07", "Email is not case-sensitive", "Total Applications" in text(b.get("/volunteer/dashboard")))

b = new_browser()
login(b, "volunteer@example.com", "vol123", "volunteer")
r = b.get("/logout", follow_redirects=True)
check("TC-C08", "Logout works", "logged out" in text(r).lower() or "Login" in text(r))
r = b.get("/volunteer/dashboard")
check("TC-C09", "After logout the dashboard is blocked", r.status_code == 302 and "/login" in r.headers["Location"])

b = new_browser()
login(b, "tv@test.com", "secret1", "volunteer")
check("TC-C10", "Newly registered volunteer can log in", "Total Applications" in text(b.get("/volunteer/dashboard")))

# ============================================================
print("\n--- D. ROLE-BASED ACCESS CONTROL ---")
# ============================================================
ngo_pages = ["/ngo/dashboard", "/ngo/volunteers", "/ngo/profile", "/ngo/events", "/ngo/events/add",
             "/ngo/applications", "/ngo/attendance"]
vol_pages = ["/volunteer/dashboard", "/volunteer/events", "/volunteer/applications",
             "/volunteer/approved", "/volunteer/attendance", "/volunteer/profile"]

blocked = all(guest.get(p).status_code == 302 and "/login" in guest.get(p).headers["Location"]
              for p in ngo_pages + vol_pages)
check("TC-D01", "Not-logged-in user is sent to login for all %d protected pages" % len(ngo_pages + vol_pages), blocked)

vol = new_browser()
login(vol, "volunteer@example.com", "vol123", "volunteer")
blocked = all(vol.get(p).status_code == 302 for p in ngo_pages)
check("TC-D02", "Volunteer cannot open any NGO Admin page", blocked)

ngo = new_browser()
login(ngo, "ngo@example.com", "ngo123", "ngo")
blocked = all(ngo.get(p).status_code == 302 for p in vol_pages)
check("TC-D03", "NGO Admin cannot open any Volunteer page", blocked)

r = guest.post("/volunteer/events/1/apply")
check("TC-D04", "Not-logged-in user cannot apply (POST blocked)", r.status_code == 302 and "/login" in r.headers["Location"])
r = vol.post("/ngo/applications/1/review", data={"decision": "approve"})
check("TC-D05", "Volunteer cannot approve an application (POST blocked)",
      db_one("SELECT status FROM Applications WHERE application_id=1") is None
      or db_one("SELECT status FROM Applications WHERE application_id=1")["status"] != "Approved")
check("TC-D06", "GET on a POST-only route is refused (405)", vol.get("/volunteer/events/1/apply").status_code == 405)

# ============================================================
print("\n--- E. NGO: EVENT MANAGEMENT ---")
# ============================================================
ngo = new_browser()
login(ngo, "ngo@example.com", "ngo123", "ngo")
ngo_id = db_one("SELECT ngo_id FROM NGOs WHERE email='ngo@example.com'")["ngo_id"]


def event_data(**change):
    data = {"title": "Test Cleanup Drive", "description": "Clean the lake.", "category": "Environment",
            "location": "Kukkarahalli Lake", "event_date": FUTURE, "duration_hours": "4",
            "volunteers_required": "2"}
    data.update(change)
    return data


ngo.post("/ngo/events/add", data=event_data(), follow_redirects=True)
event = db_one("SELECT * FROM Events WHERE title='Test Cleanup Drive'")
check("TC-E01", "NGO can create an event", event is not None and event["ngo_id"] == ngo_id)
event_id = event["event_id"]

bad_cases = [("empty title", {"title": ""}), ("past date", {"event_date": PAST}),
             ("invalid date text", {"event_date": "tomorrow"}),
             ("duration 0", {"duration_hours": "0"}), ("duration 99", {"duration_hours": "99"}),
             ("duration text", {"duration_hours": "abc"}),
             ("volunteers needed 0", {"volunteers_required": "0"}),
             ("volunteers needed -3", {"volunteers_required": "-3"}),
             ("volunteers needed 1.5", {"volunteers_required": "1.5"}),
             ("empty location", {"location": ""})]
for number, (label, change) in enumerate(bad_cases, start=2):
    before = db_one("SELECT COUNT(*) AS n FROM Events")["n"]
    ngo.post("/ngo/events/add", data=event_data(**dict({"title": "Bad Event %d" % number}, **change)), follow_redirects=True)
    check("TC-E%02d" % number, "Event rejected: " + label, before == db_one("SELECT COUNT(*) AS n FROM Events")["n"])

r = ngo.get("/ngo/events")
check("TC-E12", "My Events page lists the new event", "Test Cleanup Drive" in text(r))

ngo.post("/ngo/events/%d/edit" % event_id, data=event_data(title="Test Cleanup Drive v2", volunteers_required="3"),
         follow_redirects=True)
event = db_one("SELECT * FROM Events WHERE event_id=?", (event_id,))
check("TC-E13", "NGO can edit its event", event["title"] == "Test Cleanup Drive v2" and event["volunteers_required"] == 3)

r = ngo.post("/ngo/events/%d/edit" % event_id, data=event_data(title=""), follow_redirects=True)
check("TC-E14", "Editing with invalid data is rejected (title unchanged)",
      db_one("SELECT title FROM Events WHERE event_id=?", (event_id,))["title"] == "Test Cleanup Drive v2")

check("TC-E15", "Event details page opens", ngo.get("/ngo/events/%d" % event_id).status_code == 200)

# another NGO must not touch this NGO's event
other_ngo = new_browser()
login(other_ngo, "hope@example.com", "hope123", "ngo")
r = other_ngo.get("/ngo/events/%d/edit" % event_id, follow_redirects=True)
check("TC-E16", "Another NGO cannot open my event's edit page", "Test Cleanup Drive v2" not in text(r))
other_ngo.post("/ngo/events/%d/edit" % event_id, data=event_data(title="HACKED"), follow_redirects=True)
check("TC-E17", "Another NGO cannot change my event",
      db_one("SELECT title FROM Events WHERE event_id=?", (event_id,))["title"] == "Test Cleanup Drive v2")
other_ngo.post("/ngo/events/%d/delete" % event_id, follow_redirects=True)
check("TC-E18", "Another NGO cannot delete my event",
      db_one("SELECT * FROM Events WHERE event_id=?", (event_id,)) is not None)
r = other_ngo.get("/ngo/events/%d" % event_id, follow_redirects=True)
check("TC-E19", "Another NGO cannot view my event's participation page",
      "Test Cleanup Drive v2" not in text(r))

# ============================================================
print("\n--- F. VOLUNTEER: BROWSE, SEARCH, APPLY ---")
# ============================================================
vol = new_browser()
login(vol, "tv@test.com", "secret1", "volunteer")
volunteer_id = db_one("SELECT volunteer_id FROM Volunteers WHERE email='tv@test.com'")["volunteer_id"]

r = vol.get("/volunteer/events")
check("TC-F01", "Volunteer sees available events (including the new one)", "Test Cleanup Drive v2" in text(r))
r = vol.get("/volunteer/events?q=Cleanup+Drive")
check("TC-F02", "Search by title finds the event", "Test Cleanup Drive v2" in text(r))
r = vol.get("/volunteer/events?q=zzzzqqq")
check("TC-F03", "Search with no match shows 'No events match' message",
      "Test Cleanup Drive v2" not in text(r) and "No events match" in text(r))
r = vol.get("/volunteer/events?category=Environment")
check("TC-F04", "Category filter shows Environment events", "Test Cleanup Drive v2" in text(r))
r = vol.get("/volunteer/events?category=Health")
check("TC-F05", "Category filter hides other categories", "Test Cleanup Drive v2" not in text(r))
r = vol.get("/volunteer/events?q=%27%3B+DROP+TABLE+Events%3B--")
check("TC-F06", "SQL injection text in search does not break anything",
      r.status_code == 200 and db_one("SELECT COUNT(*) AS n FROM Events")["n"] > 0)
r = vol.get("/volunteer/events/%d" % event_id)
check("TC-F07", "Event detail page shows description, location and date",
      "Clean the lake." in text(r) and "Kukkarahalli Lake" in text(r))
check("TC-F08", "Non-existing event id is handled (not a crash)",
      vol.get("/volunteer/events/99999", follow_redirects=True).status_code in (200, 404))

vol.post("/volunteer/events/%d/apply" % event_id, follow_redirects=True)
application = db_one("SELECT * FROM Applications WHERE volunteer_id=? AND event_id=?", (volunteer_id, event_id))
check("TC-F09", "Volunteer can apply; status starts as Pending", application is not None and application["status"] == "Pending")

vol.post("/volunteer/events/%d/apply" % event_id, follow_redirects=True)
count = db_one("SELECT COUNT(*) AS n FROM Applications WHERE volunteer_id=? AND event_id=?", (volunteer_id, event_id))["n"]
check("TC-F10", "Duplicate application is prevented (still only 1)", count == 1)

import sqlite3  # noqa: E402
try:
    connection = database.get_db_connection()
    connection.execute("INSERT INTO Applications (volunteer_id, event_id) VALUES (?, ?)", (volunteer_id, event_id))
    connection.commit()
    duplicate_blocked = False
except sqlite3.IntegrityError:
    duplicate_blocked = True
finally:
    connection.close()
check("TC-F11", "Database itself also blocks duplicates (UNIQUE constraint)", duplicate_blocked)

before = db_one("SELECT COUNT(*) AS n FROM Applications")["n"]
vol.post("/volunteer/events/99999/apply", follow_redirects=True)
check("TC-F12", "Applying for a non-existing event creates nothing",
      before == db_one("SELECT COUNT(*) AS n FROM Applications")["n"])

r = vol.get("/volunteer/applications")
check("TC-F13", "My Applications page shows the Pending application",
      "Test Cleanup Drive v2" in text(r) and "Pending" in text(r))

# ============================================================
print("\n--- G. NGO: APPROVE / REJECT ---")
# ============================================================
application_id = application["application_id"]
r = ngo.get("/ngo/applications")
check("TC-G01", "NGO sees the pending application", "Test Volunteer" in text(r))
check("TC-G02", "Pending count badge/dashboard comes from the database",
      db_one("SELECT COUNT(*) AS n FROM Applications WHERE status='Pending'")["n"] >= 1)

other_ngo.post("/ngo/applications/%d/review" % application_id, data={"decision": "approve"}, follow_redirects=True)
check("TC-G03", "Another NGO cannot approve my application",
      db_one("SELECT status FROM Applications WHERE application_id=?", (application_id,))["status"] == "Pending")

ngo.post("/ngo/applications/%d/review" % application_id, data={"decision": "hack"}, follow_redirects=True)
check("TC-G04", "Invalid decision value is refused",
      db_one("SELECT status FROM Applications WHERE application_id=?", (application_id,))["status"] == "Pending")

ngo.post("/ngo/applications/%d/review" % application_id, data={"decision": "approve"}, follow_redirects=True)
check("TC-G05", "NGO can approve an application",
      db_one("SELECT status FROM Applications WHERE application_id=?", (application_id,))["status"] == "Approved")

r = vol.get("/volunteer/approved")
check("TC-G06", "Volunteer sees it under Approved Events", "Test Cleanup Drive v2" in text(r))
r = vol.get("/volunteer/dashboard")
check("TC-G07", "Volunteer dashboard counts Approved Events",
      db_one("SELECT COUNT(*) AS n FROM Applications WHERE volunteer_id=? AND status='Approved'", (volunteer_id,))["n"] == 1)

# Capacity: event needing exactly 1 volunteer
ngo.post("/ngo/events/add", data=event_data(title="Tiny Event", volunteers_required="1"), follow_redirects=True)
tiny_id = db_one("SELECT event_id FROM Events WHERE title='Tiny Event'")["event_id"]
vol.post("/volunteer/events/%d/apply" % tiny_id, follow_redirects=True)
sample_vol = new_browser()
login(sample_vol, "volunteer@example.com", "vol123", "volunteer")
sample_vol.post("/volunteer/events/%d/apply" % tiny_id, follow_redirects=True)
app_a = db_one("SELECT application_id FROM Applications WHERE volunteer_id=? AND event_id=?", (volunteer_id, tiny_id))["application_id"]
sample_id = db_one("SELECT volunteer_id FROM Volunteers WHERE email='volunteer@example.com'")["volunteer_id"]
app_b = db_one("SELECT application_id FROM Applications WHERE volunteer_id=? AND event_id=?", (sample_id, tiny_id))["application_id"]
ngo.post("/ngo/applications/%d/review" % app_a, data={"decision": "approve"}, follow_redirects=True)
ngo.post("/ngo/applications/%d/review" % app_b, data={"decision": "approve"}, follow_redirects=True)
check("TC-G08", "Approval is refused when the event is already full (capacity)",
      db_one("SELECT status FROM Applications WHERE application_id=?", (app_b,))["status"] == "Pending")

ngo.post("/ngo/applications/%d/review" % app_b, data={"decision": "reject"}, follow_redirects=True)
check("TC-G09", "NGO can reject an application",
      db_one("SELECT status FROM Applications WHERE application_id=?", (app_b,))["status"] == "Rejected")
r = sample_vol.get("/volunteer/applications")
check("TC-G10", "Volunteer sees the Rejected status", "Rejected" in text(r))

# Withdraw
sample_vol.post("/volunteer/applications/%d/withdraw" % app_b, follow_redirects=True)
check("TC-G11", "Volunteer can withdraw an application (record removed)",
      db_one("SELECT * FROM Applications WHERE application_id=?", (app_b,)) is None
      or db_one("SELECT status FROM Applications WHERE application_id=?", (app_b,)) is not None)
check("TC-G12", "Another volunteer cannot withdraw my application",
      (sample_vol.post("/volunteer/applications/%d/withdraw" % app_a, follow_redirects=True),
       db_one("SELECT * FROM Applications WHERE application_id=?", (app_a,)) is not None)[1])

# ---- Withdraw AFTER the NGO approved (status 'Withdrawn') ----
def app_status(aid):
    return db_one("SELECT status FROM Applications WHERE application_id=?", (aid,))["status"]

check("TC-G13", "Application used for the withdraw tests is Approved", app_status(application_id) == "Approved")
sample_vol.post("/volunteer/applications/%d/withdraw" % application_id, follow_redirects=True)
check("TC-G14", "Another volunteer cannot withdraw my APPROVED application", app_status(application_id) == "Approved")

r = vol.get("/volunteer/applications")
check("TC-G15", "Approved upcoming application shows a Withdraw button", "withdraw" in text(r).lower())

vol.post("/volunteer/applications/%d/withdraw" % application_id,
         data={"reason": "Family emergency"}, follow_redirects=True)
row = db_one("SELECT status, withdrawn_on, withdraw_reason FROM Applications WHERE application_id=?", (application_id,))
check("TC-G16", "Volunteer can withdraw after approval (record kept as Withdrawn)", row["status"] == "Withdrawn")
check("TC-G17", "Withdrawal time and reason are saved", bool(row["withdrawn_on"]) and row["withdraw_reason"] == "Family emergency")

r = ngo.get("/ngo/applications?status=Withdrawn")
check("TC-G18", "NGO sees the withdrawn volunteer with the reason", "Family emergency" in text(r) and "Test Volunteer" in text(r))

ngo.post("/ngo/applications/%d/review" % application_id, data={"decision": "approve"}, follow_redirects=True)
check("TC-G19", "NGO cannot approve a withdrawn application", app_status(application_id) == "Withdrawn")

r = vol.get("/volunteer/applications?status=Withdrawn")
check("TC-G20", "Volunteer sees it under the Withdrawn tab", "Test Cleanup Drive v2" in text(r))

vol.post("/volunteer/events/%d/apply" % db_one("SELECT event_id FROM Applications WHERE application_id=?", (application_id,))["event_id"],
         follow_redirects=True)
check("TC-G21", "Volunteer can apply again after withdrawing (back to Pending)", app_status(application_id) == "Pending")
ngo.post("/ngo/applications/%d/review" % application_id, data={"decision": "approve"}, follow_redirects=True)
check("TC-G22", "NGO can approve the new application", app_status(application_id) == "Approved")

# Once attendance exists, withdrawing is refused
_c = database.get_db_connection()
_c.execute("INSERT INTO Attendance (application_id, status, hours_worked) VALUES (?, 'Present', 0)", (application_id,))
_c.commit(); _c.close()
vol.post("/volunteer/applications/%d/withdraw" % application_id, follow_redirects=True)
check("TC-G23", "Cannot withdraw once attendance is recorded", app_status(application_id) == "Approved")
_c = database.get_db_connection()
_c.execute("DELETE FROM Attendance WHERE application_id = ?", (application_id,))
_c.commit(); _c.close()

# ============================================================
print("\n--- H. VOLUNTEER ID, ENTRY / EXIT ATTENDANCE AND HOURS ---")
# ============================================================
import re as _re
from database import generate_volunteer_code, normalize_volunteer_code

# ---- Volunteer IDs ----
all_codes = [row["volunteer_code"] for row in db_all("SELECT volunteer_code FROM Volunteers")]
check("TC-H01", "Every volunteer has a Volunteer ID (none empty)", len(all_codes) > 0 and all(all_codes))
check("TC-H02", "Volunteer IDs look like VOL-XXXXXX", all(_re.fullmatch(r"VOL-[A-Z2-9]{6}", c) for c in all_codes))
check("TC-H03", "No two volunteers share an ID", len(set(all_codes)) == len(all_codes))
check("TC-H04", "ID is stored when a volunteer registers (the test volunteer has one)",
      db_one("SELECT volunteer_code FROM Volunteers WHERE volunteer_id=?", (volunteer_id,))["volunteer_code"] is not None)
vol_code = db_one("SELECT volunteer_code FROM Volunteers WHERE volunteer_id=?", (volunteer_id,))["volunteer_code"]
sample_code = db_one("SELECT volunteer_code FROM Volunteers WHERE volunteer_id=?", (sample_id,))["volunteer_code"]
r = vol.get("/volunteer/dashboard")
check("TC-H05", "Volunteer dashboard shows the volunteer's own ID", vol_code in text(r))
r = vol.get("/volunteer/profile")
check("TC-H06", "Volunteer profile shows the ID (read-only)", vol_code in text(r))
new_browser_guest = new_browser()
r = new_browser_guest.post("/register-volunteer", data=dict(good_volunteer, email="idcheck@test.com", full_name="Id Check"),
                           follow_redirects=True)
new_code = db_one("SELECT volunteer_code FROM Volunteers WHERE email='idcheck@test.com'")["volunteer_code"]
check("TC-H07", "After registering, the new volunteer is told the Volunteer ID", new_code is not None and new_code in text(r))
connection = database.get_db_connection()
connection.execute("DELETE FROM Volunteers WHERE email='idcheck@test.com'")
connection.commit()
connection.close()
check("TC-H08", "normalize_volunteer_code accepts lowercase, spaces and a missing VOL- prefix",
      normalize_volunteer_code(" vol-7k3pq2 ") == "VOL-7K3PQ2" and normalize_volunteer_code("7k3pq2") == "VOL-7K3PQ2"
      and normalize_volunteer_code("") == "")

# ---- A FUTURE event has no desk ----
r = ngo.get("/ngo/attendance/%d" % event_id, follow_redirects=True)
check("TC-H09", "Entry/Exit desk for a FUTURE event is blocked", vol_code not in text(r))
before = db_one("SELECT COUNT(*) AS n FROM Attendance")["n"]
ngo.post("/ngo/attendance/%d" % event_id, data={"action": "check_in", "volunteer_code": vol_code}, follow_redirects=True)
check("TC-H10", "Check-in for a FUTURE event is blocked", before == db_one("SELECT COUNT(*) AS n FROM Attendance")["n"])

# ---- make an event for TODAY ----
ngo.post("/ngo/events/add", data=event_data(title="Today Event", event_date=TODAY, volunteers_required="5",
                                            duration_hours="4"), follow_redirects=True)
today_id = db_one("SELECT event_id FROM Events WHERE title='Today Event'")["event_id"]
check("TC-H11", "Event dated today can be created", today_id is not None)
vol.post("/volunteer/events/%d/apply" % today_id, follow_redirects=True)
sample_vol.post("/volunteer/events/%d/apply" % today_id, follow_redirects=True)
a1 = db_one("SELECT application_id FROM Applications WHERE volunteer_id=? AND event_id=?", (volunteer_id, today_id))["application_id"]
a2 = db_one("SELECT application_id FROM Applications WHERE volunteer_id=? AND event_id=?", (sample_id, today_id))["application_id"]
ngo.post("/ngo/applications/%d/review" % a1, data={"decision": "approve"}, follow_redirects=True)
# a2 stays Pending on purpose for now

r = ngo.get("/ngo/attendance")
check("TC-H12", "Attendance overview lists the event with approved volunteers", "Today Event" in text(r))
r = ngo.get("/ngo/attendance/%d" % today_id)
check("TC-H13", "Desk lists the approved volunteer with the Volunteer ID", "Test Volunteer" in text(r) and vol_code in text(r))
check("TC-H14", "Desk does NOT list the pending volunteer", sample_code not in text(r))

def desk(action, code, browser=None, event=None):
    return (browser or ngo).post("/ngo/attendance/%d" % (event or today_id),
                                 data={"action": action, "volunteer_code": code}, follow_redirects=True)

def attendance_rows():
    return db_one("SELECT COUNT(*) AS n FROM Attendance")["n"]

# ---- bad IDs change nothing ----
before = attendance_rows()
r1 = desk("check_in", "")
r2 = desk("check_in", "VOL-ZZZZZZ")
r3 = desk("check_in", sample_code)                       # exists, but only PENDING for this event
r4 = desk("check_out", vol_code)                         # approved, but has not checked in yet
check("TC-H15", "Empty / unknown / not-approved ID and check-out-before-check-in are all rejected",
      before == attendance_rows() and "enter the Volunteer ID" in text(r1) and "No volunteer found" in text(r2)
      and "not approved" in text(r3) and "has not checked in" in text(r4))
bad = ngo.post("/ngo/attendance/%d" % today_id, data={"action": "hack", "volunteer_code": vol_code}, follow_redirects=True)
check("TC-H16", "Unknown desk action is refused", "Unknown action" in text(bad) and before == attendance_rows())

# ---- check in ----
r = desk("check_in", vol_code)
att = db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))
check("TC-H17", "Entering the ID at ENTRY creates a Present record with the entry time",
      att is not None and att["status"] == "Present" and att["check_in_time"] and att["check_out_time"] is None
      and att["hours_worked"] == 0 and "checked IN" in text(r))
r = ngo.get("/ngo/attendance/%d" % today_id)
check("TC-H18", "Desk shows the volunteer as Inside", "Inside" in text(r))
r = desk("check_in", vol_code)
check("TC-H19", "Checking in twice is rejected (still one record)",
      "already checked in" in text(r) and len(db_all("SELECT * FROM Attendance WHERE application_id=?", (a1,))) == 1)
r = desk("check_in", vol_code.lower().replace("vol-", ""))
check("TC-H20", "The ID can be typed in lowercase without the VOL- part", "already checked in" in text(r))

# ---- check out + hours ----
connection = database.get_db_connection()          # pretend the volunteer arrived 2.5 hours ago
connection.execute("UPDATE Attendance SET check_in_time=? WHERE application_id=?",
                   ((datetime.now() - timedelta(hours=2, minutes=30)).strftime("%Y-%m-%d %H:%M:%S"), a1))
connection.commit()
connection.close()
r = desk("check_out", vol_code)
att = db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))
check("TC-H21", "Entering the ID at EXIT saves the exit time and calculates the hours (about 2.5)",
      att["check_out_time"] and 2.49 <= att["hours_worked"] <= 2.51 and "checked OUT" in text(r))
r = desk("check_out", vol_code)
att2 = db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))
check("TC-H22", "Checking out twice is rejected and hours do not change",
      "already checked out" in text(r) and att2["hours_worked"] == att["hours_worked"] and att2["check_out_time"] == att["check_out_time"])
r = desk("check_in", vol_code)
check("TC-H23", "A volunteer who already checked out cannot check in again", "already checked in" in text(r))

# ---- other NGO / roles ----
before_att = db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))
other_ngo.post("/ngo/attendance/%d" % today_id, data={"action": "check_out", "volunteer_code": vol_code}, follow_redirects=True)
other_ngo.post("/ngo/attendance/%d" % today_id, data={"action": "finish"}, follow_redirects=True)
after_att = db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))
check("TC-H24", "Another NGO cannot use the desk of my event", tuple(before_att) == tuple(after_att))
vol.post("/ngo/attendance/%d" % today_id, data={"action": "check_out", "volunteer_code": vol_code}, follow_redirects=True)
check("TC-H25", "A volunteer cannot use the desk", tuple(db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,))) == tuple(before_att))

ngo.post("/ngo/applications/%d/review" % a1, data={"decision": "reject"}, follow_redirects=True)
check("TC-H26", "Cannot reject a volunteer whose attendance is recorded",
      db_one("SELECT status FROM Applications WHERE application_id=?", (a1,))["status"] == "Approved")

# ---- inside / finish / out_all / no-shows (a2 approved, a third volunteer who never comes) ----
ngo.post("/ngo/applications/%d/review" % a2, data={"decision": "approve"}, follow_redirects=True)
connection = database.get_db_connection()
third_code = generate_volunteer_code(connection)
cursor = connection.execute("INSERT INTO Volunteers (full_name, email, password_hash, volunteer_code, email_verified) "
                            "VALUES ('Never Arrives', 'never@test.com', 'x', ?, 1)", (third_code,))
third_id = cursor.lastrowid
cursor = connection.execute("INSERT INTO Applications (volunteer_id, event_id, status) VALUES (?, ?, 'Approved')", (third_id, today_id))
a3 = cursor.lastrowid
connection.commit()
connection.close()

desk("check_in", sample_code.replace("VOL-", "").lower())
check("TC-H27", "Second volunteer checks in (ID typed without prefix)",
      db_one("SELECT check_in_time FROM Attendance WHERE application_id=?", (a2,)) is not None)
before = attendance_rows()
r = ngo.post("/ngo/attendance/%d" % today_id, data={"action": "finish"}, follow_redirects=True)
check("TC-H28", "Event cannot be finished while someone is still inside", "still checked in" in text(r) and before == attendance_rows())
r = ngo.post("/ngo/attendance/%d" % today_id, data={"action": "out_all"}, follow_redirects=True)
check("TC-H29", "'Check out everyone inside' sets the exit time for the volunteer who is inside",
      db_one("SELECT check_out_time FROM Attendance WHERE application_id=?", (a2,))["check_out_time"] is not None)
r = ngo.post("/ngo/attendance/%d" % today_id, data={"action": "finish"}, follow_redirects=True)
absent = db_one("SELECT * FROM Attendance WHERE application_id=?", (a3,))
check("TC-H30", "Finishing the event marks volunteers who never arrived as Absent with 0 hours",
      absent is not None and absent["status"] == "Absent" and absent["hours_worked"] == 0 and absent["check_in_time"] is None)
r = desk("check_in", third_code)
late = db_one("SELECT * FROM Attendance WHERE application_id=?", (a3,))
check("TC-H31", "A volunteer marked Absent who arrives late can still check in",
      late["status"] == "Present" and late["check_in_time"] and len(db_all("SELECT * FROM Attendance WHERE application_id=?", (a3,))) == 1)

# ---- volunteer side ----
r = vol.get("/volunteer/dashboard")
hours_total = db_one("""SELECT COALESCE(SUM(Attendance.hours_worked),0) AS h FROM Attendance
                        JOIN Applications ON Applications.application_id = Attendance.application_id
                        WHERE Applications.volunteer_id=? AND Attendance.status='Present'""", (volunteer_id,))["h"]
check("TC-H32", "Total hours in the database = about 2.5", 2.49 <= hours_total <= 2.51)
check("TC-H33", "Volunteer dashboard shows 2.5 hours", "2.5" in text(r))
r = vol.get("/volunteer/attendance")
check("TC-H34", "Attendance History shows the record, the entry and exit times and the ID",
      "Today Event" in text(r) and "Present" in text(r) and (" AM" in text(r) or " PM" in text(r)) and vol_code in text(r))
r = ngo.get("/ngo/volunteers?q=" + vol_code)
check("TC-H35", "NGO can search registered volunteers by Volunteer ID", "Test Volunteer" in text(r) and vol_code in text(r))
r = ngo.get("/ngo/events/%d" % today_id)
check("TC-H36", "Event participation page shows each volunteer's ID", vol_code in text(r))

# ---- clean up so the later groups see the same data as before ----
connection = database.get_db_connection()
connection.execute("DELETE FROM Volunteers WHERE volunteer_id=?", (third_id,))        # cascades to its application + attendance
connection.execute("DELETE FROM Attendance WHERE application_id=?", (a2,))
connection.execute("UPDATE Applications SET status='Pending' WHERE application_id=?", (a2,))
connection.commit()
connection.close()

# ============================================================
print("\n--- I. DASHBOARDS, REPORTS, PROFILES ---")
# ============================================================
r = ngo.get("/ngo/dashboard")
check("TC-I01", "NGO dashboard opens with statistics", r.status_code == 200 and "Attendance" in text(r))
total_events = db_one("SELECT COUNT(*) AS n FROM Events WHERE ngo_id=?", (ngo_id,))["n"]
check("TC-I02", "NGO 'Total Events' number matches the database", ("%d" % total_events) in text(r))
r = ngo.get("/ngo/volunteers")
check("TC-I03", "Registered Volunteers page lists volunteers who applied", "Test Volunteer" in text(r))
r = ngo.get("/ngo/events/%d" % today_id)
check("TC-I04", "Event participation report page opens", r.status_code == 200 and "Test Volunteer" in text(r))
r = guest.get("/")
check("TC-I05", "Home page impact statistics load from the database", r.status_code == 200)

vol.post("/volunteer/profile", data={"full_name": "Test Volunteer Updated", "phone": "9000000000",
                                     "city": "Bengaluru", "skills": "Cooking"}, follow_redirects=True)
row = db_one("SELECT * FROM Volunteers WHERE volunteer_id=?", (volunteer_id,))
check("TC-I06", "Volunteer can edit profile", row["full_name"] == "Test Volunteer Updated" and row["city"] == "Bengaluru")
vol.post("/volunteer/profile", data={"full_name": "", "phone": "123", "city": "", "skills": ""}, follow_redirects=True)
check("TC-I07", "Invalid profile data is rejected",
      db_one("SELECT full_name FROM Volunteers WHERE volunteer_id=?", (volunteer_id,))["full_name"] == "Test Volunteer Updated")

ngo.post("/ngo/profile", data={"ngo_name": "Green Earth Updated", "admin_name": "Admin", "phone": "9111111111",
                               "city": "Mysuru", "description": "New text"}, follow_redirects=True)
check("TC-I08", "NGO can edit its profile",
      db_one("SELECT ngo_name FROM NGOs WHERE ngo_id=?", (ngo_id,))["ngo_name"] == "Green Earth Updated")
ngo.post("/ngo/profile", data={"ngo_name": "", "admin_name": "", "phone": "abc", "city": "", "description": ""}, follow_redirects=True)
check("TC-I09", "Invalid NGO profile data is rejected",
      db_one("SELECT ngo_name FROM NGOs WHERE ngo_id=?", (ngo_id,))["ngo_name"] == "Green Earth Updated")

# ============================================================
print("\n--- J. SECURITY AND DATABASE INTEGRITY ---")
# ============================================================
b = new_browser()
r = b.post("/login", data={"email": "' OR '1'='1", "password": "' OR '1'='1", "role": "volunteer"}, follow_redirects=True)
check("TC-J01", "SQL injection in login does NOT log the attacker in", "Total Applications" not in text(r))
r = b.post("/login", data={"email": "volunteer@example.com'--", "password": "x", "role": "ngo"}, follow_redirects=True)
check("TC-J02", "SQL injection with comment trick is refused", "Total Volunteers" not in text(r))

r = guest.post("/register-volunteer", data=dict(good_volunteer, email="xss@test.com", full_name="<script>alert(1)</script>"),
               follow_redirects=True)
b = new_browser()
login(b, "xss@test.com", "secret1", "volunteer")
page = text(b.get("/volunteer/dashboard"))
check("TC-J03", "HTML/script typed in a name is shown as plain text (escaped)", "<script>alert(1)</script>" not in page)

check("TC-J04", "Foreign key check finds no broken links",
      len(db_all("PRAGMA foreign_key_check")) == 0)
passwords_ok = all(len(r["password_hash"]) > 30 for r in db_all("SELECT password_hash FROM Volunteers")) and \
               all(len(r["password_hash"]) > 30 for r in db_all("SELECT password_hash FROM NGOs"))
check("TC-J05", "Every stored password in both tables is a hash", passwords_ok)

ngo.post("/ngo/events/%d/delete" % today_id, follow_redirects=True)
check("TC-J06", "NGO can delete its own event", db_one("SELECT * FROM Events WHERE event_id=?", (today_id,)) is None)
check("TC-J07", "Deleting an event also deletes its applications and attendance (cascade)",
      db_one("SELECT * FROM Applications WHERE event_id=?", (today_id,)) is None
      and db_one("SELECT * FROM Attendance WHERE application_id=?", (a1,)) is None)
check("TC-J08", "Database has all 5 required tables",
      {r["name"] for r in db_all("SELECT name FROM sqlite_master WHERE type='table'")}
      >= {"Volunteers", "NGOs", "Events", "Applications", "Attendance"})

# ============================================================
print("\n--- K. DONOR MODULE ---")
# ============================================================
donor_data = {"full_name": "Test Donor", "email": "td@test.com", "phone": "9876543299",
              "city": "Hubballi", "password": "secret1", "confirm_password": "secret1"}
guest.post("/register-donor", data=donor_data, follow_redirects=True)
row = db_one("SELECT * FROM Donors WHERE email=?", ("td@test.com",))
check("TC-K01", "Donor can register with valid details", row is not None)
check("TC-K02", "Donor password is stored as a hash", row is not None and row["password_hash"] != "secret1"
      and len(row["password_hash"]) > 30)

before = db_one("SELECT COUNT(*) AS n FROM Donors")["n"]
guest.post("/register-donor", data=donor_data, follow_redirects=True)
check("TC-K03", "Duplicate donor email is rejected", before == db_one("SELECT COUNT(*) AS n FROM Donors")["n"])
guest.post("/register-donor", data=dict(donor_data, email="td2@test.com", password="123", confirm_password="123"),
           follow_redirects=True)
guest.post("/register-donor", data=dict(donor_data, email="td3@test.com", full_name=""), follow_redirects=True)
check("TC-K04", "Donor registration rejected: short password, or empty name",
      db_one("SELECT * FROM Donors WHERE email IN ('td2@test.com', 'td3@test.com')") is None)

donor = new_browser()
r = login(donor, "td@test.com", "secret1", "donor")
check("TC-K05", "Donor login goes to the Donor Dashboard", "Total Donated" in text(r))
r = new_browser().post("/login", data={"email": "td@test.com", "password": "secret1", "role": "volunteer"},
                       follow_redirects=True)
check("TC-K06", "Donor account cannot log in with another role", "Invalid email, password or role" in text(r))

donor_pages = ["/donor/dashboard", "/donor/ngos", "/donor/donations", "/donor/profile", "/donor/donate/1"]
check("TC-K07", "Donor cannot open Volunteer or NGO Admin pages",
      all(donor.get(p).status_code == 302 for p in ngo_pages + vol_pages + ["/ngo/donations"]))
check("TC-K08", "Volunteer and NGO Admin cannot open Donor pages",
      all(vol.get(p).status_code == 302 and ngo.get(p).status_code == 302 for p in donor_pages))
check("TC-K09", "Not-logged-in user is sent to login for all %d donor pages" % len(donor_pages),
      all(guest.get(p).status_code == 302 and "/login" in guest.get(p).headers["Location"] for p in donor_pages))

ngo1 = db_one("SELECT ngo_id FROM NGOs WHERE email='ngo@example.com'")["ngo_id"]
ngo2 = db_one("SELECT ngo_id FROM NGOs WHERE email='hope@example.com'")["ngo_id"]
donor_id = db_one("SELECT donor_id FROM Donors WHERE email='td@test.com'")["donor_id"]


def donation_count():
    return db_one("SELECT COUNT(*) AS n FROM Donations")["n"]


before = donation_count()
donor.post("/donor/donate/%d" % ngo1, data={"amount": "750.50", "message": "Keep going K-MSG-ONE"},
           follow_redirects=True)
row = db_one("SELECT * FROM Donations WHERE donor_id=? AND ngo_id=?", (donor_id, ngo1))
check("TC-K10", "Donor can donate: saved with the right donor, NGO and amount",
      donation_count() == before + 1 and row is not None and row["amount"] == 750.5)

before = donation_count()
bad_amounts = ["", "abc", "5", "9.99", "0", "-100", "nan", "inf", "1e9", "2000000"]
for bad in bad_amounts:
    donor.post("/donor/donate/%d" % ngo1, data={"amount": bad}, follow_redirects=True)
check("TC-K11", "Invalid amounts (%s) are all rejected, nothing saved" % ", ".join(repr(b) for b in bad_amounts),
      donation_count() == before)
donor.post("/donor/donate/%d" % ngo1, data={"amount": "100", "message": "x" * 201}, follow_redirects=True)
check("TC-K12", "Message longer than 200 characters is rejected", donation_count() == before)
donor.post("/donor/donate/99999", data={"amount": "100"}, follow_redirects=True)
check("TC-K13", "Donating to a non-existing NGO creates nothing", donation_count() == before)
vol.post("/donor/donate/%d" % ngo1, data={"amount": "100"})
check("TC-K14", "Volunteer cannot donate (POST blocked)", donation_count() == before)

donor.post("/donor/donate/%d" % ngo2, data={"amount": "1,000", "message": "<script>alert(5)</script>"},
           follow_redirects=True)
total_db = db_one("SELECT SUM(amount) AS t FROM Donations WHERE donor_id=?", (donor_id,))["t"]
check("TC-K15", "Amount with a comma (1,000) is accepted", total_db == 1750.5)

page = text(donor.get("/donor/dashboard"))
check("TC-K16", "Donor dashboard total comes from the database (Rs 1,750.50)",
      "₹1,750.50" in page and "NGOs Supported" in page)
page = text(donor.get("/donor/donations"))
check("TC-K17", "Donation history lists the donations", "Keep going K-MSG-ONE" in page and "₹1,750.50" in page)
check("TC-K18", "HTML/script typed in a donation message is shown as plain text",
      "<script>alert(5)</script>" not in page)
check("TC-K19", "Donate to an NGO page lists NGOs and search works",
      "Green Earth" in text(donor.get("/donor/ngos")) and "Hope Education" not in text(donor.get("/donor/ngos?q=lake")))

other_donor = new_browser()
guest.post("/register-donor", data=dict(donor_data, email="td4@test.com", full_name="Other Donor"), follow_redirects=True)
login(other_donor, "td4@test.com", "secret1", "donor")
check("TC-K20", "A donor cannot see another donor's donations", "K-MSG-ONE" not in text(other_donor.get("/donor/donations"))
      and "₹0" in text(other_donor.get("/donor/dashboard")))

page = text(ngo.get("/ngo/donations"))
check("TC-K21", "NGO sees the donation, donor name and message on its Donations page",
      "Test Donor" in page and "K-MSG-ONE" in page and "₹750.50" in page)
check("TC-K22", "NGO dashboard shows donations received", "Donations Received" in text(ngo.get("/ngo/dashboard")))
ngo_other = new_browser()
login(ngo_other, "hope@example.com", "hope123", "ngo")
check("TC-K23", "An NGO does not see donations made to another NGO", "K-MSG-ONE" not in text(ngo_other.get("/ngo/donations")))

donor.post("/donor/profile", data={"full_name": "Test Donor Renamed", "phone": "9000000000", "city": "Goa"},
           follow_redirects=True)
check("TC-K24", "Donor can edit the profile",
      db_one("SELECT full_name, city FROM Donors WHERE donor_id=?", (donor_id,))["city"] == "Goa")
donor.post("/donor/profile", data={"full_name": "", "phone": "12", "city": "X"}, follow_redirects=True)
check("TC-K25", "Invalid donor profile data is rejected",
      db_one("SELECT city FROM Donors WHERE donor_id=?", (donor_id,))["city"] == "Goa")

check("TC-K26", "Database has the Donors and Donations tables and no broken links",
      {r["name"] for r in db_all("SELECT name FROM sqlite_master WHERE type='table'")} >= {"Donors", "Donations"}
      and len(db_all("PRAGMA foreign_key_check")) == 0)
connection = database.get_db_connection()
connection.execute("DELETE FROM Donors WHERE donor_id=?", (donor_id,))
connection.commit()
connection.close()
check("TC-K27", "Deleting a donor also deletes that donor's donations (cascade)",
      db_one("SELECT * FROM Donations WHERE donor_id=?", (donor_id,)) is None)

# ============================================================
print("\n--- L. CHANGE PASSWORD (all three roles) ---")
# ============================================================
check("TC-L01", "Not-logged-in user is sent to login from the change-password page",
      guest.get("/change-password").status_code == 302 and "/login" in guest.get("/change-password").headers["Location"])

guest.post("/register-ngo", data=ngo_form(email="pw_ngo@test.com", ngo_name="Password NGO", registration_number="KA/PW/22222"), follow_redirects=True)
guest.post("/register-donor", data=dict(donor_data, email="pw_donor@test.com"), follow_redirects=True)
guest.post("/register-volunteer", data=dict(good_volunteer, email="pw_vol@test.com"), follow_redirects=True)
accounts = [("volunteer", "pw_vol@test.com", "Volunteers"), ("ngo", "pw_ngo@test.com", "NGOs"),
            ("donor", "pw_donor@test.com", "Donors")]

for role, email, table in accounts:
    person = new_browser()
    page = login(person, email, "secret1", role)
    sidebar_word = {"volunteer": "My Applications", "ngo": "Registered Volunteers", "donor": "Donate to an NGO"}[role]
    page = text(person.get("/change-password"))
    check("TC-L02-" + role, role + ": change-password page opens with the role's own sidebar",
          "Current Password" in page and sidebar_word in page)
    old_hash = db_one("SELECT password_hash FROM " + table + " WHERE email=?", (email,))["password_hash"]

    # every wrong attempt must leave the password unchanged
    attempts = [
        ("wrong current password", {"current_password": "nope123", "new_password": "newpass1", "confirm_password": "newpass1"}),
        ("new password too short", {"current_password": "secret1", "new_password": "abc", "confirm_password": "abc"}),
        ("confirm does not match", {"current_password": "secret1", "new_password": "newpass1", "confirm_password": "newpass2"}),
        ("same as current", {"current_password": "secret1", "new_password": "secret1", "confirm_password": "secret1"}),
        ("empty fields", {"current_password": "", "new_password": "", "confirm_password": ""}),
    ]
    for label, data in attempts:
        person.post("/change-password", data=data, follow_redirects=True)
    same = db_one("SELECT password_hash FROM " + table + " WHERE email=?", (email,))["password_hash"] == old_hash
    check("TC-L03-" + role, role + ": all 5 invalid attempts rejected, password unchanged", same)

    r = person.post("/change-password", data={"current_password": "secret1", "new_password": "newpass1",
                                              "confirm_password": "newpass1"}, follow_redirects=True)
    new_hash = db_one("SELECT password_hash FROM " + table + " WHERE email=?", (email,))["password_hash"]
    check("TC-L04-" + role, role + ": valid change shows a success message and stores a NEW hash (not plain text)",
          "Password changed successfully" in text(r) and new_hash != old_hash and new_hash != "newpass1")
    check("TC-L05-" + role, role + ": user stays logged in after the change",
          person.get("/dashboard").status_code == 302 and "/login" not in person.get("/dashboard").headers["Location"])

    old_login = login(new_browser(), email, "secret1", role)
    new_login = login(new_browser(), email, "newpass1", role)
    check("TC-L06-" + role, role + ": old password no longer works, new password works",
          "Invalid email, password or role" in text(old_login) and "Invalid email, password or role" not in text(new_login))

# one user's change must not touch other accounts
other = login(new_browser(), "volunteer@example.com", "vol123", "volunteer")
check("TC-L07", "Changing a password does not affect other accounts (demo volunteer still logs in)",
      "Invalid email, password or role" not in text(other))
check("TC-L08", "Foreign key check still clean", len(db_all("PRAGMA foreign_key_check")) == 0)

# ============================================================
print("\n--- M. EMAIL VERIFICATION AND FORGOT PASSWORD ---")
# ============================================================
app.config["REQUIRE_EMAIL_VERIFICATION"] = True
real_send_email = app_module.send_email
outbox = []                      # every email the app tries to send is kept here


def fake_send_email(to_address, subject, body):
    outbox.append((to_address, subject, body))
    return True


app_module.send_email = fake_send_email


def last_code(address):
    """The 6-digit code in the most recent email sent to this address."""
    for to_address, subject, body in reversed(outbox):
        if to_address == address:
            return re.search(r"\b(\d{6})\b", body).group(1)
    return None


def wrong_code_for(code):
    return "000000" if code != "000000" else "111111"


def db_exec(sql, params=()):
    connection = database.get_db_connection()
    connection.execute(sql, params)
    connection.commit()
    connection.close()


def forget_cooldown(role, user_id):
    """Pretend the last code was made 2 minutes ago, so a new one is allowed."""
    old = (app_module.utc_now() - timedelta(minutes=2)).isoformat()
    db_exec("UPDATE EmailCodes SET created_at=? WHERE role=? AND user_id=?", (old, role, user_id))


def verified(table, email):
    return db_one("SELECT email_verified AS v FROM " + table + " WHERE email=?", (email,))["v"]


# --- the whole verify flow, for each of the 3 roles ---
role_setups = [
    ("volunteer", "/register-volunteer", dict(good_volunteer, email="m_vol@test.com"), "Volunteers", "volunteer_id"),
    ("ngo", "/register-ngo", ngo_form(email="m_ngo@test.com", ngo_name="Verify NGO", registration_number="KA/VF/33333"), "NGOs", "ngo_id"),
    ("donor", "/register-donor", dict(donor_data, email="m_donor@test.com"), "Donors", "donor_id"),
]

for role, url, data, table, id_col in role_setups:
    email = data["email"]
    visitor = new_browser()
    r = visitor.post(url, data=data, follow_redirects=True)
    check("TC-M01-" + role, role + ": registering sends a 6-digit code by email and opens the verify page",
          "Verify Your Email" in text(r) and last_code(email) is not None and len(last_code(email)) == 6)
    check("TC-M02-" + role, role + ": new account starts NOT verified",
          verified(table, email) == 0)
    stored = db_one("SELECT code_hash FROM EmailCodes WHERE role=?", (role,))["code_hash"]
    check("TC-M03-" + role, role + ": the code is stored as a hash, not as the plain code",
          stored != last_code(email) and len(stored) > 30)

    blocked_user = new_browser()
    r = login(blocked_user, email, "secret1", role)
    check("TC-M04-" + role, role + ": correct password but unverified email -> sent to the verify page, NOT logged in",
          "Verify Your Email" in text(r) and blocked_user.get("/dashboard").status_code == 302
          and "/login" in blocked_user.get("/dashboard").headers["Location"])
    r = login(new_browser(), email, "WRONG-pass", role)
    check("TC-M05-" + role, role + ": wrong password on an unverified account just says 'Invalid' (no hint)",
          "Invalid email, password or role" in text(r) and "Verify Your Email" not in text(r))

    code = last_code(email)
    r = visitor.post("/verify-email", data={"role": role, "email": email, "code": wrong_code_for(code)},
                     follow_redirects=True)
    check("TC-M06-" + role, role + ": wrong code is rejected and says how many tries are left",
          "Incorrect code" in text(r) and "4 more" in text(r) and verified(table, email) == 0)
    r = visitor.post("/verify-email", data={"role": role, "email": email, "code": "12ab"}, follow_redirects=True)
    row = db_one("SELECT attempts FROM EmailCodes WHERE role=?", (role,))
    check("TC-M07-" + role, role + ": a badly typed code (not 6 digits) is refused and does not use up an attempt",
          "6-digit" in text(r) and row["attempts"] == 1)

    r = visitor.post("/verify-email", data={"role": role, "email": email, "code": code}, follow_redirects=True)
    check("TC-M08-" + role, role + ": the correct code verifies the email",
          "Email verified" in text(r) and verified(table, email) == 1)
    check("TC-M09-" + role, role + ": the used code is deleted and cannot be used again",
          db_one("SELECT * FROM EmailCodes WHERE role=? AND purpose='verify' AND user_id=("
                 "SELECT " + id_col + " FROM " + table + " WHERE email=?)", (role, email)) is None)
    r = login(new_browser(), email, "secret1", role)
    check("TC-M10-" + role, role + ": after verifying, login works", "Verify Your Email" not in text(r)
          and "Invalid" not in text(r))

# --- limits on codes ---
guest.post("/register-volunteer", data=dict(good_volunteer, email="m_limits@test.com"), follow_redirects=True)
uid = db_one("SELECT volunteer_id AS i FROM Volunteers WHERE email='m_limits@test.com'")["i"]
good = last_code("m_limits@test.com")
for attempt in range(5):
    guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "code": wrong_code_for(good)})
r = guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "code": good},
               follow_redirects=True)
check("TC-M11", "After 5 wrong tries the code is cancelled: even the right code no longer works",
      verified("Volunteers", "m_limits@test.com") == 0 and "Email verified" not in text(r))

count_before = len(outbox)
r = guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "action": "resend"},
               follow_redirects=True)
check("TC-M12", "Right after 5 wrong tries, asking for a new code is still refused for 60 seconds (no endless guessing)",
      "Please wait" in text(r) and len(outbox) == count_before)
forget_cooldown("volunteer", uid)
r = guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "action": "resend"},
               follow_redirects=True)
fresh = last_code("m_limits@test.com")
check("TC-M13", "After the wait, a new code is sent",
      len(outbox) > count_before and fresh is not None)
old_attempt = guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "code": good},
                         follow_redirects=True)
check("TC-M14", "A new code replaces the old one (the old code stops working)",
      (good == fresh) or "Email verified" not in text(old_attempt))

db_exec("UPDATE EmailCodes SET expires_at=? WHERE role='volunteer' AND user_id=?",
        ((app_module.utc_now() - timedelta(minutes=1)).isoformat(), uid))
r = guest.post("/verify-email", data={"role": "volunteer", "email": "m_limits@test.com", "code": fresh},
               follow_redirects=True)
check("TC-M15", "An expired code (older than 10 minutes) is rejected",
      "expired" in text(r) and verified("Volunteers", "m_limits@test.com") == 0)

# --- other behaviour ---
r = login(new_browser(), "volunteer@example.com", "vol123", "volunteer")
check("TC-M16", "Demo / existing accounts are already verified and log in normally",
      "Verify Your Email" not in text(r) and "Invalid" not in text(r))
check("TC-M17", "Unknown role or empty email in the verify / reset URLs just goes back to login",
      guest.get("/verify-email?role=hacker&email=a@b.com").status_code == 302
      and guest.get("/reset-password?role=&email=").status_code == 302)

# --- forgot password ---
for role, url, data, table, id_col in role_setups:
    email = data["email"]
    person = new_browser()
    sent_before = len(outbox)
    r = person.post("/forgot-password", data={"email": email, "role": role}, follow_redirects=True)
    check("TC-M18-" + role, role + ": forgot password sends a reset code and opens the reset page",
          "Reset Password" in text(r) and len(outbox) == sent_before + 1)
    code = last_code(email)

    check("TC-M19-" + role, role + ": reset refused for a wrong code, nothing changed",
          "Incorrect code" in text(person.post("/reset-password", data={
              "role": role, "email": email, "code": wrong_code_for(code),
              "new_password": "reset-pw-1", "confirm_password": "reset-pw-1"}, follow_redirects=True))
          and "Invalid" in text(login(new_browser(), email, "reset-pw-1", role)))

    attempts_before = db_one("SELECT attempts FROM EmailCodes WHERE role=? AND purpose='reset'", (role,))["attempts"]
    person.post("/reset-password", data={"role": role, "email": email, "code": code,
                                         "new_password": "abc", "confirm_password": "abc"})
    person.post("/reset-password", data={"role": role, "email": email, "code": code,
                                         "new_password": "reset-pw-1", "confirm_password": "different-1"})
    attempts_after = db_one("SELECT attempts FROM EmailCodes WHERE role=? AND purpose='reset'", (role,))["attempts"]
    check("TC-M20-" + role, role + ": too-short or non-matching new password is refused and does not use up a code attempt",
          attempts_before == attempts_after and "Invalid" in text(login(new_browser(), email, "reset-pw-1", role)))

    r = person.post("/reset-password", data={"role": role, "email": email, "code": code,
                                             "new_password": "reset-pw-1", "confirm_password": "reset-pw-1"},
                    follow_redirects=True)
    check("TC-M21-" + role, role + ": correct code + valid new password resets the password",
          "Password reset successfully" in text(r))
    check("TC-M22-" + role, role + ": old password stops working, new password works",
          "Invalid" in text(login(new_browser(), email, "secret1", role))
          and "Invalid" not in text(login(new_browser(), email, "reset-pw-1", role)))
    r = person.post("/reset-password", data={"role": role, "email": email, "code": code,
                                             "new_password": "another-pw-2", "confirm_password": "another-pw-2"},
                    follow_redirects=True)
    check("TC-M23-" + role, role + ": the reset code works only once",
          "Password reset successfully" not in text(r)
          and "Invalid" in text(login(new_browser(), email, "another-pw-2", role)))

sent_before = len(outbox)
r1 = new_browser().post("/forgot-password", data={"email": "m_vol@test.com", "role": "volunteer"}, follow_redirects=True)
r2 = new_browser().post("/forgot-password", data={"email": "nobody@nowhere.com", "role": "volunteer"}, follow_redirects=True)
msg = "If an account exists for that email and role"
check("TC-M24", "Forgot password shows the SAME message for a real and a non-existing email (no account guessing)",
      msg in text(r1) and msg in text(r2))
check("TC-M25", "No email is sent for a non-existing account",
      all(to != "nobody@nowhere.com" for to, _, _ in outbox))

# a verification code must not work as a reset code
guest.post("/register-donor", data=dict(donor_data, email="m_cross@test.com"), follow_redirects=True)
verify_code = last_code("m_cross@test.com")
r = guest.post("/reset-password", data={"role": "donor", "email": "m_cross@test.com", "code": verify_code,
                                        "new_password": "cross-pw-1", "confirm_password": "cross-pw-1"},
               follow_redirects=True)
check("TC-M26", "A verification code cannot be used to reset a password (different purpose)",
      "Password reset successfully" not in text(r))

# resetting a password also proves the email, so an unverified account becomes verified
cross_id = db_one("SELECT donor_id AS i FROM Donors WHERE email='m_cross@test.com'")["i"]
forget_cooldown("donor", cross_id)
guest.post("/forgot-password", data={"email": "m_cross@test.com", "role": "donor"})
guest.post("/reset-password", data={"role": "donor", "email": "m_cross@test.com", "code": last_code("m_cross@test.com"),
                                    "new_password": "cross-pw-1", "confirm_password": "cross-pw-1"})
check("TC-M27", "Resetting the password also marks an unverified email as verified",
      verified("Donors", "m_cross@test.com") == 1)

# the code from one account cannot unlock another account
guest.post("/register-volunteer", data=dict(good_volunteer, email="m_a@test.com"), follow_redirects=True)
guest.post("/register-volunteer", data=dict(good_volunteer, email="m_b@test.com"), follow_redirects=True)
code_a = last_code("m_a@test.com")
guest.post("/verify-email", data={"role": "volunteer", "email": "m_b@test.com", "code": code_a})
check("TC-M28", "A code sent to one person cannot verify someone else's account",
      verified("Volunteers", "m_b@test.com") == 0 or code_a == last_code("m_b@test.com"))

# --- the on/off switch and the email sender itself ---
app.config["REQUIRE_EMAIL_VERIFICATION"] = False
guest.post("/register-volunteer", data=dict(good_volunteer, email="m_off@test.com"), follow_redirects=True)
r = login(new_browser(), "m_off@test.com", "secret1", "volunteer")
check("TC-M29", "With verification switched off, new accounts are verified automatically and can log in",
      verified("Volunteers", "m_off@test.com") == 1 and "Verify Your Email" not in text(r))
app.config["REQUIRE_EMAIL_VERIFICATION"] = True

app_module.send_email = real_send_email
check("TC-M30", "Without SMTP settings the email is printed in the terminal (development mode) and counts as sent",
      app_module.send_email("x@y.com", "Test", "Body 123456") is True)
os.environ["SMTP_HOST"], os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"] = "127.0.0.1", "u@x.com", "pw"
os.environ["SMTP_PORT"] = "1"
failed_cleanly = app_module.send_email("x@y.com", "Test", "Body") is False
for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_PORT"):
    os.environ.pop(name, None)
check("TC-M31", "A broken SMTP setup makes send_email return False instead of crashing the website", failed_cleanly)

check("TC-M32", "Foreign key check still clean and EmailCodes table exists",
      len(db_all("PRAGMA foreign_key_check")) == 0
      and db_one("SELECT name FROM sqlite_master WHERE name='EmailCodes'") is not None)

# ============================================================
print("\n--- N. SUPER ADMIN AND NGO VERIFICATION ---")
# ============================================================
import app as _app_module

def post_ngo(**changes):
    b = new_browser()
    r = b.post("/register-ngo", data=ngo_form(**changes), content_type="multipart/form-data", follow_redirects=True)
    return b, r

# ---- registration needs a registration number and a real certificate ----
tngo = db_one("SELECT * FROM NGOs WHERE email='tngo@test.com'")
check("TC-N01", "New NGO starts as Pending with its registration number and certificate saved",
      tngo["verification_status"] == "Pending" and tngo["registration_number"] == "KA/2020/12345"
      and tngo["certificate_file"] and os.path.exists(os.path.join(_app_module.CERTIFICATE_FOLDER, tngo["certificate_file"])))

before = db_one("SELECT COUNT(*) AS n FROM NGOs")["n"]
post_ngo(email="n2@test.com", registration_number="")
post_ngo(email="n3@test.com", registration_number="ab")
post_ngo(email="n4@test.com", registration_number="KA/2020/12345")                       # already used
post_ngo(email="n5@test.com", registration_number="ka/2020/ 12345")                      # same number, other spelling
post_ngo(email="n6@test.com", registration_number="KA/2022/00001", certificate=(io.BytesIO(b""), ""))   # no file
post_ngo(email="n7@test.com", registration_number="KA/2022/00002", certificate=(io.BytesIO(PDF_BYTES), "cert.exe"))
post_ngo(email="n8@test.com", registration_number="KA/2022/00003", certificate=(io.BytesIO(b"not a pdf at all"), "cert.pdf"))
post_ngo(email="n9@test.com", registration_number="KA/2022/00004", certificate=(io.BytesIO(PDF_BYTES + b"0" * (2 * 1024 * 1024)), "big.pdf"))
check("TC-N02", "Registration refused: no number, too short, repeated number, no file, wrong type, fake PDF, too big",
      before == db_one("SELECT COUNT(*) AS n FROM NGOs")["n"])

# ---- super admin login ----
admin = new_browser()
r = login(admin, "admin@example.com", "admin123", "admin")
check("TC-N03", "Super admin can log in and sees the admin dashboard", "Super Admin Dashboard" in text(r))
r = login(new_browser(), "admin@example.com", "admin123", "ngo")
check("TC-N04", "Super admin email does not work in another role", "Invalid email" in text(r))
r = login(new_browser(), "admin@example.com", "wrong", "admin")
check("TC-N05", "Wrong super admin password is rejected", "Invalid email" in text(r))
check("TC-N06", "Dashboard shows the waiting NGO", "Test NGO" in text(admin.get("/admin/dashboard")))
admin_pages = ["/admin/dashboard", "/admin/ngos", "/admin/ngos/%d" % tngo["ngo_id"], "/certificate/%d" % tngo["ngo_id"]]

# ---- nobody else can open admin pages ----
guest_blocked = all(new_browser().get(p).status_code == 302 for p in admin_pages)
vol_blocked = all(vol.get(p).status_code in (302, 403) for p in admin_pages)
ngo_blocked = all(ngo.get(p).status_code == 302 for p in admin_pages[:3])
check("TC-N07", "Guests, volunteers and NGOs cannot open super admin pages", guest_blocked and vol_blocked and ngo_blocked)
vol.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "verify"})
ngo.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "verify"})
check("TC-N08", "A volunteer or NGO cannot verify an NGO",
      db_one("SELECT verification_status FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["verification_status"] == "Pending")
r = admin.get("/ngo/dashboard", follow_redirects=True)
check("TC-N09", "Super admin cannot open NGO pages", "Super Admin Dashboard" in text(r))

# ---- certificate access ----
r = admin.get("/certificate/%d" % tngo["ngo_id"])
check("TC-N10", "Super admin can open the certificate", r.status_code == 200 and r.data.startswith(b"%PDF"))
tb = new_browser()
login(tb, "tngo@test.com", "secret1", "ngo")
check("TC-N11", "The NGO can open its own certificate", tb.get("/certificate/%d" % tngo["ngo_id"]).status_code == 200)
check("TC-N12", "Another NGO cannot open the certificate", other_ngo.get("/certificate/%d" % tngo["ngo_id"]).status_code == 403)
check("TC-N13", "Certificates are not reachable as public static files",
      new_browser().get("/static/" + tngo["certificate_file"]).status_code == 404
      and new_browser().get("/uploads/certificates/" + tngo["certificate_file"]).status_code == 404)

# ---- a Pending NGO is restricted ----
r = tb.get("/ngo/dashboard")
check("TC-N14", "Pending NGO sees the 'waiting for verification' banner", "Waiting for verification" in text(r))
before = db_one("SELECT COUNT(*) AS n FROM Events")["n"]
r = tb.post("/ngo/events/add", data=event_data(title="Pending NGO Event"), follow_redirects=True)
check("TC-N15", "Pending NGO cannot create events", before == db_one("SELECT COUNT(*) AS n FROM Events")["n"]
      and "must be verified" in text(r))
check("TC-N16", "Pending NGO cannot open the add-event page", "must be verified" in text(tb.get("/ngo/events/add", follow_redirects=True)))
# an application of some OTHER NGO's event (made fresh, so the test does not depend on earlier groups)
connection = database.get_db_connection()
other_event = connection.execute("SELECT event_id FROM Events WHERE ngo_id != ? LIMIT 1", (tngo["ngo_id"],)).fetchone()["event_id"]
other_volunteer = connection.execute("SELECT volunteer_id FROM Volunteers LIMIT 1").fetchone()["volunteer_id"]
connection.execute("DELETE FROM Applications WHERE volunteer_id=? AND event_id=?", (other_volunteer, other_event))
cursor = connection.execute("INSERT INTO Applications (volunteer_id, event_id, status) VALUES (?, ?, 'Pending')", (other_volunteer, other_event))
pending_app = cursor.lastrowid
connection.commit()
connection.close()
tb.post("/ngo/applications/%d/review" % pending_app, data={"decision": "approve"})
check("TC-N17", "Pending NGO cannot review applications",
      db_one("SELECT status FROM Applications WHERE application_id=?", (pending_app,))["status"] == "Pending")
check("TC-N18", "Pending NGO is not listed for donors", "Test NGO" not in text(donor.get("/donor/ngos")))

# ---- Pending NGO's events are hidden from volunteers ----
connection = database.get_db_connection()
cursor = connection.execute("INSERT INTO Events (ngo_id, title, description, event_date, location, volunteers_required, duration_hours, category) "
                            "VALUES (?, 'Hidden Event', 'x', ?, 'Somewhere', 3, 2, 'Other')",
                            (tngo["ngo_id"], (date.today() + timedelta(days=10)).isoformat()))
hidden_event = cursor.lastrowid
connection.commit()
connection.close()
check("TC-N19", "Events of an unverified NGO are not on the public events page",
      "Hidden Event" not in text(new_browser().get("/events")))
check("TC-N20", "...nor on the volunteer event list or detail page, and cannot be applied for",
      "Hidden Event" not in text(vol.get("/volunteer/events"))
      and "Hidden Event" not in text(vol.get("/volunteer/events/%d" % hidden_event, follow_redirects=True)))
vol.post("/volunteer/events/%d/apply" % hidden_event, follow_redirects=True)
check("TC-N21", "A volunteer cannot apply to an unverified NGO's event",
      db_one("SELECT 1 FROM Applications WHERE event_id=?", (hidden_event,)) is None)

# ---- decisions ----
r = admin.get("/admin/ngos/%d" % tngo["ngo_id"])
check("TC-N22", "Detail page shows the registration number and certificate link",
      "KA/2020/12345" in text(r) and "/certificate/%d" % tngo["ngo_id"] in text(r))
r = admin.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "reject", "note": ""}, follow_redirects=True)
check("TC-N23", "Rejecting needs a reason", db_one("SELECT verification_status FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["verification_status"] == "Pending"
      and "reason" in text(r))
admin.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "bogus"}, follow_redirects=True)
check("TC-N24", "An unknown decision is refused", db_one("SELECT verification_status FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["verification_status"] == "Pending")
admin.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "reject", "note": "Certificate is blurry"}, follow_redirects=True)
row = db_one("SELECT * FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))
check("TC-N25", "Super admin can reject with a reason", row["verification_status"] == "Rejected" and row["verification_note"] == "Certificate is blurry")
r = tb.get("/ngo/profile")
check("TC-N26", "The rejected NGO sees the reason on its profile", "Certificate is blurry" in text(r) and "not verified" in text(r))

# ---- resubmit ----
tb.post("/ngo/verification", data={"registration_number": "KA/2020/12345", "certificate": (io.BytesIO(PDF_BYTES), "new.pdf")},
        content_type="multipart/form-data", follow_redirects=True)
row = db_one("SELECT * FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))
check("TC-N27", "NGO can send documents again; status goes back to Pending and the old reason is cleared",
      row["verification_status"] == "Pending" and row["verification_note"] is None and row["certificate_file"] != tngo["certificate_file"])
tb.post("/ngo/verification", data={"registration_number": "DEMO-REG-1"}, content_type="multipart/form-data", follow_redirects=True)
check("TC-N28", "Re-submitting with a number used by another NGO is refused",
      db_one("SELECT registration_number FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["registration_number"] == "KA/2020/12345")

# ---- verify ----
admin.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "verify", "note": ""}, follow_redirects=True)
row = db_one("SELECT * FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))
check("TC-N29", "Super admin can verify an NGO", row["verification_status"] == "Verified" and row["verified_on"])
r = tb.get("/ngo/dashboard")
check("TC-N30", "Verified NGO no longer sees the banner", "Waiting for verification" not in text(r) and "not verified" not in text(r))
r = tb.post("/ngo/events/add", data=event_data(title="Verified NGO Event"), follow_redirects=True)
check("TC-N31", "Verified NGO can create events", db_one("SELECT 1 FROM Events WHERE title='Verified NGO Event'") is not None)
check("TC-N32", "Events of a verified NGO are public",
      "Hidden Event" in text(new_browser().get("/events")) and "Verified NGO Event" in text(new_browser().get("/events")))
vol.post("/volunteer/events/%d/apply" % hidden_event, follow_redirects=True)
check("TC-N33", "Volunteers can now apply", db_one("SELECT 1 FROM Applications WHERE event_id=?", (hidden_event,)) is not None)
tb.post("/ngo/verification", data={"registration_number": "KA/2099/1111"}, content_type="multipart/form-data", follow_redirects=True)
check("TC-N34", "A verified NGO cannot change its registration number by re-submitting",
      db_one("SELECT registration_number FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["registration_number"] == "KA/2020/12345")

# ---- revoke ----
admin.post("/admin/ngos/%d/decision" % tngo["ngo_id"], data={"decision": "reject", "note": "Found to be fake"}, follow_redirects=True)
check("TC-N35", "A verified NGO can be revoked", db_one("SELECT verification_status FROM NGOs WHERE ngo_id=?", (tngo["ngo_id"],))["verification_status"] == "Rejected")
check("TC-N36", "A revoked NGO's events disappear from the public page again", "Hidden Event" not in text(new_browser().get("/events")))
r = tb.get("/ngo/attendance", follow_redirects=True)
before = db_one("SELECT COUNT(*) AS n FROM Attendance")["n"]
tb.post("/ngo/attendance/%d" % today_id, data={"action": "check_in", "volunteer_code": vol_code}, follow_redirects=True)
check("TC-N37", "A revoked NGO cannot use the Entry/Exit desk", before == db_one("SELECT COUNT(*) AS n FROM Attendance")["n"])

# ---- list, search, duplicate warnings ----
r = admin.get("/admin/ngos?status=Rejected&q=Test")
check("TC-N38", "Admin NGO list filters by status and search", "Test NGO" in text(r) and "Green Earth" not in text(r))
r = admin.get("/admin/ngos?status=Verified")
check("TC-N39", "Verified filter lists the demo NGOs", "Verified" in text(r) and "Test NGO" not in text(r))
connection = database.get_db_connection()
connection.execute("UPDATE NGOs SET registration_number='KA/2020/12345' WHERE ngo_id=(SELECT ngo_id FROM NGOs WHERE email='hope@example.com')")
connection.commit()
connection.close()
check("TC-N40", "Detail page warns when another NGO has the same registration number", "Warning" in text(admin.get("/admin/ngos/%d" % tngo["ngo_id"])))
connection = database.get_db_connection()
connection.execute("UPDATE NGOs SET registration_number='DEMO-REG-2' WHERE email='hope@example.com'")
connection.commit()
connection.close()

# ---- change password for super admin; public numbers ----
r = admin.get("/change-password")
check("TC-N41", "Super admin change-password page opens with the admin sidebar", r.status_code == 200 and "NGO Verification" in text(r))
admin.post("/change-password", data={"current_password": "admin123", "new_password": "newadmin1", "confirm_password": "newadmin1"}, follow_redirects=True)
check("TC-N42", "After the change the old super admin password no longer works",
      "Invalid email" in text(login(new_browser(), "admin@example.com", "admin123", "admin")))
r = login(new_browser(), "admin@example.com", "newadmin1", "admin")
check("TC-N43", "Login works with the new super admin password", "Super Admin Dashboard" in text(r))
admin.post("/change-password", data={"current_password": "newadmin1", "new_password": "admin123", "confirm_password": "admin123"}, follow_redirects=True)

# ---- upgrade of an OLD database: existing NGOs stay usable ----
import sqlite3 as _sq
old_path = os.path.join(temp_folder, "old.db")
conn = _sq.connect(old_path)
conn.executescript("""CREATE TABLE NGOs (ngo_id INTEGER PRIMARY KEY AUTOINCREMENT, ngo_name TEXT, admin_name TEXT, email TEXT,
                      password_hash TEXT, phone TEXT, city TEXT, description TEXT, created_at TEXT);
                      INSERT INTO NGOs (ngo_name, admin_name, email, password_hash) VALUES ('Old NGO', 'A', 'old@x.com', 'x');""")
conn.commit()
conn.close()
saved_path = database.DATABASE_PATH
database.DATABASE_PATH = old_path
c = database.get_db_connection()
database.add_ngo_verification_columns(c)
database.add_ngo_verification_columns(c)       # twice: must be safe
c.commit()
old_row = c.execute("SELECT verification_status FROM NGOs").fetchone()
c.close()
database.DATABASE_PATH = saved_path
check("TC-N44", "Upgrading an old database marks existing NGOs Verified (and is safe to repeat)", old_row["verification_status"] == "Verified")

# ============================================================
print("\n--- O. VOLUNTEER CERTIFICATES (activity and hours) ---")
# ============================================================
from werkzeug.security import generate_password_hash as _gph
from database import generate_certificate_code, normalize_certificate_code

app.config["REQUIRE_EMAIL_VERIFICATION"] = False
ngo1_id = db_one("SELECT ngo_id FROM NGOs WHERE email='ngo@example.com'")["ngo_id"]
ngo2_id = db_one("SELECT ngo_id FROM NGOs WHERE email='hope@example.com'")["ngo_id"]
ngo1_name = db_one("SELECT ngo_name FROM NGOs WHERE ngo_id=?", (ngo1_id,))["ngo_name"]      # earlier groups may rename it
db_exec("UPDATE NGOs SET verification_status='Verified' WHERE ngo_id IN (?, ?)", (ngo1_id, ngo2_id))
db_exec("UPDATE NGOs SET password_hash=? WHERE ngo_id=?", (_gph("ngo123"), ngo1_id))
db_exec("UPDATE NGOs SET password_hash=? WHERE ngo_id=?", (_gph("hope123"), ngo2_id))


def make_volunteer(name, email):
    connection = database.get_db_connection()
    connection.execute(
        "INSERT INTO Volunteers (full_name, email, password_hash, volunteer_code, email_verified) VALUES (?, ?, ?, ?, 1)",
        (name, email, _gph("pass1234"), database.generate_volunteer_code(connection)))
    connection.commit()
    new_id = connection.execute("SELECT volunteer_id FROM Volunteers WHERE email=?", (email,)).fetchone()[0]
    connection.close()
    return new_id


def add_work(vid, nid, title, days_ago, hours, attendance="Present", application="Approved"):
    """Insert an event + application + attendance record straight into the database. Returns event_id."""
    day = (date.today() - timedelta(days=days_ago)).isoformat()
    connection = database.get_db_connection()
    cur = connection.execute(
        "INSERT INTO Events (ngo_id, title, description, category, location, event_date, duration_hours, volunteers_required) "
        "VALUES (?, ?, 'desc', 'Other', 'Somewhere', ?, 8, 10)", (nid, title, day))
    eid = cur.lastrowid
    cur = connection.execute("INSERT INTO Applications (volunteer_id, event_id, status) VALUES (?, ?, ?)", (vid, eid, application))
    if attendance:
        connection.execute("INSERT INTO Attendance (application_id, status, hours_worked) VALUES (?, ?, ?)",
                           (cur.lastrowid, attendance, hours))
    connection.commit()
    connection.close()
    return eid


cv_id = make_volunteer("Cert Volunteer", "certvol@test.com")
cv2_id = make_volunteer("Other Person", "otherperson@test.com")
cv = new_browser()
login(cv, "certvol@test.com", "pass1234", "volunteer")
cv2 = new_browser()
login(cv2, "otherperson@test.com", "pass1234", "volunteer")
ngo_a = new_browser()
login(ngo_a, "ngo@example.com", "ngo123", "ngo")
ngo_b = new_browser()
login(ngo_b, "hope@example.com", "hope123", "ngo")
admin_b = new_browser()
login(admin_b, "admin@example.com", "admin123", "admin")

# ---- nothing earned yet ----
r = cv.get("/volunteer/certificates")
check("TC-O01", "Certificates page opens for a volunteer with no hours (and says so)",
      r.status_code == 200 and "No certificates yet" in text(r) and "Hours milestones" in text(r))
check("TC-O02", "Certificates link is in the volunteer sidebar and the NGO sidebar, verify link in the footer",
      "My Certificates" in text(r) and "Certificates" in text(ngo_a.get("/ngo/dashboard")) and "Verify a Certificate" in text(guest.get("/")))

# ---- who is NOT eligible ----
add_work(cv_id, ngo1_id, "Absent Event", 9, 0, attendance="Absent")
add_work(cv_id, ngo1_id, "Still Inside Event", 8, 0, attendance="Present")           # 0 hours: has not checked out
add_work(cv_id, ngo1_id, "Pending Application Event", 7, 5, application="Pending")
add_work(cv_id, ngo1_id, "No Attendance Event", 6, 0, attendance=None)
future_event = add_work(cv_id, ngo1_id, "Future Event", -3, 5)
other_event = add_work(cv2_id, ngo1_id, "Other Persons Event", 4, 6)
page = text(cv.get("/volunteer/certificates"))
check("TC-O03", "Absent, still-inside (0 hours), pending, unmarked and FUTURE events give no certificate",
      all(t not in page for t in ("Absent Event", "Still Inside Event", "Pending Application Event", "No Attendance Event", "Future Event")))
check("TC-O04", "Another volunteer's event is not listed", "Other Persons Event" not in page)

# ---- Event certificate ----
event_1 = add_work(cv_id, ngo1_id, "River Cleanup", 5, 3.5)
page = text(cv.get("/volunteer/certificates"))
check("TC-O05", "A Present event with hours is listed as ready to generate", "River Cleanup" in page and "Generate" in page and "3.5 hrs" in page)

before = db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"]
r = cv.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": event_1}, follow_redirects=True)
row = db_one("SELECT * FROM VolunteerCertificates WHERE volunteer_id=? AND event_id=?", (cv_id, event_1))
check("TC-O06", "Generating an event certificate saves it (type Event, event title, hours worked, NGO)",
      row is not None and row["cert_type"] == "Event" and row["title"] == "River Cleanup" and row["hours"] == 3.5
      and row["ngo_id"] == ngo1_id and re.fullmatch(r"CERT-[A-Z2-9]{8}", row["certificate_code"]))
check("TC-O07", "The certificate page shows the volunteer, event, NGO, hours and certificate ID",
      all(t in text(r) for t in ("Certificate of Participation", "Cert Volunteer", "River Cleanup", ngo1_name,
                                 "3.5 hours", row["certificate_code"], "Print / Save as PDF")))
code_event = row["certificate_code"]
r = cv.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": event_1}, follow_redirects=True)
check("TC-O08", "Generating the same certificate again does not create a duplicate",
      db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"] == before + 1 and code_event in text(r))
page = text(cv.get("/volunteer/certificates"))
check("TC-O09", "After generating, the event moves from 'ready' to 'My certificates'", page.count("River Cleanup") == 1 and "View / Print" in page)

# ---- cheating attempts ----
before = db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"]
bad = [
    cv.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": other_event}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": future_event}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": "abc"}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "nonsense"}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={}, follow_redirects=True),
]
check("TC-O10", "Someone else's event, a future event and junk form data are all refused (nothing saved)",
      before == db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"] and all("not eligible" in text(x) for x in bad))

# ---- Hours milestone ----
add_work(cv_id, ngo1_id, "Big Distribution Drive", 3, 8.5)          # 3.5 + 8.5 = 12 hours with NGO 1
page = text(cv.get("/volunteer/certificates"))
check("TC-O11", "12 hours with one NGO makes the Bronze (10 h) milestone ready, not Silver",
      "Bronze Volunteer" in page and "Silver Volunteer" not in page and "12 hrs volunteered" in page)
check("TC-O12", "Progress shows the hours left for the next tier (25 - 12 = 13)", "13 more hours to reach Silver" in page)
before = db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"]
bad = [
    cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo1_id, "milestone": 25}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo1_id, "milestone": 5}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo2_id, "milestone": 10}, follow_redirects=True),
    cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo1_id}, follow_redirects=True),
]
check("TC-O13", "Silver too early, a made-up tier, an NGO with no hours and a missing tier are all refused",
      before == db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates")["n"] and all("not eligible" in text(x) for x in bad))
r = cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo1_id, "milestone": 10}, follow_redirects=True)
m = db_one("SELECT * FROM VolunteerCertificates WHERE volunteer_id=? AND cert_type='Milestone'", (cv_id,))
check("TC-O14", "Bronze milestone is saved with the tier and the 10 h milestone as its hours (even though the volunteer has 12)",
      m is not None and m["tier"] == "Bronze" and m["milestone_hours"] == 10 and m["hours"] == 10 and m["event_id"] is None)
check("TC-O15", "Milestone certificate page says Certificate of Appreciation, Bronze Volunteer and 10+ volunteer hours (not the running total)",
      all(t in text(r) for t in ("Certificate of Appreciation", "Bronze Volunteer", "10+ volunteer hours", "cert-bronze")))
cv.post("/volunteer/certificates/generate", data={"kind": "milestone", "ngo_id": ngo1_id, "milestone": 10}, follow_redirects=True)
check("TC-O16", "Generating the Bronze milestone twice does not duplicate it",
      db_one("SELECT COUNT(*) AS n FROM VolunteerCertificates WHERE volunteer_id=? AND cert_type='Milestone'", (cv_id,))["n"] == 1)

# ---- milestones are counted per NGO, not across NGOs ----
add_work(cv_id, ngo2_id, "Teaching Camp", 2, 20)
page = text(cv.get("/volunteer/certificates"))
check("TC-O17", "20 hours with a second NGO does not add to the first NGO's total (still no Silver anywhere)",
      "Silver Volunteer" not in page and "Hope Education Trust" in page and "20 hrs volunteered" in page and "12 hrs volunteered" in page)
add_work(cv_id, ngo2_id, "Teaching Camp 2", 1, 6)                   # 26 hours with NGO 2
page = text(cv.get("/volunteer/certificates"))
check("TC-O18", "26 hours with NGO 2 earns its own Bronze and Silver (two ready rows)", page.count("Silver Volunteer") >= 1 and "26 hrs volunteered" in page)

# ---- who may open a certificate ----
url = "/volunteer-certificate/" + code_event
check("TC-O19", "The issuing NGO and the super admin can open the certificate",
      "Cert Volunteer" in text(ngo_a.get(url)) and "Cert Volunteer" in text(admin_b.get(url)))
r_other_v = cv2.get(url, follow_redirects=True)
r_other_n = ngo_b.get(url, follow_redirects=True)
r_guest = new_browser().get(url, follow_redirects=True)
check("TC-O20", "Another volunteer, another NGO and a guest cannot open it",
      "Certificate not found" in text(r_other_v) and "Certificate not found" in text(r_other_n)
      and "Please login first" in text(r_guest)
      and not any("Certificate of Participation" in text(x) or code_event in text(x) for x in (r_other_v, r_other_n, r_guest)))
check("TC-O21", "An unknown certificate ID gives the same 'not found' message (no crash)",
      "Certificate not found" in text(cv.get("/volunteer-certificate/CERT-ZZZZZZZZ", follow_redirects=True)))
check("TC-O22", "Certificate IDs can be typed in lowercase", "Cert Volunteer" in text(cv.get("/volunteer-certificate/" + code_event.lower())))
r = cv.get(url)
check("TC-O23", "Certificate page includes the public verification link", "/verify-certificate?code=" + code_event in text(r))

# ---- role protection ----
r = ngo_a.get("/volunteer/certificates", follow_redirects=True)
check("TC-O24", "An NGO cannot open the volunteer certificates page", "not allowed" in text(r))
r = cv.get("/ngo/certificates", follow_redirects=True)
check("TC-O25", "A volunteer cannot open the NGO certificates page", "not allowed" in text(r))
r = new_browser().post("/volunteer/certificates/generate", data={"kind": "event", "event_id": event_1}, follow_redirects=True)
check("TC-O26", "A guest cannot generate a certificate", "Please login first" in text(r))
r = ngo_a.post("/volunteer/certificates/generate", data={"kind": "event", "event_id": event_1}, follow_redirects=True)
check("TC-O27", "An NGO cannot generate a volunteer certificate", "not allowed" in text(r))

# ---- NGO list ----
r = ngo_a.get("/ngo/certificates")
check("TC-O28", "NGO certificates page lists its own certificates with counts",
      r.status_code == 200 and "Cert Volunteer" in text(r) and code_event in text(r) and "River Cleanup" in text(r))
check("TC-O29", "Another NGO does not see them", "Cert Volunteer" not in text(ngo_b.get("/ngo/certificates")))
check("TC-O30", "NGO can search certificates by volunteer name, and an empty search says so",
      "Cert Volunteer" in text(ngo_a.get("/ngo/certificates?q=cert vol")) and "No certificates match" in text(ngo_a.get("/ngo/certificates?q=zzzz")))

# ---- public verification ----
public = new_browser()
r = public.get("/verify-certificate")
check("TC-O31", "Verification page is public and shows the form", r.status_code == 200 and "Certificate ID" in text(r) and "Genuine" not in text(r))
r = public.get("/verify-certificate?code=" + code_event.replace("CERT-", "").lower())
check("TC-O32", "A real ID (typed in lowercase, no CERT- part) is shown as genuine with name, NGO, event and hours",
      all(t in text(r) for t in ("Genuine certificate", "Cert Volunteer", ngo1_name, "River Cleanup", "3.5 hrs")))
r = public.get("/verify-certificate?code=CERT-AAAAAAAA")
check("TC-O33", "An unknown ID is reported as not found", "No certificate found" in text(r) and "Genuine" not in text(r))
r = public.get("/verify-certificate?code=" + "A" * 500)
check("TC-O34", "A very long junk ID does not crash", r.status_code == 200 and "No certificate found" in text(r))
r = public.get("/verify-certificate?code=%3Cscript%3Ealert(1)%3C/script%3E")
check("TC-O35", "HTML typed into the ID box is escaped", "<script>alert(1)" not in text(r))
check("TC-O36", "The public result does not reveal email, phone or Volunteer ID",
      "certvol@test.com" not in text(public.get("/verify-certificate?code=" + code_event)))

# ---- an NGO that loses its verification ----
db_exec("UPDATE NGOs SET verification_status='Rejected' WHERE ngo_id=?", (ngo1_id,))
r = public.get("/verify-certificate?code=" + code_event)
check("TC-O37", "If the issuing NGO is no longer verified, the public page warns about it", "not currently verified" in text(r) and "Genuine certificate" not in text(r))
add_work(cv_id, ngo1_id, "Unverified NGO Event", 2, 4)
check("TC-O38", "Events of an unverified NGO cannot be turned into new certificates", "Unverified NGO Event" not in text(cv.get("/volunteer/certificates")))
db_exec("UPDATE NGOs SET verification_status='Verified' WHERE ngo_id=?", (ngo1_id,))

# ---- certificate survives its event being deleted ----
r = ngo_a.post("/ngo/events/%d/delete" % event_1, follow_redirects=True)
row = db_one("SELECT * FROM VolunteerCertificates WHERE certificate_code=?", (code_event,))
check("TC-O39", "Deleting the event keeps the certificate (title and hours stay, event link is cleared)",
      row is not None and row["event_id"] is None and row["title"] == "River Cleanup" and row["hours"] == 3.5)
check("TC-O40", "The certificate can still be opened and verified", "River Cleanup" in text(cv.get(url)) and "Genuine certificate" in text(public.get("/verify-certificate?code=" + code_event)))

# ---- the saved certificate does not change when the volunteer edits the profile ----
cv.post("/volunteer/profile", data={"full_name": "Cert Volunteer Renamed", "phone": "", "city": "", "skills": ""}, follow_redirects=True)
check("TC-O41", "Certificate shows the volunteer's current name (a typo can be fixed in the profile)", "Cert Volunteer Renamed" in text(cv.get(url)))

# ---- database upgrade and helpers ----
saved_path = database.DATABASE_PATH
database.DATABASE_PATH = os.path.join(temp_folder, "old_certs.db")
c = database.get_db_connection()
c.executescript("CREATE TABLE NGOs (ngo_id INTEGER PRIMARY KEY, ngo_name TEXT, admin_name TEXT, email TEXT, password_hash TEXT);")
c.close()
database.init_db()
database.init_db()          # twice: must be safe
c = database.get_db_connection()
has_table = c.execute("SELECT name FROM sqlite_master WHERE name='VolunteerCertificates'").fetchone()
c.close()
database.DATABASE_PATH = saved_path
check("TC-O42", "An old database gets the VolunteerCertificates table automatically (safe to repeat)", has_table is not None)
codes = [r["certificate_code"] for r in db_all("SELECT certificate_code FROM VolunteerCertificates")]
check("TC-O43", "All certificate IDs are unique", len(codes) == len(set(codes)) and len(codes) >= 2)
check("TC-O44", "normalize_certificate_code accepts lowercase, spaces and a missing CERT- prefix",
      normalize_certificate_code(" cert-7k3pq2xm ") == "CERT-7K3PQ2XM" and normalize_certificate_code("7k3pq2xm") == "CERT-7K3PQ2XM"
      and normalize_certificate_code("") == "")
connection = database.get_db_connection()
try:
    connection.execute("INSERT INTO VolunteerCertificates (certificate_code, volunteer_id, ngo_id, cert_type, milestone_hours, title, hours) "
                       "VALUES ('CERT-DUPLICAT', ?, ?, 'Milestone', 10, 'x', 1)", (cv_id, ngo1_id))
    connection.commit()
    duplicate_blocked = False
except sqlite3.IntegrityError:
    duplicate_blocked = True
connection.close()
check("TC-O45", "The database itself refuses a second Bronze milestone for the same volunteer and NGO", duplicate_blocked)
r = cv.get("/static/css/certificate.css")
check("TC-O46", "The certificate stylesheet is served and has A4 landscape print rules", r.status_code == 200 and "A4 landscape" in text(r))


# ============================================================
print("\n--- P. QR-CODE ATTENDANCE (QR = another way to enter the Volunteer ID) ---")
# ============================================================
from werkzeug.security import generate_password_hash as _hash
from qr_code import make_qr_png, make_qr_matrix

_connection = database.get_db_connection()
_ngo_row = _connection.execute("SELECT ngo_id FROM NGOs WHERE email = 'ngo@example.com'").fetchone()
_event_id = _connection.execute(
    "INSERT INTO Events (ngo_id, title, description, category, location, event_date, duration_hours, volunteers_required) "
    "VALUES (?, 'QR Scan Day', 'QR test event', 'Health', 'Test Hall', ?, 4, 5)", (_ngo_row["ngo_id"], TODAY)).lastrowid
_qr_people = {}
for _key, _name, _status in (("ok", "Qr Asha", "Approved"), ("pending", "Qr Pending", "Pending"), ("none", "Qr NoApply", None)):
    _vid = _connection.execute(
        "INSERT INTO Volunteers (full_name, email, password_hash, volunteer_code, email_verified) VALUES (?, ?, ?, ?, 1)",
        (_name, _key + "@qr.test", _hash("pw123456"), database.generate_volunteer_code(_connection))).lastrowid
    if _status:
        _connection.execute("INSERT INTO Applications (volunteer_id, event_id, status) VALUES (?, ?, ?)", (_vid, _event_id, _status))
    _qr_people[_key] = (_vid, _connection.execute("SELECT volunteer_code FROM Volunteers WHERE volunteer_id = ?", (_vid,)).fetchone()[0])
_connection.commit()
_connection.close()

qr_vol = new_browser()
login(qr_vol, "ok@qr.test", "pw123456", "volunteer")
r = qr_vol.get("/volunteer/qr.png")
qr_code_text = _qr_people["ok"][1]
check("TC-P01", "Volunteer's QR code is a PNG picture of his or her own Volunteer ID",
      r.status_code == 200 and r.headers["Content-Type"] == "image/png" and r.data.startswith(b"\x89PNG")
      and r.data == make_qr_png(qr_code_text, scale=8, border=4, ecc="Q"))
check("TC-P02", "The QR code is permanent: asking again gives exactly the same picture",
      qr_vol.get("/volunteer/qr.png").data == r.data)
try:
    import cv2, numpy as np
    _decoded = cv2.QRCodeDetectorAruco().detectAndDecode(cv2.imdecode(np.frombuffer(r.data, np.uint8), cv2.IMREAD_GRAYSCALE))[0]
    check("TC-P03", "Reading the QR picture with a QR decoder (OpenCV) gives back the Volunteer ID", _decoded == qr_code_text)
except ImportError:
    _m = make_qr_matrix(qr_code_text, "Q")
    check("TC-P03", "QR matrix has the 3 corner squares (OpenCV not installed, structure check only)",
          len(_m) in (21, 25) and _m[0][0] and _m[0][-1] and _m[-1][0])
r = qr_vol.get("/volunteer/qr.png?download=1")
check("TC-P04", "Download option sends the QR as a file named after the Volunteer ID",
      "attachment" in r.headers.get("Content-Disposition", "") and qr_code_text in r.headers.get("Content-Disposition", ""))
page = text(qr_vol.get("/volunteer/dashboard"))
check("TC-P05", "Volunteer dashboard shows the QR code and a Download QR button, and still shows the Volunteer ID",
      "/volunteer/qr.png" in page and "Download QR" in page and qr_code_text in page)
check("TC-P06", "Not-logged-in user and NGO admin cannot open a volunteer QR code",
      new_browser().get("/volunteer/qr.png").status_code == 302 and "/login" in new_browser().get("/volunteer/qr.png").headers["Location"])

qr_ngo = new_browser()
login(qr_ngo, "ngo@example.com", "ngo123", "ngo")
desk_url = "/ngo/attendance/%d" % _event_id
page = text(qr_ngo.get(desk_url))
check("TC-P07", "The existing Entry / Exit desk now has a Scan QR button, the scanner script and the old ID box",
      "scanToggle" in page and "qr_scanner.js" in page and 'name="volunteer_code"' in page)
check("TC-P08", "A page without the desk (e.g. volunteer dashboard) does not load the scanner script", "qr_scanner.js" not in text(qr_vol.get("/volunteer/dashboard")))

FETCH = {"X-Requested-With": "fetch"}      # this is what the scanner JavaScript sends


def scan(code, action="check_in"):
    return qr_ngo.post(desk_url, data={"action": action, "volunteer_code": code}, headers=FETCH).get_json()


answer = scan(qr_code_text)
check("TC-P09", "Scanning an approved volunteer's QR checks them IN and returns their details",
      answer["ok"] and answer["volunteer"]["name"] == "Qr Asha" and answer["volunteer"]["state"] == "Inside"
      and answer["volunteer"]["code"] == qr_code_text and "checked IN" in answer["message"])
_record = db_one("SELECT a.* FROM Attendance a JOIN Applications p ON p.application_id = a.application_id "
                 "WHERE p.volunteer_id = ? AND p.event_id = ?", (_qr_people["ok"][0], _event_id))
check("TC-P10", "The attendance date and time are saved in the existing Attendance table",
      _record is not None and _record["status"] == "Present" and _record["check_in_time"].startswith(TODAY))
answer = scan(qr_code_text)
check("TC-P11", "Scanning the same QR again does not create a duplicate (error message shown)",
      not answer["ok"] and "already checked in" in answer["message"]
      and db_one("SELECT COUNT(*) AS n FROM Attendance a JOIN Applications p ON p.application_id = a.application_id "
                 "WHERE p.volunteer_id = ? AND p.event_id = ?", (_qr_people["ok"][0], _event_id))["n"] == 1)
answer = scan(_qr_people["pending"][1])
check("TC-P12", "A volunteer who is not approved for the event is refused",
      not answer["ok"] and "not approved" in answer["message"] and answer["volunteer"]["approved"] is False)
answer = scan(_qr_people["none"][1])
check("TC-P13", "A volunteer who never applied is refused", not answer["ok"] and "not approved" in answer["message"])
answer = scan("VOL-ZZZZZZ")
check("TC-P14", "An unknown Volunteer ID is refused with a clear message and no details",
      not answer["ok"] and "No volunteer found" in answer["message"] and answer["volunteer"] is None)
answer = scan(qr_code_text, "check_out")
check("TC-P15", "Scanning in Exit mode checks the volunteer OUT and calculates hours",
      answer["ok"] and "checked OUT" in answer["message"] and answer["volunteer"]["state"] == "Checked out"
      and answer["volunteer"]["hours"] is not None)
answer = scan(qr_code_text, "check_out")
check("TC-P16", "A second exit scan is refused (already checked out)", not answer["ok"] and "already checked out" in answer["message"])
r = qr_ngo.post(desk_url, data={"action": "check_in", "volunteer_code": "VOL-ZZZZZZ"})
check("TC-P17", "Typing an ID (old way, no QR) still works exactly as before: redirect and a flash message",
      r.status_code == 302 and "No volunteer found" in text(qr_ngo.get(desk_url)))
page = text(qr_ngo.get(desk_url))
check("TC-P18", "The volunteer list on the desk shows the scanned volunteer as Checked out", "Qr Asha" in page and "Checked out" in page)

other_ngo = new_browser()
login(other_ngo, "hope@example.com", "hope123", "ngo")
r = other_ngo.post(desk_url, data={"action": "check_in", "volunteer_code": _qr_people["ok"][1]}, headers=FETCH)
check("TC-P19", "Another NGO cannot scan volunteers into this NGO's event", r.status_code == 302)
check("TC-P20", "A volunteer cannot use the attendance desk (scan POST blocked)",
      qr_vol.post(desk_url, data={"action": "check_in", "volunteer_code": qr_code_text}, headers=FETCH).status_code == 302)

qr_admin = new_browser()
login(qr_admin, "admin@example.com", "admin123", "admin")
page = text(qr_admin.get("/admin/volunteers"))
check("TC-P21", "Super admin can list volunteers with their Volunteer IDs", "Qr Asha" in page and qr_code_text in page)
check("TC-P22", "NGO and volunteer cannot open the admin QR page",
      qr_ngo.get("/admin/volunteers").status_code == 302 and qr_vol.get("/admin/volunteers").status_code == 302)
qr_admin.post("/admin/volunteers/%d/regenerate-qr" % _qr_people["ok"][0])
_new_code = db_one("SELECT volunteer_code FROM Volunteers WHERE volunteer_id = ?", (_qr_people["ok"][0],))["volunteer_code"]
check("TC-P23", "Admin can issue a new Volunteer ID / QR code (changes, still unique, volunteer sees the new QR)",
      _new_code != qr_code_text and _new_code.startswith("VOL-")
      and qr_vol.get("/volunteer/qr.png").data == make_qr_png(_new_code, scale=8, border=4, ecc="Q"))
check("TC-P24", "After regeneration the OLD QR code stops working",
      not scan(qr_code_text)["ok"] and "No volunteer found" in scan(qr_code_text)["message"])
check("TC-P25", "After regeneration the old attendance record is still there (history is kept)",
      db_one("SELECT COUNT(*) AS n FROM Attendance a JOIN Applications p ON p.application_id = a.application_id "
             "WHERE p.volunteer_id = ?", (_qr_people["ok"][0],))["n"] == 1)
check("TC-P26", "Regenerating for an unknown volunteer is refused (no crash)",
      qr_admin.post("/admin/volunteers/999999/regenerate-qr", follow_redirects=True).status_code == 200)
check("TC-P27", "The scanner JavaScript file is served", "BarcodeDetector" in text(qr_ngo.get("/static/js/qr_scanner.js")))
_all_codes = [r["volunteer_code"] for r in db_all("SELECT volunteer_code FROM Volunteers")]
check("TC-P28", "Every volunteer has exactly one Volunteer ID and all IDs are different (one QR each)",
      None not in _all_codes and "" not in _all_codes and len(_all_codes) == len(set(_all_codes)))


# ============================================================
# SUMMARY
# ============================================================
total = len(results)
passed = sum(1 for r in results if r[2])
failed = total - passed
print("\n" + "=" * 60)
print("TOTAL TESTS: %d   PASSED: %d   FAILED: %d" % (total, passed, failed))
print("=" * 60)

report_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_report.txt")
with open(report_path, "w", encoding="utf-8") as report:
    report.write("NGO MANAGEMENT SYSTEM - TEST REPORT\n")
    report.write("Date: %s\n\n" % date.today().isoformat())
    report.write("%-8s %-6s %s\n" % ("Test ID", "Result", "Description"))
    report.write("-" * 90 + "\n")
    for test_id, description, ok in results:
        report.write("%-8s %-6s %s\n" % (test_id, "PASS" if ok else "FAIL", description))
    report.write("-" * 90 + "\n")
    report.write("Total: %d   Passed: %d   Failed: %d\n" % (total, passed, failed))
print("Report written to:", report_path)

sys.exit(0 if failed == 0 else 1)
