"""The local web app: staff pages and their API. Listens on this computer only."""
import csv
import io
import json
import re
import secrets as rnd
import sqlite3
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, abort, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

from . import backup, cloud, db, extract, ocr, publish, worker

SECRET_KEYS = ["gemini_key", "google_books_key", "github_token"]
SETTINGS = [k for k in db.DEFAULTS if not k.endswith("_next")]
OPEN = {"/api/session", "/api/login"}


class Problem(Exception):
    """Something the person at the screen can fix."""
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def create_app():
    db.init()
    if not db.secrets().get("session_key"):
        db.save_secrets(session_key=rnd.token_hex(32))
    app = Flask(__name__, static_folder=None)
    app.secret_key = db.secrets()["session_key"]
    app.config.update(MAX_CONTENT_LENGTH=2 * 1024 ** 3, SESSION_COOKIE_SAMESITE="Strict", SESSION_COOKIE_HTTPONLY=True)
    routes(app)
    return app


def body():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise Problem("The request was empty.")
    return d


def clean(d, fields):
    return {k: " ".join(str(d[k] or "").split()) if k not in ("notes", "address") else str(d[k] or "").strip()
            for k in fields if k in d}


def photo(file):
    img = cv2.imdecode(np.frombuffer(file.read(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise Problem("That file is not a photo.")
    name = uuid.uuid4().hex + ".jpg"
    return img, name


def book_json(b):
    for k in ("images", "guess", "suggestions"):
        b[k] = json.loads(b[k])
    return b


def whole(d, k, default, low, high):
    try:
        v = int(d.get(k, default))
    except (TypeError, ValueError):
        raise Problem("A number is needed.") from None
    return max(low, min(high, v))


def check_date(v, what):
    if v:
        try:
            date.fromisoformat(v)
        except ValueError:
            raise Problem(f"{what} is not a valid date.") from None


LOAN = """SELECT l.*, b.title, b.accession, b.author, m.name, m.member_no, m.phone FROM loans l
          JOIN books b ON b.id=l.book_id JOIN members m ON m.id=l.member_id """


def routes(app):
    here = Path(__file__).parent / "static"

    @app.before_request
    def guard():
        # Refuse other host names, so a web page elsewhere cannot reach this app through DNS tricks.
        if request.host.rsplit(":", 1)[0] not in ("localhost", "127.0.0.1"):
            abort(403)
        if request.path.startswith("/api/"):
            if request.method != "GET" and request.headers.get("X-Library") != "1":
                abort(403)   # other sites cannot send this header
            if request.path not in OPEN and not session.get("staff"):
                raise Problem("Sign in first.", 401)

    @app.after_request
    def headers(r):
        if request.path == "/static/connect.html":
            # The one page that talks to Google, so it needs wider permissions than the rest
            home = cloud.config().get("authDomain", "")
            r.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' https://apis.google.com; img-src 'self' data:; "
                f"frame-src https://{home}; connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com; frame-ancestors 'none'")
            r.headers["Cache-Control"] = "no-cache"
            return r
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
                                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if request.path.startswith("/api/"):
            r.headers["Cache-Control"] = "no-store"
        else:
            r.headers["Cache-Control"] = "no-cache"
        return r

    @app.errorhandler(Problem)
    def problem(e):
        return jsonify(error=str(e)), e.code

    @app.get("/")
    def home():
        return send_from_directory(here, "index.html")

    @app.get("/static/<path:p>")
    def static_files(p):
        return send_from_directory(here, p)

    # The public catalogue, served from this computer with live data (for a reading-room screen or a check)
    @app.get("/catalogue/")
    def catalogue():
        return send_from_directory(db.ROOT / "docs", "index.html")

    @app.get("/catalogue/data/<name>")
    def catalogue_data(name):
        data = publish.files()[0].get(name) or abort(404)
        return app.response_class(data, mimetype="application/json")

    @app.get("/catalogue/<path:p>")
    def catalogue_files(p):
        return send_from_directory(db.ROOT / "docs", p)

    # ---- signing in
    @app.get("/api/session")
    def get_session():
        return jsonify(staff=bool(session.get("staff")), first_run=not db.secrets().get("password"))

    @app.post("/api/login")
    def login():
        pw = str(body().get("password") or "")
        saved = db.secrets().get("password")
        if not saved:
            if len(pw) < 8:
                raise Problem("Choose a password of at least 8 characters.")
            db.save_secrets(password=generate_password_hash(pw))
        elif not check_password_hash(saved, pw):
            time.sleep(1)
            raise Problem("Wrong password.", 401)
        session["staff"] = True
        return jsonify(ok=True)

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.post("/api/password")
    def password():
        d = body()
        if not check_password_hash(db.secrets()["password"], str(d.get("old") or "")):
            time.sleep(1)
            raise Problem("The present password is wrong.")
        if len(str(d.get("new") or "")) < 8:
            raise Problem("Choose a password of at least 8 characters.")
        db.save_secrets(password=generate_password_hash(d["new"]))
        return jsonify(ok=True)

    # ---- scanning
    @app.post("/api/scan")
    def scan():
        if "front" not in request.files:
            raise Problem("The front cover photo is missing.")
        images = {}
        for kind in ("front", "back", "extra"):
            if kind in request.files:
                img, name = photo(request.files[kind])
                ocr.save_jpeg(db.DATA / "covers" / name, img, 2200)
                images[kind] = name
        with db.tx() as c:
            i, acc = db.add_book(c, {"stage": "processing", "images": json.dumps(images),
                                     **clean(request.form, ["shelf"])})
        worker.wake_ocr.set()
        return jsonify(id=i, accession=acc)

    @app.post("/api/books/<int:i>/photo/<kind>")
    def replace_photo(i, kind):
        if kind not in ("front", "back", "extra") or "photo" not in request.files:
            abort(404)
        img, name = photo(request.files["photo"])
        ocr.save_jpeg(db.DATA / "covers" / name, img, 2200)
        with db.tx() as c:
            b = c.execute("SELECT images,stage,edited FROM books WHERE id=?", (i,)).fetchone() or abort(404)
            images = json.loads(b["images"])
            old = images.get(kind)
            images[kind] = name
            db.save_book(c, i, {"images": json.dumps(images), "stage": "processing",
                                  "edited": int(b["edited"] or b["stage"] == "done")})   # never overwrite settled details
        if old:
            (db.DATA / "covers" / old).unlink(missing_ok=True)
        worker.wake_ocr.set()
        return jsonify(ok=True)

    @app.get("/api/progress")
    def progress():
        n = db.row("""SELECT SUM(stage='processing') reading, SUM(stage='review') review, SUM(stage='done') done,
                      SUM(online='pending') online, COUNT(*) total FROM books WHERE status!='deleted'""")
        recent = db.rows("""SELECT id,accession,title,author,isbn,stage,online,verified_by,images,shelf FROM books
                            WHERE status!='deleted' AND images!='{}' ORDER BY id DESC LIMIT 8""")
        for r in recent:
            r["images"] = json.loads(r["images"])
        return jsonify(counts={k: v or 0 for k, v in n.items()}, recent=recent)

    # ---- books
    @app.get("/api/books")
    def books():
        a = request.args
        where, args = [], []
        for w in db.norm(a.get("q")).split():
            where.append("b.search LIKE ? ESCAPE '\\'")
            args.append(f"%{w}%")
        # An ISBN typed with hyphens is one number, not five words
        full = extract.isbn13(a.get("q", "")) if re.fullmatch(r"[\d\sXx-]{10,20}", a.get("q", "").strip()) else None
        if full:
            where, args = ["b.isbn=?"], [full]
        show = a.get("show", "")
        if show in ("lost", "withdrawn", "deleted"):
            where.append("b.status=?")
            args.append(show)
        else:
            where.append("b.status!='deleted'")
        if show in ("review", "processing"):
            where.append("b.stage=?")
            args.append(show)
        if show == "loan":
            where.append("l.id IS NOT NULL")
        if a.get("language"):
            where.append("b.language=?")
            args.append(a["language"])
        w = " AND ".join(where)
        frm = "FROM books b LEFT JOIN loans l ON l.book_id=b.id AND l.returned_at IS NULL WHERE " + w
        order = {"title": "b.title='', b.title COLLATE NOCASE", "author": "b.author='', b.author COLLATE NOCASE",
                 "shelf": "b.shelf, b.title", "old": "b.id"}.get(a.get("sort"), "b.id DESC")
        size, page = whole(a, "size", 50, 1, 200), whole(a, "page", 0, 0, 10 ** 6)
        return jsonify(total=db.row("SELECT COUNT(*) n " + frm, args)["n"],
                       books=[book_json(b) for b in db.rows(
                           f"SELECT b.*, l.due {frm} ORDER BY {order} LIMIT ? OFFSET ?", (*args, size, page * size))],
                       languages=[r["language"] for r in db.rows(
                           "SELECT DISTINCT language FROM books WHERE language!='' AND status!='deleted' ORDER BY 1")])

    @app.get("/api/books/<int:i>")
    def book(i):
        b = db.row("SELECT * FROM books WHERE id=?", (i,)) or abort(404)
        b["duplicates"] = worker.duplicates(b)
        b["loans"] = db.rows(LOAN + "WHERE l.book_id=? ORDER BY l.id DESC LIMIT 20", (i,))
        return jsonify(book_json(b))

    @app.get("/api/names")
    def names():
        return jsonify({k: [r["v"] for r in db.rows(
            f"SELECT {k} v, COUNT(*) n FROM books WHERE {k}!='' AND status!='deleted' AND stage='done' GROUP BY {k} ORDER BY n DESC LIMIT 3000")]
            for k in ("author", "publisher", "language", "shelf", "subject", "place")})

    def book_values(d):
        v = clean(d, db.BOOK_FIELDS)
        if v.get("isbn"):
            v["isbn"] = extract.isbn13(v["isbn"])
            if not v["isbn"]:
                raise Problem("That ISBN is mistyped: its check digit does not match.")
        if "reference_only" in d:
            v["reference_only"] = int(bool(d["reference_only"]))
        if d.get("status") in ("active", "lost", "withdrawn", "deleted"):
            v["status"] = d["status"]
        return v

    @app.post("/api/books")
    def add_book():
        """With only an ISBN (typed or from a USB barcode scanner) the details are looked up online."""
        d = body()
        v = book_values(d)
        if not v.get("title") and not v.get("isbn"):
            raise Problem("Enter a title or an ISBN.")
        acc = " ".join(str(d.get("accession") or "").split()) or None
        if not v.get("title"):
            if db.setting("online_check") != "1":
                raise Problem("Online checking is off, so a title is needed.")
            v.update(stage="review", online="pending", isbn_source="typed")
        else:
            v.update(edited=1, verified_by="staff")
        try:
            with db.tx() as c:
                i, acc = db.add_book(c, v, acc)
        except sqlite3.IntegrityError:
            raise Problem(f"Accession number {acc} is already used.") from None
        worker.wake_online.set()
        return jsonify(id=i, accession=acc)

    @app.post("/api/books/<int:i>")
    def edit_book(i):
        d = body()
        v = book_values(d)
        acc = " ".join(str(d.get("accession") or "").split())
        try:
            with db.tx() as c:
                b = c.execute("SELECT * FROM books WHERE id=?", (i,)).fetchone() or abort(404)
                if v.get("status", "active") != "active" and v["status"] != b["status"] and v["status"] != "lost" and c.execute(
                        "SELECT 1 FROM loans WHERE book_id=? AND returned_at IS NULL", (i,)).fetchone():
                    raise Problem("This book is on loan. Return it first.")
                if acc:
                    v["accession"] = acc
                if any(k in v for k in db.BOOK_FIELDS):
                    v["edited"] = 1
                if d.get("done"):
                    if not v.get("title", b["title"]):
                        raise Problem("Enter a title before confirming.")
                    v.update(stage="done", verified_by="staff", online="none" if b["online"] == "pending" else b["online"], ai="done")
                db.save_book(c, i, v)
                if v.get("status", b["status"]) != b["status"]:
                    db.audit(c, f"Book marked {v['status']}", f"{b['accession']} {b['title']}")
        except sqlite3.IntegrityError:
            raise Problem(f"Accession number {acc} is already used.") from None
        if d.get("done"):
            worker.shrink(i)
        return jsonify(ok=True)

    @app.post("/api/books/<int:i>/recheck")
    def recheck(i):
        with db.tx() as c:
            db.save_book(c, i, {"online": "pending"})
        worker.wake_online.set()
        return jsonify(ok=True)

    @app.get("/api/image/<folder>/<name>")
    def image(folder, name):
        if folder not in ("covers", "members"):
            abort(404)
        return send_from_directory(db.DATA / folder, name)

    @app.get("/api/barcode/<text>.svg")
    def barcode(text):
        import zxingcpp
        if not 1 <= len(text) <= 40 or not text.isascii():
            abort(404)
        code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.Code128)
        # Without a viewBox the bars would be cropped, not scaled, when the page sets a size
        svg = re.sub(r'<svg width="(\d+)" height="(\d+)"', r'<svg viewBox="0 0 \1 \2" preserveAspectRatio="none" width="\1" height="\2"',
                     code.to_svg(add_quiet_zones=True), count=1)
        return app.response_class(svg, mimetype="image/svg+xml")

    # ---- members
    @app.get("/api/members")
    def members():
        words = db.norm(request.args.get("q")).split()
        w = " AND ".join(["search LIKE ?"] * len(words)) or "1"
        return jsonify(members=db.rows(f"""SELECT *, (SELECT COUNT(*) FROM loans WHERE member_id=members.id AND returned_at IS NULL) loans
                                           FROM members WHERE {w} ORDER BY id DESC LIMIT 300""", [f"%{x}%" for x in words]),
                       total=db.row("SELECT COUNT(*) n FROM members")["n"],
                       types=[t.strip() for t in db.setting("member_types").split(",") if t.strip()])

    @app.get("/api/members/<int:i>")
    def member(i):
        m = db.row("SELECT * FROM members WHERE id=?", (i,)) or abort(404)
        m["loans"] = db.rows(LOAN + "WHERE l.member_id=? ORDER BY l.returned_at IS NOT NULL, l.id DESC LIMIT 50", (i,))
        return jsonify(m)

    def save_member(i):
        v = clean(request.form, db.MEMBER_FIELDS)
        if not v.get("name"):
            raise Problem("Enter the member's name.")
        check_date(v.get("joined"), "Joined")
        check_date(v.get("expires"), "Expires")
        if v.get("status", "active") not in ("active", "suspended", "left"):
            raise Problem("Unknown status.")
        no = " ".join((request.form.get("member_no") or "").split())
        old = None
        if request.files.get("photo"):
            img, name = photo(request.files["photo"])
            ocr.save_jpeg(db.DATA / "members" / name, img, 700, 88)
            v["photo"] = name
        try:
            with db.tx() as c:
                if i is None:
                    no = no or db.next_number(c, "member")
                    i = c.execute("INSERT INTO members(member_no,name,created_at) VALUES(?,?,?)", (no, v["name"], db.now())).lastrowid
                    db.audit(c, "Member registered", no)
                else:
                    m = c.execute("SELECT photo FROM members WHERE id=?", (i,)).fetchone() or abort(404)
                    old = m["photo"] if v.get("photo") else None
                    if no:
                        v["member_no"] = no
                db.save_member(c, i, v)
        except sqlite3.IntegrityError:
            raise Problem(f"Member number {no} is already used.") from None
        if old:
            (db.DATA / "members" / old).unlink(missing_ok=True)
        return jsonify(id=i)

    @app.post("/api/members")
    def add_member():
        return save_member(None)

    @app.post("/api/members/<int:i>")
    def edit_member(i):
        return save_member(i)

    @app.post("/api/members/<int:i>/card")
    def card(i):
        with db.tx() as c:
            m = c.execute("SELECT member_no FROM members WHERE id=?", (i,)).fetchone() or abort(404)
            c.execute("UPDATE members SET card_issued=? WHERE id=?", (db.today(), i))
            db.audit(c, "Card printed", m["member_no"])
        return jsonify(ok=True)

    # ---- loans
    @app.get("/api/loans")
    def loans():
        late = "AND l.due<?" if request.args.get("late") else "AND ?!=''"
        return jsonify(loans=db.rows(LOAN + f"WHERE l.returned_at IS NULL {late} ORDER BY l.due LIMIT 1000", (db.today(),)), today=db.today())

    def find(c, table, col, value, what):
        value = " ".join(str(value or "").split())
        extra = " AND status!='deleted'" if table == "books" else ""
        r = c.execute(f"SELECT * FROM {table} WHERE {col}=? COLLATE NOCASE{extra}", (value,)).fetchone()
        if not r:
            raise Problem(f"No {what} has the number “{value}”.")
        return r

    @app.post("/api/issue")
    def issue():
        d = body()
        with db.tx() as c:
            m = find(c, "members", "member_no", d.get("member"), "member")
            b = find(c, "books", "accession", d.get("book"), "book")
            if m["status"] != "active":
                raise Problem(f"{m['name']}'s membership is marked {m['status']}.")
            if m["expires"] and m["expires"] < db.today():
                raise Problem(f"{m['name']}'s membership expired on {m['expires']}. Renew it in Members first.")
            if b["status"] != "active":
                raise Problem(f"{b['accession']} is marked {b['status']}.")
            if b["reference_only"]:
                raise Problem(f"“{b['title']}” is for reading in the library only.")
            n = c.execute("SELECT COUNT(*) FROM loans WHERE member_id=? AND returned_at IS NULL", (m["id"],)).fetchone()[0]
            if n >= int(db.setting("max_loans")):
                raise Problem(f"{m['name']} already has {n} books, which is the limit.")
            due = (date.today() + timedelta(days=int(db.setting("loan_days")))).isoformat()
            try:
                c.execute("INSERT INTO loans(book_id,member_id,issued_at,due) VALUES(?,?,?,?)", (b["id"], m["id"], db.now(), due))
            except sqlite3.IntegrityError:
                raise Problem(f"{b['accession']} is already on loan. Return it first.") from None
        return jsonify(title=b["title"], name=m["name"], due=due)

    def open_loan(c, book):
        b = find(c, "books", "accession", book, "book")
        l = c.execute("SELECT l.*, m.name FROM loans l JOIN members m ON m.id=l.member_id WHERE book_id=? AND returned_at IS NULL", (b["id"],)).fetchone()
        if not l:
            raise Problem(f"{b['accession']} is not on loan.")
        return b, l

    @app.post("/api/return")
    def give_back():
        with db.tx() as c:
            b, l = open_loan(c, body().get("book"))
            c.execute("UPDATE loans SET returned_at=? WHERE id=?", (db.now(), l["id"]))
            if b["status"] == "lost":
                db.save_book(c, b["id"], {"status": "active"})
        return jsonify(title=b["title"], name=l["name"], days_late=max(0, (date.today() - date.fromisoformat(l["due"])).days))

    @app.post("/api/renew")
    def renew():
        with db.tx() as c:
            b, l = open_loan(c, body().get("book"))
            due = (date.today() + timedelta(days=int(db.setting("loan_days")))).isoformat()
            c.execute("UPDATE loans SET due=? WHERE id=?", (due, l["id"]))
        return jsonify(title=b["title"], due=due)

    # ---- admin
    @app.post("/api/firebase")
    def firebase_login():
        try:
            cloud.connect(str(body().get("refresh_token") or ""))
        except cloud.CloudProblem as e:
            raise Problem(str(e)) from None
        with db.tx() as c:
            db.audit(c, "Website connected", cloud.ADMIN)
        worker.wake_publish.set()
        return jsonify(ok=True)

    @app.post("/api/firebase/off")
    def firebase_logout():
        cloud.disconnect()
        return jsonify(ok=True)

    @app.get("/api/admin")
    def admin():
        s = db.secrets()
        sizes = sum(f.stat().st_size for f in (db.DATA / "covers").iterdir())
        backups = sorted((db.DATA / "backups").glob("library-*.zip"))
        return jsonify(
            settings={k: db.setting(k) for k in SETTINGS}, keys={k: bool(s.get(k)) for k in SECRET_KEYS},
            counts={**db.row("SELECT COUNT(*) books, SUM(stage='review') review, SUM(status='lost') lost FROM books WHERE status!='deleted'"),
                    **db.row("SELECT COUNT(*) members FROM members"),
                    **db.row("SELECT COUNT(*) loans, SUM(due<?) late FROM loans WHERE returned_at IS NULL", (db.today(),))},
            firebase={"set_up": bool(cloud.config()), "connected": cloud.connected(), "account": cloud.ADMIN},
            ai_waiting=db.row("SELECT COUNT(*) n FROM books WHERE ai='pending' AND status!='deleted'")["n"],
            covers_mb=round(sizes / 1e6), folder=str(db.DATA), tesseract=ocr.tesseract_langs(), problems=worker.state,
            last_backup=backups[-1].stem[8:] if backups else "", published_at=db.setting("published_at"),
            log=db.rows("SELECT at,action,detail FROM audit ORDER BY id DESC LIMIT 40"))

    @app.post("/api/settings")
    def settings():
        d = body()
        v = {k: str(d[k] or "").strip() for k in SETTINGS if k in d}
        for k in ("loan_days", "max_loans"):
            if k in v and not (v[k].isdigit() and 1 <= int(v[k]) <= 3650):
                raise Problem("Loan days and the loan limit must be whole numbers above zero.")
        if v.get("github_repo") and not re.fullmatch(r"[\w.-]+/[\w.-]+", v["github_repo"]):
            raise Problem("Write the GitHub repository as owner/name.")
        if v.get("ai_model") and not re.fullmatch(r"[\w.-]+", v["ai_model"]):
            raise Problem("That is not a model name.")
        if v.get("backup_folder") and not Path(v["backup_folder"]).is_dir():
            raise Problem("The second backup folder does not exist on this computer.")
        keys = {k: str(d[k] or "").strip() for k in SECRET_KEYS if k in d}
        if keys:
            db.save_secrets(**keys)
        with db.tx() as c:
            for k, x in v.items():
                db.set_setting(c, k, x)
            db.audit(c, "Settings changed", ", ".join([*v, *keys]))
        worker.wake_online.set()
        return jsonify(ok=True)

    @app.post("/api/publish")
    def do_publish():
        try:
            return jsonify(publish.push(force=True))
        except RuntimeError as e:
            raise Problem(str(e)) from None

    @app.get("/api/export/<what>.csv")
    def export(what):
        if what == "books":
            cols, data = ["accession", *db.BOOK_FIELDS, "reference_only", "status", "stage"], db.rows("SELECT * FROM books WHERE status!='deleted' ORDER BY id")
        elif what == "members":
            cols, data = ["member_no", *db.MEMBER_FIELDS, "card_issued"], db.rows("SELECT * FROM members ORDER BY id")
        elif what == "loans":
            cols, data = ["accession", "title", "member_no", "name", "issued_at", "due", "returned_at"], db.rows(LOAN + "ORDER BY l.id")
        else:
            abort(404)
        f = io.StringIO()
        w = csv.writer(f)
        w.writerow(cols)
        for r in data:
            # A leading = + - @ would run as a formula in Excel
            w.writerow([("'" + str(r[c]) if str(r[c] or "")[:1] in "=+-@" and r[c] else r[c]) for c in cols])
        return app.response_class("\ufeff" + f.getvalue(), mimetype="text/csv",
                                  headers={"Content-Disposition": f"attachment; filename={what}-{db.today()}.csv"})

    @app.post("/api/import")
    def import_books():
        raw = (request.files.get("file") or abort(400)).read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Problem("Save the sheet as “CSV UTF-8” in Excel, then try again. Otherwise Sinhala and Tamil letters are lost.") from None
        try:
            dialect = csv.Sniffer().sniff(text[:4000], ",;\t")
        except csv.Error:
            dialect = csv.excel
        r = csv.DictReader(io.StringIO(text), dialect=dialect)
        also = {"accession no": "accession", "accession number": "accession", "acc no": "accession", "book name": "title", "name": "title",
                "authors": "author", "writer": "author", "published": "year", "date": "year", "location": "shelf", "rack": "shelf",
                "call no": "call_number", "call number": "call_number", "class no": "call_number", "category": "subject",
                "vol": "volume", "remarks": "notes", "reference only": "reference_only"}
        names = {}
        for h in r.fieldnames or []:
            k = db.norm((h or "").replace("_", " "))
            k = also.get(k, k.replace(" ", "_"))
            if k in [*db.BOOK_FIELDS, "accession", "reference_only"]:
                names[h] = k
        if "title" not in names.values():
            raise Problem("No “title” column was found in the first row.")
        added, skipped = 0, []
        with db.tx() as c:
            for line, x in enumerate(r, 2):
                v = {names[h]: " ".join(str(t or "").split()) for h, t in x.items() if h in names}
                acc = v.pop("accession", "") or None
                ref = v.pop("reference_only", "").lower() in ("1", "yes", "y", "true")
                if not v.get("title"):
                    skipped.append(f"Row {line}: no title")
                elif acc and c.execute("SELECT 1 FROM books WHERE accession=?", (acc,)).fetchone():
                    skipped.append(f"Row {line}: {acc} is already in the catalogue")
                else:
                    if v.get("isbn"):
                        good = extract.isbn13(v["isbn"])
                        if not good:
                            v["notes"] = f"{v.get('notes', '')} ISBN as imported: {v['isbn']}".strip()
                        v["isbn"] = good or ""
                    db.add_book(c, {**v, "reference_only": int(ref), "edited": 1, "verified_by": "import"}, acc)
                    added += 1
            db.audit(c, "Imported", f"{added} books")
        return jsonify(added=added, skipped=skipped[:50], skipped_count=len(skipped))

    @app.get("/api/backup.zip")
    def get_backup():
        f = db.DATA / "backups" / "download.zip"
        backup.make(f, covers=bool(request.args.get("covers")))
        return send_file(f, as_attachment=True, download_name=f"library-{db.today()}.zip")

    @app.post("/api/restore")
    def restore():
        import zipfile
        f = db.DATA / "backups" / "upload.zip"
        (request.files.get("file") or abort(400)).save(f)
        try:
            backup.restore(f)
        except (ValueError, zipfile.BadZipFile) as e:
            raise Problem(str(e)) from None
        finally:
            f.unlink(missing_ok=True)
        with db.tx() as c:
            db.audit(c, "Restored from backup")
        return jsonify(ok=True)
