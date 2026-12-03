# NGO Management System

A web platform that connects NGOs, volunteers and donors. NGOs create events, approve
volunteer applications, record attendance and hours using Volunteer IDs, and receive donations.
Volunteers register, browse events, apply, and track their contribution.
Donors register, choose an NGO, donate and track their giving.

**Technology:** Python Flask, SQLite, HTML, CSS, JavaScript (VS Code on Windows)

## Folder structure

```
ngo_management_system/
├── app.py              all routes (pages + logic)
├── database.py         connection, tables, sample data
├── test_app.py         automatic tests (331 checks)
├── requirements.txt    Flask, Werkzeug
├── README.md           this file
├── TESTING.md          test cases for the review
├── templates/          HTML pages (ngo/, volunteer/ and donor/ sub-folders)
└── static/ (css, js, images)
```

## How to run (Windows, VS Code)

```
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
python app.py
```

If PowerShell blocks activation, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Open http://127.0.0.1:5000 in the browser. `ngo.db` is created automatically
with sample data the first time. To reset everything, stop the server, delete
`ngo.db`, and run again.

## Demo accounts

| Role | Email | Password |
|---|---|---|
| NGO Admin | ngo@example.com | ngo123 |
| NGO Admin | hope@example.com | hope123 |
| Volunteer | volunteer@example.com | vol123 |
| Donor | donor@example.com | donor123 |
| Super Admin | admin@example.com | admin123 |

## Run the automatic tests

```
python test_app.py
```
It uses a temporary database (your real data is never touched), prints PASS or
FAIL for every check, and writes `test_report.txt`.

## Main workflow

Volunteer registers -> logs in -> browses events -> applies -> NGO admin logs in
-> approves or rejects -> on the event day types the Volunteer ID at entry and exit
-> volunteer dashboard shows the updated hours.

Donor workflow: donor registers -> logs in -> chooses an NGO -> donates -> the
donor dashboard and the NGO's Donations page both update. (A donation is only
recorded; no real payment gateway is connected, so no money moves.)

## Super admin (NGO verification)

* The **super admin** checks that every NGO is genuine. Log in with role **Super Admin**
  (demo: `admin@example.com` / `admin123`; change the password from the sidebar).
  For a real site set `SUPER_ADMIN_EMAIL` and `SUPER_ADMIN_PASSWORD` before the first start.
* An NGO now registers with its **official registration number** and a **certificate** (PDF, PNG or JPG, max 2 MB).
  The file is checked (type, size and real file content) and saved in `uploads/certificates/`,
  outside the public `static` folder. Only the super admin and that NGO can open it.
* New NGOs start as **Pending**. The super admin opens the NGO (**NGO Verification**), looks at the
  certificate, and clicks **Verify** or **Reject** (a rejection needs a reason, which the NGO sees).
  The page warns if another NGO uses the same registration number or name.
  A verified NGO can also be revoked later.
* Until an NGO is **Verified** it can log in, edit its profile and send its documents again, but it
  **cannot** create or edit events, approve volunteers or use the Entry/Exit desk. Its events are hidden from
  volunteers and its donation page is hidden from donors. Rejecting a verified NGO hides it again.
* When an old `ngo.db` is upgraded, the NGOs already in it are marked **Verified**, so nobody is locked out.

## Volunteer ID attendance (entry / exit)

* Every volunteer gets a **unique Volunteer ID** (for example `VOL-7K3PQ2`) the moment they register.
  It is shown after registration, on the volunteer dashboard, on the profile and on the
  Attendance page. Existing volunteers receive an ID automatically the first time the app starts.
* On the event day the NGO admin opens **Attendance -> Open Desk** for the event, picks **Entry** or
  **Exit**, types the Volunteer ID (lowercase and the `VOL-` part are optional) and presses Enter.
  * **Entry** saves the check-in time and marks the volunteer Present.
  * **Exit** saves the check-out time and calculates `hours_worked` from the two times.
* Only volunteers **approved** for that NGO's event are accepted. Checking in twice, checking out
  before checking in, or checking out twice is rejected with a clear message.
* **Check out everyone inside** is a button for volunteers who forgot the exit scan.
  **Finish event** marks volunteers who never arrived as Absent.
* The desk only works on the event date. Hours, dashboards and reports use the same Attendance
  table as before, so nothing else changes.

