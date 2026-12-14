"""Consistent SQLite snapshots, safe to take while the bot is writing."""
import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

KEEP = 14


def _snapshot(db_path: str) -> Path:
    folder = Path(db_path).parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"ggs-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db"
    tmp  = dest.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)

    with closing(sqlite3.connect(db_path, timeout=30)) as src, closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
        check = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if check != "ok":
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Backup failed its integrity check: {check}")
    tmp.rename(dest)

    for old in sorted(folder.glob("ggs-*.db"))[:-KEEP]:
        old.unlink()
    return dest


async def create_backup(db_path: str) -> Path:
    """Snapshot the database into <data>/backups, keeping the most recent KEEP copies."""
    return await asyncio.to_thread(_snapshot, db_path)
