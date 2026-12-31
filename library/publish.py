"""Public catalogue. Only book details leave this computer; never members, loans or notes."""
import base64
import hashlib
import json
import threading

import requests

from . import db

_lock = threading.Lock()


def build():
    """Return (books, status). Copies of the same edition are shown as one entry."""
    groups = {}
    for b in db.rows("""SELECT b.*, l.id AS loan FROM books b LEFT JOIN loans l ON l.book_id=b.id AND l.returned_at IS NULL
                        WHERE b.status='active' AND b.stage='done' AND b.title!='' ORDER BY b.id"""):
        key = tuple(db.norm(b[k]) for k in ("title", "author", "publisher", "year", "edition", "volume", "isbn"))
        groups.setdefault(key, []).append(b)
    books, out = [], {}
    for copies in groups.values():
        b = copies[0]
        e = {"id": b["accession"], "t": b["title"], "s": b["subtitle"], "a": b["author"], "p": b["publisher"], "pl": b["place"],
             "y": b["year"], "e": b["edition"], "v": b["volume"], "l": b["language"], "i": b["isbn"], "u": b["subject"],
             "c": b["call_number"], "h": ", ".join(sorted({x["shelf"] for x in copies if x["shelf"]})),
             "n": len(copies) if len(copies) > 1 else 0, "r": int(all(x["reference_only"] for x in copies))}
        books.append({k: v for k, v in e.items() if v})
        away = sum(1 for x in copies if x["loan"])
        if away:
            out[b["accession"]] = away
    return books, {"updated": db.now(), "on_loan": out}


def files():
    books, status = build()
    # One book per line keeps GitHub's stored changes small.
    return {"books.json": "[\n" + ",\n".join(json.dumps(b, ensure_ascii=False, separators=(",", ":")) for b in books) + "\n]\n",
            "status.json": json.dumps(status, ensure_ascii=False, indent=0) + "\n"}, len(books)


def push(force=False):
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