## Volunteer certificates (activity and hours)

Volunteers earn certificates from the hours the NGO records at the Entry / Exit desk. There is nothing extra for the
NGO to do: certificates are calculated from the Attendance table.

* **Event certificate (Certificate of Participation)** - one for every event where the volunteer was marked **Present**
  with hours worked (more than 0). It shows the event, its date and the hours worked at that event.
* **Hours milestone (Certificate of Appreciation)** - when a volunteer's total hours with **one NGO** reach
  **10 / 25 / 50 / 100 hours** they can generate a **Bronze / Silver / Gold / Platinum** certificate. Hours are counted
  per NGO (hours with different NGOs are not added together), because the NGO is the one signing. The certificate states
  the milestone (for example "50+ hours"). The milestone sizes are in `CERTIFICATE_TIERS` in `app.py`.
* **Volunteer:** **My Certificates** (sidebar) lists what is ready, the certificates already earned, and the progress to
  the next tier. **Generate** saves the certificate and opens it; **Print / Save as PDF** gives one A4 landscape page.
  The server re-checks eligibility on every click, so nothing can be generated by editing the page.
* **NGO admin:** **Certificates** (sidebar) lists the certificates issued in the NGO's name (search by volunteer, Volunteer ID,
  certificate ID or title) and can open each one. The certificate is signed with the NGO admin's name.
* **Verification:** every certificate has an ID such as `CERT-7K3PQ2XM`. The public page **Verify a Certificate**
  (footer link, `/verify-certificate`) shows the name, NGO, certificate type, hours and date for a real ID, and warns if the
  issuing NGO is no longer verified. It does not show the volunteer's email, phone or Volunteer ID.
* Only events of a **Verified** NGO count. A certificate is saved when generated (title, hours, date), so it stays valid
  even if the event is deleted later. It shows the volunteer's current profile name.
* No extra Python package is needed (the certificate is a print-ready web page). An old `ngo.db` gets the new table
  automatically the next time the app starts.

## Database

9 tables: Volunteers, NGOs, Events, Applications, Attendance, Donors, Donations, EmailCodes, VolunteerCertificates.
Volunteers, NGOs and Donors also have an `email_verified` column. Volunteers have a unique
`volunteer_code`, and Attendance has `check_in_time` and `check_out_time`. NGOs have
`registration_number`, `certificate_file` and `verification_status` (Pending / Verified / Rejected),
and the `SuperAdmins` table holds the super admin login.
If you already have an `ngo.db`, just run the app again: the new tables and columns
and the demo donor are added automatically and your data is kept. Accounts that
already exist are marked as verified, so nobody is locked out.

## Security features

Password hashing, Flask sessions, role-based access control, ownership checks,
parameterized SQL queries, server-side validation, duplicate-application
prevention (UNIQUE constraint), POST-only actions, HTML escaping.

## Email verification and forgot password

* **After registering** (volunteer, NGO or donor) a 6-digit code is emailed. The user
  must enter it on the Verify Email page before they can log in.
* **Forgot password?** on the login page: enter your email and role, receive a 6-digit
  code, then type the code and a new password.
* Codes work for **10 minutes**, allow **5 wrong tries**, and a new code can be requested
  only after **60 seconds**. Only a hash of each code is stored.
* The demo accounts are already verified.

### Where do the emails go?

* **Default (no setup):** nothing is really sent. The email is **printed in the terminal**
  (the VS Code window where `python app.py` is running). Copy the 6-digit code from there.
  This is perfect for the review demo.
* **To send real emails** (for example from Gmail), turn on 2-step verification in the
  Google account, create an **App password**, then set these before starting the app
  (PowerShell):

```
$env:SMTP_HOST = "smtp.gmail.com"
$env:SMTP_PORT = "587"
$env:SMTP_USER = "your.address@gmail.com"
$env:SMTP_PASSWORD = "your-16-letter-app-password"
python app.py
```

### Switch verification off (optional)

```
$env:NGO_REQUIRE_VERIFICATION = "0"
python app.py
```
New accounts are then verified automatically and can log in at once.
## Team Members

- Ravikumar Gowda P V(GitHub: ravikumarcseaiml25-alt)
- Nithin Gowda P(GitHub: NithinGowda-10)
- Manoj Naik R(GitHub: naikmanoj18)
