"""
migrate_two_stage.py - upgrades your SQLite database (ngo.db) for the TWO-STAGE application system.

    python migrate_two_stage.py                 upgrades ngo.db in this folder
    python migrate_two_stage.py other_file.db   upgrades another SQLite file

What it does (the same steps as two_stage_migration.sql, written for SQLite):
  1. makes a backup copy of the database  (ngo_backup_before_two_stage_<date>.db)
  2. adds  Events.backup_opened_on
  3. rebuilds Applications with the new statuses (Backup Pending / Backup Approved /
     Backup Rejected / Promoted) and the new columns (is_backup, reviewed_on, promoted_on,
     replaces_application_id)
  4. opens the backup stage of events that are already full
  5. checks that no application / attendance row was lost
It is safe to run again: when the database is already upgraded it only says so.
(python app.py also does this automatically, so running this script is optional.)
"""
import os
import shutil
import sqlite3
import sys
from datetime import datetime

import database


def count_rows(path):
    connection = sqlite3.connect(path)
    try:
        return {table: connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in ("Applications", "Attendance", "Events", "Volunteers")}
    finally:
        connection.close()


def is_upgraded(path):
    connection = sqlite3.connect(path)
    try:
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'Applications'").fetchone()
        columns = [row[1] for row in connection.execute("PRAGMA table_info(Events)").fetchall()]
        return sql is not None and "Backup Pending" in sql[0] and "backup_opened_on" in columns
    finally:
        connection.close()


def main():
    path = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else database.DATABASE_PATH
    if not os.path.exists(path):
        print("Database not found:", path)
        print("Nothing to upgrade. A new ngo.db is created with the two-stage tables when you run: python app.py")
        return 1

    if is_upgraded(path):
        print("Already upgraded - nothing to do:", path)
        return 0

    before = count_rows(path)
    backup_path = os.path.join(os.path.dirname(path),
                               "ngo_backup_before_two_stage_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".db")
    shutil.copy2(path, backup_path)
    print("Backup saved:", backup_path)

    database.DATABASE_PATH = path                      # run the migration on THIS file
    connection = database.get_db_connection()
    try:
        database.add_backup_volunteer_stage(connection)
        connection.commit()
    finally:
        connection.close()

    after = count_rows(path)
    connection = sqlite3.connect(path)
    broken = connection.execute("PRAGMA foreign_key_check").fetchall()
    connection.close()

    print("Rows before:", before)
    print("Rows after :", after)
    if before != after or broken or not is_upgraded(path):
        print("PROBLEM: something does not match. Your original data is in the backup file above.")
        return 1
    print("Done. Two-stage upgrade applied and checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
