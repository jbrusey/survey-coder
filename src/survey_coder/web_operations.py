"""Maintainer diagnostics, log alerts and complete SQLite backup/restore."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import sqlite3

logger = logging.getLogger(__name__)


def report_alerts(snapshot: dict, previous: set[str]) -> set[str]:
    """Log transitions once; the deployment log collector delivers alerts."""
    active = {f"run_delayed:{job['run_id']}" for job in snapshot["jobs"] if job["delayed"]}
    if snapshot.get("database_unavailable"):
        active.add("database_unavailable")
    if not snapshot["worker_healthy"]:
        active.add("worker_unavailable")
    for event in sorted(active - previous):
        logger.error("Survey Coder operational alert: %s", event)
    for event in sorted(previous - active):
        logger.warning("Survey Coder operational recovery: %s", event)
    return active


def copy_database(source: Path, destination: Path, *, restore: bool = False):
    """Consistent online backup, or restore to a new path; never overwrite a database."""
    if not source.is_file():
        raise ValueError("Source database does not exist.")
    # Reserve the destination with private permissions before SQLite opens it.
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    try:
        with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as original:
            if original.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Source database failed its integrity check.")
            required = {"users", "runs", "files", "coding_jobs", "coding_rows"}
            tables = {row[0] for row in original.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required <= tables:
                raise ValueError("Source is not a Survey Coder database.")
            with sqlite3.connect(destination) as copied:
                original.backup(copied)
                if copied.execute("PRAGMA quick_check").fetchone()[0] != "ok" or copied.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Copied database failed its integrity check.")
                if restore:
                    # Revoke old sessions and fence workers from the saved deployment.
                    copied.execute("DELETE FROM sessions")
                    if "worker_health" in tables:
                        copied.execute("DELETE FROM worker_health")
                    copied.execute("UPDATE coding_jobs SET lease_owner = NULL, lease_until = 0")
    except BaseException:
        destination.unlink()
        raise
