"""Backups: one zip per day with the database and member photos, optionally copied to a second folder."""
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from . import db


def make(dest, covers=False):
    dest = Path(dest)
    with tempfile.TemporaryDirectory(dir=db.DATA) as t:
        snap = Path(t) / "library.db"
        src, dst = db.connect(), sqlite3.connect(snap)
        src.backup(dst)
        dst.close()
        src.close()
        part = Path(t) / "part.zip"
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "library.db")
            for folder in ["members"] + (["covers"] if covers else []):
                for f in (db.DATA / folder).glob("*.jpg"):
                    z.write(f, f"{folder}/{f.name}", zipfile.ZIP_STORED)
        os.replace(part, dest)
    return dest


def daily():
    f = db.DATA / "backups" / f"library-{db.today()}.zip"
    if not f.exists():
        make(f)
        for old in sorted(f.parent.glob("library-*.zip"))[:-30]:
            old.unlink()
    second = db.setting("backup_folder")
    if second:
        folder = Path(second)
        if not folder.is_dir():
            raise RuntimeError(f"The second backup folder {second} is not there. Is the drive plugged in?")
        if not (folder / f.name).exists():
            shutil.copy2(f, folder / f.name)
    return f


def restore(path):
    """Replace everything with a backup, after saving a copy of the present state."""
    with tempfile.TemporaryDirectory(dir=db.DATA) as t, zipfile.ZipFile(path) as z:
        if "library.db" not in z.namelist():
            raise ValueError("This zip is not a library backup.")
        with z.open("library.db") as i, open(Path(t) / "library.db", "wb") as o:
            shutil.copyfileobj(i, o)
        src = sqlite3.connect(Path(t) / "library.db")
        try:
            ok = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not ok or not {"books", "members", "loans", "settings"} <= tables:
                raise ValueError("The database in this backup is damaged.")
            make(db.DATA / "backups" / f"before-restore-{db.now().replace(':', '')}.zip")
            live = db.connect()
            src.backup(live)
            live.close()
        except sqlite3.DatabaseError:
            raise ValueError("The database in this backup is damaged.") from None
        finally:
            src.close()
        for n in z.namelist():
            p = Path(n)
            if len(p.parts) == 2 and p.parts[0] in ("members", "covers") and p.suffix == ".jpg":
                (db.DATA / p.parts[0] / p.name).write_bytes(z.read(n))
    db.init()
