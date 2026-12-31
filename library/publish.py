"""Public catalogue. Only book details leave this computer; never members, loans or notes."""
import base64
import hashlib
import json
import threading

import cv2
import requests

from . import cloud, db, ocr

_lock = threading.Lock()


def build():
    """Return (books, status). Copies of the same edition are shown as one entry."""
    groups = {}
    for b in db.rows("""SELECT b.*, l.id AS loan FROM books b LEFT JOIN loans l ON l.book_id=b.id AND l.returned_at IS NULL
                        WHERE b.status='active' AND b.stage='done' AND b.title!='' ORDER BY b.id"""):
        key = tuple(db.norm(b[k]) for k in ("title", "author", "publisher", "year", "edition", "volume", "isbn"))
        groups.setdefault(key, []).append(b)
    online = {r["key"] for r in db.rows("SELECT key FROM public_covers")} if db.setting("publish_covers") == "1" else set()
    books, out = [], {}
    for copies in groups.values():
        b = copies[0]
        e = {"id": b["accession"], "t": b["title"], "s": b["subtitle"], "a": b["author"], "p": b["publisher"], "pl": b["place"],
             "y": b["year"], "e": b["edition"], "v": b["volume"], "l": b["language"], "i": b["isbn"], "u": b["subject"],
             "c": b["call_number"], "h": ", ".join(sorted({x["shelf"] for x in copies if x["shelf"]})),
             "n": len(copies) if len(copies) > 1 else 0, "r": int(all(x["reference_only"] for x in copies)),
             "k": next((k for k in map(cover_key, copies) if k in online), "")}
        books.append({k: v for k, v in e.items() if v})
        away = sum(1 for x in copies if x["loan"])
        if away:
            out[b["accession"]] = away
    return books, {"updated": db.now(), "on_loan": out}


def cover_key(b):
    """A photo's file name is random and changes with the photo, so it doubles as its public id."""
    return json.loads(b["images"]).get("front", "").removesuffix(".jpg")


def push_covers():
    """Send new front covers, about 10 KB each, and remove those no longer wanted. Returns how many were sent."""
    want = {}
    if db.setting("publish_covers") == "1":
        for b in db.rows("SELECT images FROM books WHERE status='active' AND stage='done' AND title!='' AND images!='{}'"):
            if cover_key(b):
                want[cover_key(b)] = db.DATA / "covers" / (cover_key(b) + ".jpg")
    have = {r["key"] for r in db.rows("SELECT key FROM public_covers")}
    new, old = [k for k in want if k not in have and want[k].exists()], [k for k in have if k not in want]
    for i in range(0, len(new), 100):
        photos = []
        for k in new[i:i + 100]:
            img = ocr.load(want[k])
            if img is None:
                continue
            s = min(1, 300 / max(img.shape[:2]))
            small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            photos.append((k, cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 68])[1].tobytes()))
        if photos:
            cloud.push_covers(photos)
            with db.tx() as c:   # noted batch by batch, so an interruption loses nothing
                c.executemany("INSERT OR IGNORE INTO public_covers VALUES(?)", [(k,) for k, _ in photos])
    for i in range(0, len(old), 400):
        cloud.delete_covers(old[i:i + 400])
        with db.tx() as c:
            c.executemany("DELETE FROM public_covers WHERE key=?", [(k,) for k in old[i:i + 400]])
    return len(new)


def push_firebase(force=False):
    with _lock:
        problem = None
        try:
            push_covers()
        except cloud.CloudProblem as e:
            problem = e   # availability matters more than pictures: still try the list
        data, count = files()
        status = json.loads(data["status.json"])
        project = cloud.config()["projectId"]
        version = hashlib.sha256((project + data["books.json"]).encode()).hexdigest()[:20]
        loans = hashlib.sha256(json.dumps([project, status["on_loan"]]).encode()).hexdigest()
        new_books = force or db.setting("fire_books") != version
        if new_books or db.setting("fire_loans") != loans:
            if new_books:
                parts = cloud.push_books(data["books.json"], version, data["status.json"])
            else:
                parts = int(db.setting("fire_parts"))
                cloud.push_status(version, parts, data["status.json"])
            with db.tx() as c:
                for k, v in (("fire_books", version), ("fire_loans", loans), ("fire_parts", parts), ("published_at", db.now())):
                    db.set_setting(c, k, v)
                if new_books:
                    db.audit(c, "Published", f"{count} titles")
        if problem:
            raise problem
        return {"changed": True, "books": count}


def ready():
    return cloud.connected() or bool(db.secrets().get("github_token"))


def files():
    books, status = build()
    # One book per line keeps GitHub's stored changes small.
    return {"books.json": "[\n" + ",\n".join(json.dumps(b, ensure_ascii=False, separators=(",", ":")) for b in books) + "\n]\n",
            "status.json": json.dumps(status, ensure_ascii=False, indent=0) + "\n"}, len(books)


def push(force=False):
    """Publish to Firebase when it is set up, otherwise as files in the GitHub repository."""
    if cloud.config():
        if not cloud.connected():
            raise RuntimeError(f"Sign in as {cloud.ADMIN} in Admin first.")
        return push_firebase(force)
    return push_github(force)


def push_github(force=False):
    """Upload changed files with the GitHub API. No git installation is needed."""
    token = db.secrets().get("github_token")
    if not token:
        raise RuntimeError("Add a GitHub token in Admin first.")
    repo, branch, path = db.setting("github_repo"), db.setting("github_branch"), db.setting("github_path").strip("/")
    api = f"https://api.github.com/repos/{repo}/contents/{path}"
    head = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    with _lock:
        data, count = files()
        books, status = json.loads(data["books.json"]), json.loads(data["status.json"])
        marks = {"books.json": books, "status.json": status["on_loan"]}
        marks = {k: hashlib.sha256(json.dumps([repo, branch, path, v]).encode()).hexdigest() for k, v in marks.items()}
        todo = [n for n in ("books.json", "status.json") if force or db.setting("published_" + n) != marks[n]]
        if "books.json" in todo and "status.json" not in todo:
            todo.append("status.json")   # carries the "updated" date
        if not todo:
            return {"changed": False, "books": count}
        try:
            r = requests.get(api, headers=head, params={"ref": branch}, timeout=30)
            if r.status_code not in (200, 404):
                raise RuntimeError(explain(r.status_code, repo))
            shas = {f["name"]: f["sha"] for f in r.json()} if r.status_code == 200 else {}
            for n in todo:
                body = {"message": f"Update library catalogue ({n})", "branch": branch,
                        "content": base64.b64encode(data[n].encode()).decode()}
                if n in shas:
                    body["sha"] = shas[n]
                r = requests.put(f"{api}/{n}", headers=head, json=body, timeout=120)
                if r.status_code not in (200, 201):
                    raise RuntimeError(explain(r.status_code, repo))
                with db.tx() as c:
                    db.set_setting(c, "published_" + n, marks[n])
        except requests.RequestException:
            raise RuntimeError("GitHub could not be reached. Check the internet connection.") from None
        with db.tx() as c:
            db.set_setting(c, "published_at", db.now())
            db.audit(c, "Published", f"{count} titles")
        return {"changed": True, "books": count}


def explain(code, repo):
    return {401: "GitHub did not accept the token. It may have expired; create a new one.",
            403: f"The token is not allowed to write to {repo}. Give it Contents: Read and write.",
            404: f"GitHub cannot find {repo} or its branch with this token.",
            409: "The public catalogue changed at the same moment. Publish again.",
            }.get(code, f"GitHub answered with error {code}.")
