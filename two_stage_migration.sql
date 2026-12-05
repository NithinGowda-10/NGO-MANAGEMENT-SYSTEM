-- ============================================================
-- TWO-STAGE VOLUNTEER APPLICATION - database changes (SQLite)
--
-- This file is plain SQLite SQL, for explaining the changes. Run it ONLY ONCE on a database that has not been
-- upgraded yet (the ALTER TABLE below fails if the column already exists). The safe way to upgrade is
--     python migrate_two_stage.py      (makes a backup first, checks the result, can be run again)
--
-- You do NOT have to run this file by hand: database.py runs the same steps
-- automatically the next time you start  python app.py  (safe to run many times,
-- all your existing events, applications and attendance are kept).
-- It is given here so you can show / explain the changes in your report.
-- ============================================================

-- 1) Events: remember when the backup stage opened (NULL = main stage still running)
ALTER TABLE Events ADD COLUMN backup_opened_on TEXT;

-- 2) Applications: new statuses and new columns.
--    SQLite cannot edit a CHECK rule in place, so the table is rebuilt.
PRAGMA foreign_keys = OFF;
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
    is_backup       INTEGER NOT NULL DEFAULT 0,   -- 1 = applied in the backup stage
    reviewed_on     TEXT,                         -- when the NGO approved / rejected
    promoted_on     TEXT,                         -- when a backup became a main volunteer
    replaces_application_id INTEGER,              -- the withdrawn main application it replaced
    UNIQUE (volunteer_id, event_id),              -- still no duplicate applications
    FOREIGN KEY (volunteer_id) REFERENCES Volunteers(volunteer_id) ON DELETE CASCADE,
    FOREIGN KEY (event_id)     REFERENCES Events(event_id)         ON DELETE CASCADE
);
INSERT INTO Applications_new (application_id, volunteer_id, event_id, status, applied_on, withdrawn_on, withdraw_reason)
    SELECT application_id, volunteer_id, event_id, status, applied_on, withdrawn_on, withdraw_reason FROM Applications;
DROP TABLE Applications;
ALTER TABLE Applications_new RENAME TO Applications;
COMMIT;
PRAGMA foreign_keys = ON;

-- 3) Events that were already full before the upgrade open their backup stage now
UPDATE Events SET backup_opened_on = CURRENT_TIMESTAMP
WHERE backup_opened_on IS NULL
  AND volunteers_required <= (SELECT COUNT(*) FROM Applications AS a
                              WHERE a.event_id = Events.event_id AND a.status IN ('Approved', 'Promoted'));

-- No new table is needed: Attendance still links to Applications.application_id, so a promoted
-- backup volunteer gets attendance / hours through the SAME table and the same Entry / Exit desk.
