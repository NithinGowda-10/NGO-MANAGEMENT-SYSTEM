# Testing - NGO Management System

**Method:** (1) automatic tests with `python test_app.py` (285 test cases,
temporary database), and (2) manual testing in the browser using the steps
below. **Result: 285 of 285 automatic tests passed.**

## Test summary

| Group | Area | Cases | Result |
|---|---|---|---|
| A | Public pages | 7 | Pass |
| B | Registration and validation | 12 | Pass |
| C | Common login / logout | 10 | Pass |
| D | Role-based access control | 6 | Pass |
| E | NGO event management | 19 | Pass |
| F | Volunteer browse, search, apply | 13 | Pass |
| G | Approve / reject / withdraw | 12 | Pass |
| H | Volunteer ID, entry/exit attendance and hours | 36 | Pass |
| I | Dashboards, reports, profiles | 9 | Pass |
| J | Security and database integrity | 8 | Pass |
| K | Donor module (register, login, donate, dashboard, NGO side) | 27 | Pass |
| L | Change password (all three roles) | 18 | Pass |
| M | Email verification and forgot password | 64 | Pass |
| N | Super admin and NGO verification | 44 | Pass |
| | **Total** | **285** | **285 Pass, 0 Fail** |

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
