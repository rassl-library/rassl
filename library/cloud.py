"""Firebase side of publishing: sign-in as the library's Google account, and writing to Firestore over plain HTTPS.

No service account key is kept here. Every write is made as the signed-in account, so Firestore's own rules apply.
"""
import base64
import gzip
import json
import os
import threading
import time

import requests

from . import db

ADMIN = "rassl.library@gmail.com"
FIRESTORE = os.environ.get("RASSL_FIRESTORE", "https://firestore.googleapis.com")
TOKENS = os.environ.get("RASSL_TOKENS", "https://securetoken.googleapis.com")
PART = 700_000          # bytes per document; Firestore's limit is 1 MiB
_token = {"value": "", "until": 0.0}
_lock = threading.Lock()


class CloudProblem(RuntimeError):
    pass


def config():
    try:
        c = json.loads((db.ROOT / "docs" / "firebase-config.json").read_text(encoding="utf-8"))
        return c if c.get("projectId") and c.get("apiKey") else {}
    except (OSError, ValueError):
        return {}


def connected():
    return bool(config() and db.secrets().get("firebase_login"))


def _exchange(refresh):
    try:
        r = requests.post(f"{TOKENS}/v1/token", params={"key": config()["apiKey"]},
                          data={"grant_type": "refresh_token", "refresh_token": refresh}, timeout=30)
    except requests.RequestException:
        raise CloudProblem("Firebase could not be reached. Check the internet connection.") from None
    if r.status_code != 200:
        raise CloudProblem("The Google sign-in has ended. Sign in again in Admin.")
    d = r.json()
    part = d["id_token"].split(".")[1]
    who = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))   # came straight from Google over HTTPS
    return d, who


def connect(refresh):
    """Accept a sign-in made in the browser, but only from the library's own account."""
    d, who = _exchange(refresh)
    if who.get("email", "").lower() != ADMIN or not who.get("email_verified"):
        raise CloudProblem(f"That was {who.get('email') or 'another account'}. Sign in as {ADMIN}.")
    db.save_secrets(firebase_login=d["refresh_token"])
    with _lock:
        _token.update(value=d["id_token"], until=time.time() + int(d["expires_in"]) - 120)


def disconnect():
    db.save_secrets(firebase_login="")
    _token.update(value="", until=0.0)


def _bearer():
    with _lock:
        if time.time() > _token["until"]:
            d, _ = _exchange(db.secrets().get("firebase_login", ""))
            _token.update(value=d["id_token"], until=time.time() + int(d["expires_in"]) - 120)
        return _token["value"]


def _commit(writes):
    """All of these documents change together, or none do."""
    url = f"{FIRESTORE}/v1/projects/{config()['projectId']}/databases/(default)/documents:commit"
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {_bearer()}"}, json={"writes": writes}, timeout=120)
    except requests.RequestException:
        raise CloudProblem("Firebase could not be reached. Check the internet connection.") from None
    if r.status_code != 200:
        raise CloudProblem({
            401: "The Google sign-in has ended. Sign in again in Admin.",
            403: "Firestore refused the change. Check that the rules in firebase/firestore.rules are published.",
            404: "The Firestore database does not exist yet. Create it in the Firebase console.",
            429: "Today's free Firebase allowance is used up. Publishing continues tomorrow.",
        }.get(r.status_code, f"Firebase answered with error {r.status_code}."))


def _doc(path, fields):
    name = f"projects/{config()['projectId']}/databases/(default)/documents/{path}"
    kind = {bytes: lambda v: {"bytesValue": base64.b64encode(v).decode()}, int: lambda v: {"integerValue": str(v)}, str: lambda v: {"stringValue": v}}
    return {"update": {"name": name, "fields": {k: kind[type(v)](v) for k, v in fields.items()}}}


def _gone(path):
    return {"delete": f"projects/{config()['projectId']}/databases/(default)/documents/{path}"}


def push_books(books_json, version, status_json):
    """The list is compressed into one or a few documents, so a visitor costs a handful of reads, not 10,000."""
    data = gzip.compress(books_json.encode(), 9, mtime=0)
    parts = [data[i:i + PART] for i in range(0, len(data), PART)]
    _commit([_doc(f"catalogue/books-{i}", {"version": version, "data": p}) for i, p in enumerate(parts)]
            + [_doc("catalogue/status", {"version": version, "parts": len(parts), "status": status_json})])
    return len(parts)


def push_status(version, parts, status_json):
    _commit([_doc("catalogue/status", {"version": version, "parts": parts, "status": status_json})])


def push_covers(photos):
    _commit([_doc(f"covers/{key}", {"jpeg": data}) for key, data in photos])


def delete_covers(keys):
    _commit([_gone(f"covers/{k}") for k in keys])
