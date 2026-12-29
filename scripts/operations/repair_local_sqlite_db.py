"""Non-destructive repair & hygiene utility for Aegis Protocol local SQLite databases.

Dry-run by default. When --apply is passed, creates a timestamped backup copy
before removing legacy NULL-id/NULL-text ghost rows, enabling WAL mode, adding
secondary indexes, setting PRAGMA user_version = 1, and running integrity_check.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import sys


def inspect_database(db_path: Path) -> dict:
    with closing(sqlite3.connect(str(db_path))) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        null_claims = 0
        total_claims = 0
        if "claims" in tables:
            total_claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            null_claims = conn.execute(
                "SELECT COUNT(*) FROM claims WHERE id IS NULL OR claim_text IS NULL OR claim_hash IS NULL"
            ).fetchone()[0]
        indexes = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall())
    return {
        "path": str(db_path),
        "size_bytes": db_path.stat().st_size,
        "integrity_check": integrity,
        "journal_mode": journal_mode,
        "user_version": user_version,
        "total_claims": total_claims,
        "corrupt_null_claims": null_claims,
        "indexes": indexes,
    }


def repair_database(db_path: Path, apply: bool = False) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    before = inspect_database(db_path)
    if not apply:
        return {"mode": "dry_run", "before": before, "backup_path": None}

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = db_path.with_name(f"{db_path.name}.bak.{ts}")
    shutil.copy2(db_path, backup_path)

    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        deleted_ghosts = 0
        if "claims" in tables:
            cur = conn.execute("DELETE FROM claims WHERE id IS NULL OR claim_text IS NULL OR claim_hash IS NULL")
            deleted_ghosts = cur.rowcount
            conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_created_at ON claims(created_at DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status)")
        if "evidence" in tables:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_evidence_claim_id ON evidence(claim_id)")
        if "investigation_reports" in tables:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_investigation_reports_created_at "
                "ON investigation_reports(created_at DESC)"
            )
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
        conn.execute("VACUUM")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")

    after = inspect_database(db_path)
    return {
        "mode": "applied",
        "backup_path": str(backup_path),
        "deleted_ghost_rows": deleted_ghosts,
        "before": before,
        "after": after,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or safely repair an Aegis SQLite database.")
    parser.add_argument(
        "--db",
        default=str(Path(__file__).resolve().parents[2] / "backend" / "data" / "aegis_local.db"),
        help="Path to SQLite database file.",
    )
    parser.add_argument("--apply", action="store_true", help="Create backup and apply repair mutations.")
    args = parser.parse_args(argv)

    import json
    result = repair_database(Path(args.db), apply=args.apply)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
