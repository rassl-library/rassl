"""Background work, so the person scanning never waits: read photos, check online, publish, back up."""
import json
import logging
import threading
import time
from datetime import datetime

from rapidfuzz import fuzz

from . import backup, cloud, db, extract, lookup, ocr, publish

log = logging.getLogger("library")
wake_ocr, wake_online, wake_publish, stop = (threading.Event() for _ in range(4))
state = {"online": "", "ai": "", "publish": ""}   # last problem of each kind, shown in Admin
COPY = ["title", "subtitle", "author", "publisher", "place", "year", "language", "subject"]


def image_paths(images):
    return [db.DATA / "covers" / images[k] for k in ("front", "back", "extra") if images.get(k)]


def duplicates(b):
    """Other copies of the same work already in the catalogue."""
    if b["isbn"]:
        return db.rows("SELECT id,accession,title FROM books WHERE isbn=? AND id!=? AND status!='deleted' LIMIT 5", (b["isbn"], b["id"]))
    if not b["title"]:
        return []
    return db.rows("SELECT id,accession,title FROM books WHERE title=? AND author=? AND volume=? AND id!=? AND status!='deleted' LIMIT 5",
                   (b["title"], b["author"], b["volume"], b["id"]))


def read_photos(book_id):
    b = db.row("SELECT * FROM books WHERE id=?", (book_id,))
    images = json.loads(b["images"])
    isbn, source, lines = None, "", {}
    for k in ("front", "back", "extra"):
        if images.get(k):
            img = ocr.load(db.DATA / "covers" / images[k])
            if img is None:
                raise ValueError(f"The {k} photo could not be opened")
            code = ocr.barcode_isbn(img)
            if code:
                isbn, source = isbn or code, "barcode"
            lines[k] = ocr.read(img)
    text = "\n".join(l["text"] for k in lines for l in lines[k])
    if not isbn:
        isbn = extract.find_isbn(text)
        source = "text" if isbn else ""
    g = extract.guess(lines.get("front", []), lines.get("back", []) + lines.get("extra", []))
    if isbn:
        g["isbn"] = isbn
    with db.tx() as c:
        cur = c.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if cur["images"] != b["images"] or cur["stage"] != "processing":
            return   # another page was photographed meanwhile; it stays queued and is read again
        new = {"ocr_text": text, "guess": json.dumps(g), "isbn_source": source, "suggestions": "[]",
               "online": "pending" if g and db.setting("online_check") == "1" else "none", "ai": "none",
               "stage": "review"}
        if not cur["edited"]:
            new.update(g)
        db.save_book(c, book_id, new)


def check_online(book_id):
    b = db.row("SELECT * FROM books WHERE id=?", (book_id,))
    typed = b["isbn_source"] == "typed"
    found, state["catalogues"] = lookup.check(
        b["isbn"], b["title"], b["author"], b["ocr_text"], () if typed else extract.other_isbns(b["ocr_text"]))
    dup = duplicates(b)
    best = found[0] if found else None
    # Sure enough to file without a person: barcode or typed ISBN, a record for it, and the cover agrees.
    sure = bool(best and best["by_isbn"] and (typed or (b["isbn_source"] == "barcode" and best["score"] >= .5)))
    with db.tx() as c:
        cur = c.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if cur["online"] != "pending" or cur["images"] != b["images"]:
            return
        new = {"online": "found" if found else "missing", "suggestions": json.dumps(found)}
        if cur["stage"] == "review" and not cur["edited"]:
            if sure:
                new.update({k: best[k] for k in COPY if best.get(k)})
                if db.setting("auto_accept") == "1" and not dup and new.get("title") and new.get("author"):
                    new.update(stage="done", verified_by=best["source"])
            elif best and best.get("seen_isbn") and best["score"] >= .5:
                # An ISBN seen on the book and the words on its cover lead to the same record. A person still confirms.
                new.update({k: best[k] for k in [*COPY, "isbn"] if best.get(k)})
            elif best and best["score"] >= .8 and best["author"]:
                # The same work, but perhaps another edition: correct the spelling only.
                new.update({k: best[k] for k in ("title", "author") if best[k]})
        if new.get("stage", cur["stage"]) == "review" and json.loads(cur["images"]):
            new["ai"] = "pending"
        db.save_book(c, book_id, new)
    if new.get("stage") == "done":
        shrink(book_id)


