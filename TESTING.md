# Testing - NGO Management System

**Method:** (1) automatic tests with `python test_app.py` (370 test cases,
temporary database), and (2) manual testing in the browser using the steps
below. **Result: 331 of 331 automatic tests passed.**

## Test summary

| Group | Area | Cases | Result |
|---|---|---|---|
| A | Public pages | 7 | Pass |
| B | Registration and validation | 12 | Pass |
| C | Common login / logout | 10 | Pass |
| D | Role-based access control | 6 | Pass |
| E | NGO event management | 19 | Pass |
| F | Volunteer browse, search, apply | 13 | Pass |
| G | Approve / reject / withdraw (incl. withdraw after approval) | 23 | Pass |
| H | Volunteer ID, entry/exit attendance and hours | 36 | Pass |
| I | Dashboards, reports, profiles | 9 | Pass |
| J | Security and database integrity | 8 | Pass |
| K | Donor module (register, login, donate, dashboard, NGO side) | 27 | Pass |
| L | Change password (all three roles) | 18 | Pass |
| M | Email verification and forgot password | 64 | Pass |
| N | Super admin and NGO verification | 44 | Pass |
| O | Volunteer certificates (event and hours milestones, verification) | 46 | Pass |
| P | QR-code attendance (QR image, scan check-in/out, validation, admin regenerate) | 28 | Pass |
| | **Total** | **359** | **359 Pass, 0 Fail** |

The full list (ID, description, PASS/FAIL) is in `test_report.txt` after running the tests.

## Sample test cases (for the review)

| ID | Test | Input | Expected | Actual |
|---|---|---|---|---|
| TC-B02 | Password hashing | Register a volunteer | Database stores a hash, not the password | Pass |
| TC-B03 | Duplicate email | Register same email twice | Second one rejected | Pass |
| TC-C01 | Volunteer login | Valid email/password, role Volunteer | Volunteer Dashboard | Pass |
| TC-C02 | NGO login | Valid email/password, role NGO Admin | NGO Dashboard | Pass |
| TC-C03 | Wrong password | Wrong password | Error message, no login | Pass |
| TC-C04 | Wrong role | Volunteer account with NGO role | Refused | Pass |
| TC-D02 | Access control | Volunteer opens /ngo/dashboard | Blocked | Pass |
| TC-D01 | Access control | Logged-out user opens dashboard | Sent to login | Pass |
| TC-E03 | Event validation | Event with a past date | Rejected | Pass |
| TC-E17 | Ownership | NGO B edits NGO A's event | Blocked | Pass |
| TC-F10 | Duplicate application | Apply to the same event twice | Only 1 application | Pass |
| TC-F06 | SQL injection | `'; DROP TABLE Events;--` in search | Treated as plain text | Pass |
| TC-G08 | Capacity | Approve when event is full | Refused | Pass |
| TC-H03 | Unique Volunteer IDs | All volunteers | No two share an ID | Pass |
| TC-H10 | Attendance date rule | Check in for a future event | Blocked | Pass |
| TC-H15 | ID validation | Empty, unknown, not-approved ID, check-out before check-in | All rejected, nothing saved | Pass |
| TC-H17 | Entry | Enter the ID at entry | Present record with entry time | Pass |
| TC-H19 | Double check-in | Enter the same ID twice at entry | Rejected, one record | Pass |
| TC-H21 | Exit | Enter the ID at exit | Exit time saved, hours calculated | Pass |
| TC-H30 | Finish event | Finish with a volunteer who never came | Marked Absent, 0 hours | Pass |
| TC-H33 | Dashboard update | After entry and exit | Volunteer dashboard shows hours | Pass |
| TC-K11 | Invalid donation amounts | 0, 5, -100, abc, nan, inf, 2000000 | All rejected, nothing saved | Pass |
| TC-K20 | Another donor's data | Donor B opens My Donations | Sees only own donations | Pass |
| TC-M04 | Unverified email | Correct password, email not verified | Sent to the verify page, not logged in | Pass |
| TC-M11 | Code guessing | 5 wrong codes | Code cancelled, even the right code fails | Pass |
| TC-M24 | Forgot password | Real and non-existing email | Same message (no account guessing) | Pass |
| TC-J01 | SQL injection in login | `' OR '1'='1` as email | Not logged in | Pass |
| TC-J03 | Script in name | `<script>` typed in name | Shown as plain text | Pass |
| TC-J07 | Cascade delete | Delete an event | Its applications and attendance deleted | Pass |
| TC-O03 | Certificate eligibility | Absent, still inside (0 hours), pending, unmarked and future events | No certificate offered | Pass |
| TC-O06 | Event certificate | Generate for a Present event with 3.5 hours | Saved with event title, hours and NGO | Pass |
| TC-O08 | Double generate | Click Generate twice | Only one certificate | Pass |
| TC-O10 | Cheating | Someone else's event, a future event, junk form data | Refused, nothing saved | Pass |
| TC-O11 | Hours milestone | 12 hours with one NGO | Bronze ready, Silver not | Pass |
| TC-O17 | Per-NGO hours | 12 h with NGO 1 and 20 h with NGO 2 | Hours are not added across NGOs | Pass |
| TC-O20 | Certificate privacy | Another volunteer / another NGO / a guest opens a certificate | Refused | Pass |
| TC-O32 | Public verification | Real certificate ID typed in lowercase | Shown as genuine, with name, NGO, hours | Pass |
| TC-O37 | Revoked NGO | Issuing NGO loses verification | Verify page shows a warning | Pass |
| TC-O39 | Event deleted later | Delete the event | Certificate stays valid | Pass |

