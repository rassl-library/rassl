"""SQLite storage. One file, data/library.db, holds the whole library."""
import json
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("RASSL_DATA", ROOT / "data"))

BOOK_FIELDS = ["title", "subtitle", "author", "publisher", "place", "year", "edition", "volume",
               "language", "isbn", "subject", "call_number", "shelf", "notes"]
MEMBER_FIELDS = ["name", "type", "nic", "address", "phone", "email", "joined", "expires", "status", "notes"]

DEFAULTS = {
    "accession_prefix": "RAS-", "accession_next": "1",
    "member_prefix": "M-", "member_next": "1",
    "member_types": "Ordinary, Life, Student, Honorary, Institutional",
    "loan_days": "14", "max_loans": "3",
    "auto_accept": "1", "keep_covers": "thumb",
    "online_check": "1", "ai_model": "gemini-flash-lite-latest",
    "github_repo": "rassl-library/rassl", "github_branch": "main", "github_path": "docs/data",
    "auto_publish": "1", "publish_covers": "1", "backup_folder": "",
    "card_back": "If found, please return this card to the Royal Asiatic Society of Sri Lanka.",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY, accession TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL DEFAULT '', subtitle TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
  publisher TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '', year TEXT NOT NULL DEFAULT '',
  edition TEXT NOT NULL DEFAULT '', volume TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT '',
  isbn TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', call_number TEXT NOT NULL DEFAULT '',
  shelf TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  reference_only INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','lost','withdrawn','deleted')),
  -- stage: processing (photos not read yet), review (needs a person), done
  stage TEXT NOT NULL DEFAULT 'done' CHECK(stage IN('processing','review','done')),
  edited INTEGER NOT NULL DEFAULT 0,          -- a person has typed in this record
  online TEXT NOT NULL DEFAULT 'none',        -- none, pending, found, missing
  ai TEXT NOT NULL DEFAULT 'none',            -- none, pending, done
  isbn_source TEXT NOT NULL DEFAULT '',       -- barcode, text, typed
  verified_by TEXT NOT NULL DEFAULT '',
  ocr_text TEXT NOT NULL DEFAULT '', guess TEXT NOT NULL DEFAULT '{}', suggestions TEXT NOT NULL DEFAULT '[]',
  images TEXT NOT NULL DEFAULT '{}', search TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS books_stage ON books(stage);
CREATE INDEX IF NOT EXISTS books_isbn ON books(isbn);
CREATE TABLE IF NOT EXISTS members(
  id INTEGER PRIMARY KEY, member_no TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT '', nic TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', joined TEXT NOT NULL DEFAULT '',
  expires TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','suspended','left')),
  notes TEXT NOT NULL DEFAULT '', photo TEXT NOT NULL DEFAULT '', card_issued TEXT NOT NULL DEFAULT '',
  search TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS loans(
  id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES books(id),
  member_id INTEGER NOT NULL REFERENCES members(id),
  issued_at TEXT NOT NULL, due TEXT NOT NULL, returned_at TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_loan ON loans(book_id) WHERE returned_at IS NULL;
CREATE INDEX IF NOT EXISTS loans_member ON loans(member_id);
CREATE TABLE IF NOT EXISTS public_covers(key TEXT PRIMARY KEY);   -- photos already on the website
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
"""


def now():
    return datetime.now().isoformat(timespec="seconds")


def today():
    return datetime.now().date().isoformat()


def norm(s):
    """Fold for searching. Mahāvaṃsa becomes mahavamsa; Sinhala and Tamil vowel signs are kept."""
    s = unicodedata.normalize("NFD", str(s or "")).casefold()
    s = re.sub("[\u0300-\u036f\u200b-\u200d]", "", s)
    s = unicodedata.normalize("NFC", s)
    s = re.sub("['’`]", "", s)
    out = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in s)
    return " ".join(out.split())


def connect():
    c = sqlite3.connect(DATA / "library.db", timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


@contextmanager
def tx():
    """A write transaction: all of it is saved, or none of it."""
    c = connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        yield c
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def rows(sql, args=()):
    c = connect()
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def row(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def init():
    for d in ("covers", "members", "backups"):
        (DATA / d).mkdir(parents=True, exist_ok=True)
    c = connect()
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    c.close()


def setting(k):
    r = row("SELECT v FROM settings WHERE k=?", (k,))
    return r["v"] if r else DEFAULTS.get(k, "")


def set_setting(c, k, v):
    c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def audit(c, action, detail=""):
    c.execute("INSERT INTO audit(at,action,detail) VALUES(?,?,?)", (now(), action, detail))


def next_number(c, kind):
    """Next free accession or member number. Call inside a transaction."""
    table, col = {"accession": ("books", "accession"), "member": ("members", "member_no")}[kind]
    get = lambda k: (c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone() or [DEFAULTS[k]])[0]
    prefix, n = get(kind + "_prefix"), int(get(kind + "_next"))
    while c.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (f"{prefix}{n:05d}",)).fetchone():
        n += 1
    set_setting(c, kind + "_next", n + 1)
    return f"{prefix}{n:05d}"


def save_book(c, book_id, values):
    """Write columns on a book and keep its search text in step."""
    values = {**values, "updated_at": now()}
    c.execute(f"UPDATE books SET {','.join(k + '=?' for k in values)} WHERE id=?", (*values.values(), book_id))
    b = c.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    text = norm(" ".join(b[f] for f in ["accession", *BOOK_FIELDS]))
    c.execute("UPDATE books SET search=? WHERE id=?", (text, book_id))


def add_book(c, values, accession=None):
    acc = accession or next_number(c, "accession")
    t = now()
    i = c.execute("INSERT INTO books(accession,created_at,updated_at) VALUES(?,?,?)", (acc, t, t)).lastrowid
    save_book(c, i, values)
    return i, acc


def save_member(c, member_id, values):
    if values:
        c.execute(f"UPDATE members SET {','.join(k + '=?' for k in values)} WHERE id=?", (*values.values(), member_id))
    m = c.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
    c.execute("UPDATE members SET search=? WHERE id=?",
              (norm(" ".join(m[f] for f in ["member_no", "name", "nic", "phone", "email"])), member_id))


# Secrets stay in their own file so that backups and exports never carry them.
def secrets():
    try:
        return json.loads((DATA / "secrets.json").read_text())
    except FileNotFoundError:
        return {}


def save_secrets(**kw):
    s = {k: v for k, v in {**secrets(), **kw}.items() if v}
    tmp = DATA / "secrets.tmp"
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(s))
    tmp.replace(DATA / "secrets.json")