def check_ai(book_id):
    b = db.row("SELECT * FROM books WHERE id=?", (book_id,))
    got = lookup.ask_ai(image_paths(json.loads(b["images"])))
    with db.tx() as c:
        cur = c.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if cur["ai"] != "pending" or cur["images"] != b["images"]:
            return
        new = {"ai": "done"}
        if got:
            new["suggestions"] = json.dumps([got] + [s for s in json.loads(cur["suggestions"]) if s["source"] != got["source"]])
            if cur["stage"] == "review" and not cur["edited"]:
                for f in lookup.AI_FIELDS:
                    # Fill gaps, and accept small spelling fixes. A real disagreement is left for a person.
                    if got[f] and (not cur[f] or (f in ("title", "author", "publisher") and
                                                  fuzz.ratio(db.norm(cur[f]), db.norm(got[f])) >= 85)):
                        new[f] = got[f]
        db.save_book(c, book_id, new)


def shrink(book_id):
    """Once a record is settled, replace its full photos with small ones (about 25 KB each)."""
    keep = db.setting("keep_covers")
    if keep == "full":
        return
    b = db.row("SELECT images FROM books WHERE id=?", (book_id,))
    images = json.loads(b["images"])
    folder = db.DATA / "covers"
    if keep == "none":
        with db.tx() as c:
            db.save_book(c, book_id, {"images": "{}"})
        for name in images.values():
            (folder / name).unlink(missing_ok=True)
        return
    for name in images.values():
        img = ocr.load(folder / name) if (folder / name).exists() else None
        if img is not None and max(img.shape[:2]) > 480:
            ocr.save_jpeg(folder / name, img, 480, 78)


def ocr_loop():
    while not stop.is_set():
        b = db.row("SELECT id FROM books WHERE stage='processing' AND status!='deleted' ORDER BY id LIMIT 1")
        if not b:
            wake_ocr.wait(3)
            wake_ocr.clear()
            continue
        try:
            read_photos(b["id"])
            wake_online.set()
        except Exception as e:
            log.exception("reading book %s", b["id"])
            with db.tx() as c:
                db.save_book(c, b["id"], {"stage": "review", "ocr_text": f"(The photos could not be read: {e})"})


def online_loop():
    wait = {"online": 0, "ai": 0}
    retry = {"online": 0.0, "ai": 0.0}
    jobs = {"online": check_online, "ai": check_ai}
    while not stop.is_set():
        busy = False
        for kind, job in jobs.items():
            if time.time() < retry[kind] or (kind == "ai" and not db.secrets().get("gemini_key")):
                continue
            b = db.row(f"SELECT id FROM books WHERE {kind}='pending' AND status!='deleted' ORDER BY id LIMIT 1")
            if not b:
                continue
            busy = True
            try:
                job(b["id"])
                state[kind], wait[kind] = "", 0
                stop.wait(1 if kind == "online" else 5)   # be polite to free services
            except lookup.Offline as e:
                wait[kind] = min(max(60, wait[kind] * 2), 3600)
                retry[kind] = time.time() + wait[kind]
                state[kind] = f"{e}. Trying again in {wait[kind] // 60} min."
            except Exception as e:
                log.exception("%s check of book %s", kind, b["id"])
                state[kind] = f"Check failed for one book: {e}"
                with db.tx() as c:
                    db.save_book(c, b["id"], {kind: "missing" if kind == "online" else "done"})
        if not busy:
            wake_online.wait(5)
            wake_online.clear()


def upkeep_loop():
    while not stop.is_set():
        try:
            backup.daily()
        except Exception as e:
            log.exception("backup")
            state["backup"] = f"Backup failed: {e}"
        else:
            state["backup"] = ""
        stop.wait(1800)


def publish_loop():
    """Firebase takes changes within a minute. GitHub Pages rebuilds slowly, so files go up every half hour."""
    while not stop.is_set():
        wake_publish.clear()
        if db.setting("auto_publish") == "1" and publish.ready():
            try:
                publish.push()
                state["publish"] = ""
            except Exception as e:
                state["publish"] = str(e)
        wake_publish.wait(60 if cloud.connected() and not state["publish"] else 1800 if not cloud.connected() else 300)


def start():
    for f in (ocr_loop, online_loop, upkeep_loop, publish_loop):
        threading.Thread(target=f, daemon=True, name=f.__name__).start()
    log.info("started %s", datetime.now())
