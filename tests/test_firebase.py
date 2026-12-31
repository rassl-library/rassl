"""Rules and publishing, against Google's Firebase emulator. Run from the project folder:

npx firebase-tools emulators:exec --project demo-rassl --only auth,firestore "python -m pytest tests/test_firebase.py"
"""
import json
import os

import numpy as np
import pytest
import requests

from library import cloud, db, ocr, publish

if not os.environ.get("FIRESTORE_EMULATOR_HOST"):
    pytest.skip("Firebase emulator is not running", allow_module_level=True)

FIRE = "http://" + os.environ["FIRESTORE_EMULATOR_HOST"]
AUTH = "http://" + os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
DOCS = f"{FIRE}/v1/projects/demo-rassl/databases/(default)/documents"


def google(email, verified=True):
    r = requests.post(f"{AUTH}/identitytoolkit.googleapis.com/v1/accounts:signInWithIdp?key=x", json={
        "postBody": "providerId=google.com&id_token=" + json.dumps({"sub": email, "email": email, "email_verified": verified}),
        "requestUri": "http://localhost", "returnSecureToken": True, "returnIdpCredential": True})
    r.raise_for_status()
    return r.json()


def password(email):
    r = requests.post(f"{AUTH}/identitytoolkit.googleapis.com/v1/accounts:signUp?key=x", json={"email": email, "password": "secret12", "returnSecureToken": True})
    r.raise_for_status()
    return r.json()


@pytest.fixture(autouse=True)
def fire(client, monkeypatch):
    requests.delete(f"{FIRE}/emulator/v1/projects/demo-rassl/databases/(default)/documents")
    requests.delete(f"{AUTH}/emulator/v1/projects/demo-rassl/accounts", headers={"Authorization": "Bearer owner"})
    monkeypatch.setattr(cloud, "config", lambda: {"projectId": "demo-rassl", "apiKey": "x", "authDomain": "x"})
    monkeypatch.setattr(cloud, "FIRESTORE", FIRE)
    monkeypatch.setattr(cloud, "TOKENS", AUTH + "/securetoken.googleapis.com")
    cloud.disconnect()
    return client


def write(path, token=None, fields=None):
    return requests.patch(f"{DOCS}/{path}", headers={"Authorization": f"Bearer {token}"} if token else {},
                          json={"fields": fields or {"x": {"stringValue": "1"}}}).status_code


def test_only_the_library_account_can_write():
    ok = google(cloud.ADMIN)["idToken"]
    assert write("catalogue/status", ok) == 200
    for bad in (None, google("someone@gmail.com")["idToken"], google("rassl.library@gmail.com.evil.com")["idToken"]):
        assert write("catalogue/status", bad) == 403
        assert write("covers/a", bad, {"jpeg": {"bytesValue": "AAAA"}}) == 403
        assert requests.delete(f"{DOCS}/catalogue/status", headers={"Authorization": f"Bearer {bad}"} if bad else {}).status_code == 403
    assert write("members/1", ok) == 403                                              # nowhere else, even for the library
    assert write("covers/a", ok, {"jpeg": {"bytesValue": "AAAA"}}) == 200
    assert write("covers/b", ok, {"jpeg": {"bytesValue": "A" * 100_000}}) == 403      # too big
    assert write("covers/c", ok, {"other": {"stringValue": "x"}}) == 403


def test_same_address_with_a_password_is_refused():
    assert write("catalogue/status", password(cloud.ADMIN)["idToken"]) == 403


def test_public_can_open_but_not_list():
    t = google(cloud.ADMIN)["idToken"]
    write("catalogue/status", t); write("covers/a", t, {"jpeg": {"bytesValue": "AAAA"}})
    assert requests.get(f"{DOCS}/catalogue/status").status_code == 200
    assert requests.get(f"{DOCS}/covers/a").status_code == 200
    for p in ("covers", "catalogue", "members/1"):
        assert requests.get(f"{DOCS}/{p}").status_code == 403


def test_sign_in_checks_the_account(client):
    r = client.post("/api/firebase", json={"refresh_token": google("someone@gmail.com")["refreshToken"]})
    assert r.status_code == 400 and "someone@gmail.com" in r.json["error"] and not cloud.connected()
    assert client.post("/api/publish", json={}).status_code == 400
    assert client.post("/api/firebase", json={"refresh_token": google(cloud.ADMIN)["refreshToken"]}).status_code == 200
    assert client.get("/api/admin").json["firebase"]["connected"]


def add_with_cover(client, title):
    r = client.post("/api/books", json={"title": title, "notes": "SECRETNOTE"}).json
    name = f"{r['id']:032x}.jpg"
    ocr.save_jpeg(db.DATA / "covers" / name, np.random.default_rng(r["id"]).integers(0, 255, (480, 320, 3), np.uint8), 480)
    with db.tx() as c:
        db.save_book(c, r["id"], {"images": json.dumps({"front": name})})
    return r, name[:-4]


def test_publish_covers_loans_and_removal(client, monkeypatch):
    client.post("/api/firebase", json={"refresh_token": google(cloud.ADMIN)["refreshToken"]})
    a, ka = add_with_cover(client, "මහාවංසය")
    b, kb = add_with_cover(client, "Second")
    assert client.post("/api/publish", json={}).json["books"] == 2
    assert requests.get(f"{DOCS}/covers/{ka}").status_code == 200
    sent = []
    real = cloud._commit
    monkeypatch.setattr(cloud, "_commit", lambda w: (sent.append(len(w)), real(w)))
    publish.push()
    assert sent == []                                                                  # nothing changed, nothing sent
    m = client.post("/api/members", data={"name": "PRIVATE PERSON"}).json["id"]
    client.post("/api/issue", json={"member": client.get(f"/api/members/{m}").json["member_no"], "book": a["accession"]})
    publish.push()
    assert sent == [1]                                                                 # a loan is one small write
    s = requests.get(f"{DOCS}/catalogue/status").json()["fields"]
    assert json.loads(s["status"]["stringValue"])["on_loan"] == {a["accession"]: 1}
    client.post(f"/api/books/{b['id']}", json={"status": "deleted"})
    publish.push()
    assert requests.get(f"{DOCS}/covers/{kb}").status_code == 404
    everything = requests.get(DOCS + "/catalogue", headers={"Authorization": "Bearer owner"}).text
    assert "PRIVATE" not in everything and "SECRETNOTE" not in everything
    client.post("/api/settings", json={"publish_covers": "0"})
    publish.push()
    assert requests.get(f"{DOCS}/covers/{ka}").status_code == 404


def test_ten_thousand_books_fit(client):
    client.post("/api/firebase", json={"refresh_token": google(cloud.ADMIN)["refreshToken"]})
    rnd = np.random.default_rng(1)
    word = lambda: "".join(chr(97 + x) for x in rnd.integers(0, 26, rnd.integers(3, 10)))
    with db.tx() as c:
        for n in range(10000):
            db.add_book(c, {"title": " ".join(word() for _ in range(6)), "author": word() + " " + word(), "publisher": word(),
                            "images": json.dumps({"front": os.urandom(16).hex() + ".jpg"})})
        c.execute("INSERT INTO public_covers SELECT substr(images,12,32) FROM books")
    publish.push()
    parts = int(requests.get(f"{DOCS}/catalogue/status").json()["fields"]["parts"]["integerValue"])
    print("documents:", parts)
    assert parts <= 4