## Manual test steps (browser)

1. Open the home page and check the menu links and featured events.
2. Register a volunteer, log in with role Volunteer, check the dashboard.
3. Browse Events: search, filter, open details, Apply. Check My Applications shows Pending.
4. Log in as an NGO admin in a private window: create an event dated today, check it appears in Browse Events.
5. NGO: Applications, Approve the volunteer's application.
6. NGO: Attendance, Open Desk, choose Entry, type the volunteer's ID, Enter. Later choose Exit, type the ID, Enter.
7. Volunteer dashboard: Completed Events 1 and the hours worked. Attendance & Hours page shows the entry and exit times.
8. NGO dashboard: Attendance Statistics updated. Home page impact hours updated.
9. Donor: register as a donor, log in with role Donor, click Donate to an NGO, donate, and check My Donations. Then log in as the NGO and see the amount on Donations.
10. Click Change Password in the sidebar (any role). Try a wrong current password, then a valid change; log out and log in with the new password.
11. Register a new volunteer: copy the 6-digit code from the terminal, verify the email, then log in. Try Forgot password on the login page.
12. Log out and try to open a dashboard URL directly: you are sent to login.
13. Register a new NGO with a registration number and a PDF certificate. Log in as that NGO: a "Waiting for verification" banner shows and Add Event is blocked.
14. Log in with role Super Admin (`admin@example.com` / `admin123`): NGO Verification, open the NGO, open the certificate, click Verify. The NGO can now create events and they appear for volunteers.
15. Reject an NGO without a reason (refused), then with a reason. Log in as the NGO: the reason is shown on NGO Profile and the documents can be sent again.
16. After step 7, open **My Certificates** as the volunteer: the event is under "Ready to generate". Click Generate, then **Print / Save as PDF** (one A4 landscape page). Copy the Certificate ID.
17. Log out and open **Verify a Certificate** in the footer: paste the ID, it shows "Genuine certificate". Try a wrong ID.
18. Log in as the NGO: **Certificates** lists the new certificate. Record 10 or more hours for one volunteer with that NGO (several events) and check the Bronze milestone appears as ready.

## Manual test: QR attendance (needs a camera)

1. Register a volunteer, log in, open the dashboard: the QR code and **Download QR** are shown. Download it (file `VOL-XXXXXX-QR.png`).
2. As an NGO, create an event **dated today**; as the volunteer apply; as the NGO approve.
3. NGO: Attendance -> that event -> **Scan QR**. Show the QR (phone screen or printout) to the camera in *Entry* mode:
   green card with the volunteer's details, list shows **Inside**.
4. Scan again: red card *already checked in* (no second record). Switch to *Exit* and scan: *checked OUT* with hours.
5. Scan a volunteer who was not approved: red card *not approved*. Scan any other QR (e.g. a website): *not a Volunteer QR code*.
6. Super admin: **Volunteer QR Codes** -> Regenerate QR: the old QR now says *No volunteer found*; the volunteer sees the new QR.
