import io
import json
import zipfile
from datetime import date, timedelta

import pytest

import covers
from library import app, backup, db, extract, lookup, ocr, publish, worker


@pytest.fixture(scope="session")
def drawn(tmp_path_factory):
    d = tmp_path_factory.mktemp("covers")
    try:
        covers.draw(d)
    except Exception as e:
        pytest.skip(f"cannot draw covers here: {e}")
    return d


def test_isbn():
    assert extract.isbn13("0-306-40615-2") == "9780306406157"
    assert extract.isbn13("0-306-40615-3") is None
    assert extract.find_isbn("Rs. 500\nISBN O-3O6-4O615-2 ") == "9780306406157"
    assert extract.find_isbn("1SBN: 978 0 306 40615 7") == "9780306406157"
    assert extract.find_isbn("Tel 9780306406158") is None


def test_norm_folds_latin_marks_but_keeps_sinhala_and_tamil():
    assert db.norm("Mahāvaṃsa") == "mahavamsa"
    assert db.norm("ශ්\u200dරී") == db.norm("ශ්රී") != db.norm("ශර")
    assert "ி" in db.norm("சரித்திரம்")


@pytest.mark.parametrize("name,title,author", [
    ("en_front", "The Mahavamsa", "Wilhelm Geiger"), ("si_front", "මහාවංසය", "මාර්ටින් වික්\u200dරමසිංහ"), ("ta_front", "யாழ்ப்பாண சரித்திரம்", None)])
def test_reads_covers(drawn, name, title, author):
    if name != "en_front" and ocr.tesseract_langs() != ["sin", "tam"]:
        pytest.skip("Tesseract packs missing")
    lines = ocr.read(ocr.load(drawn / f"{name}.png"))
    g = extract.guess(lines)
    print(lines, g)
    assert db.norm(g["title"]) == db.norm(title)
    if author:
        assert db.norm(g["author"]) == db.norm(author)


def scan(client, drawn, front, back):
    r = client.post("/api/scan", data={"front": (open(drawn / front, "rb"), "f.png"), "back": (open(drawn / back, "rb"), "b.png"), "shelf": "A-12"})
    assert r.status_code == 200, r.json
    worker.read_photos(r.json["id"])
    return r.json["id"]


NATIONAL = lookup.national   # the real one; the client fixture switches it off
MATCH = {"source": "Open Library", "title": "The Mahāvaṃsa", "subtitle": "The great chronicle of Ceylon", "author": "Wilhelm Geiger", "publisher": "",
         "place": "", "year": "", "language": "English", "subject": "History", "isbn": "9788120602182"}


def test_scan_with_barcode_is_filed_automatically(client, drawn, monkeypatch):
    i = scan(client, drawn, "en_front.png", "en_back.png")
    b = client.get(f"/api/books/{i}").json
    assert (b["isbn"], b["isbn_source"], b["stage"], b["year"], b["shelf"]) == ("9788120602182", "barcode", "review", "1912", "A-12")
    monkeypatch.setattr(lookup, "open_library", lambda **k: [dict(MATCH)] if k.get("isbn") else [])
    monkeypatch.setattr(lookup, "google_books", lambda **k: [])
    worker.check_online(i)
    b = client.get(f"/api/books/{i}").json
    assert (b["stage"], b["title"], b["verified_by"], b["year"]) == ("done", "The Mahāvaṃsa", "Open Library", "1912")
    assert max(ocr.load(db.DATA / "covers" / b["images"]["front"]).shape) == 480
    # Scanned a second time: a person must decide
    j = scan(client, drawn, "en_front.png", "en_back.png")
    worker.check_online(j)
    b = client.get(f"/api/books/{j}").json
    assert b["stage"] == "review" and b["duplicates"][0]["id"] == i


def test_wrong_online_record_is_not_accepted(client, drawn, monkeypatch):
    i = scan(client, drawn, "en_front.png", "en_back.png")
    wrong = {**MATCH, "title": "Cooking for Beginners", "author": "Jane Doe", "subtitle": ""}
    monkeypatch.setattr(lookup, "open_library", lambda **k: [dict(wrong)])
    monkeypatch.setattr(lookup, "google_books", lambda **k: [])
    worker.check_online(i)
    b = client.get(f"/api/books/{i}").json
    assert b["stage"] == "review" and b["title"] == "The Mahavamsa"


def test_offline_books_wait_and_staff_edits_win(client, drawn, monkeypatch):
    i = scan(client, drawn, "si_front.png", "si_back.png")
    def down(**k): raise lookup.Offline("x")
    monkeypatch.setattr(lookup, "national", down)
    monkeypatch.setattr(lookup, "open_library", down)
    monkeypatch.setattr(lookup, "google_books", down)
    with pytest.raises(lookup.Offline):
        worker.check_online(i)
    assert client.get(f"/api/books/{i}").json["online"] == "pending"
    assert client.post(f"/api/books/{i}", json={"title": "Mine", "done": True}).status_code == 200
    monkeypatch.setattr(lookup, "open_library", lambda **k: [dict(MATCH)])
    worker.check_online(i)
    assert client.get(f"/api/books/{i}").json["title"] == "Mine"


def test_ai_fixes_typos_but_not_disagreements(client, monkeypatch):
    with db.tx() as c:
        i, _ = db.add_book(c, {"title": "The Mahavansa of Ceylom", "author": "George Turnour", "stage": "review", "ai": "pending"})
    monkeypatch.setattr(lookup, "ask_ai", lambda p: {"source": "Gemini AI", **dict.fromkeys(lookup.AI_FIELDS, ""), "title": "The Mahavansa of Ceylon", "author": "L. C. Wijesinha", "year": "1889"})
    worker.check_ai(i)
    b = client.get(f"/api/books/{i}").json
    assert (b["title"], b["author"], b["year"], b["stage"]) == ("The Mahavansa of Ceylon", "George Turnour", "1889", "review")


def member(client, **k):
    r = client.post("/api/members", data={"name": "Test Member", **k})
    assert r.status_code == 200, r.json
    return client.get(f"/api/members/{r.json['id']}").json


def test_loans(client):
    client.post("/api/settings", json={"max_loans": "1"})
    a, b = (client.post("/api/books", json={"title": t}).json["accession"] for t in ("One", "Two"))
    m = member(client)["member_no"]
    old = member(client, expires="2020-01-01")["member_no"]
    issue = lambda mm, bb: client.post("/api/issue", json={"member": mm, "book": bb})
    assert "expired" in issue(old, a).json["error"]
    assert issue(m.lower(), a).json["due"] == (date.today() + timedelta(days=14)).isoformat()
    assert "limit" in issue(m, b).json["error"]
    assert "already on loan" in issue(member(client)["member_no"], a).json["error"]
    assert publish.build()[1]["on_loan"] == {a: 1}
    i = client.get("/api/books?show=loan").json["books"][0]["id"]
    assert client.post(f"/api/books/{i}", json={"status": "deleted"}).status_code == 400
    assert client.post("/api/return", json={"book": a}).json["days_late"] == 0
    assert client.post("/api/return", json={"book": a}).status_code == 400


def test_public_files_hold_no_private_data(client):
    client.post("/api/books", json={"title": "Copy", "notes": "SECRETNOTE", "year": "1900"})
    client.post("/api/books", json={"title": "Copy", "year": "1900"})
    client.post("/api/books", json={"title": "Copy", "year": "1950"})
    m = member(client, name="PRIVATE PERSON", phone="0771234567")
    client.post("/api/issue", json={"member": m["member_no"], "book": "RAS-00001"})
    files, n = publish.files()
    text = "".join(files.values())
    assert n == 2 and json.loads(files["books.json"])[0]["n"] == 2
    for x in ("SECRETNOTE", "PRIVATE", "0771234567", m["member_no"]):
        assert x not in text


def test_publish_sends_only_changes(client, monkeypatch):
    db.save_secrets(github_token="t")
    sent = []
    class R:
        def __init__(s, code, j): s.status_code, s.j = code, j
        def json(s): return s.j
    monkeypatch.setattr(publish.requests, "get", lambda *a, **k: R(200, [{"name": "books.json", "sha": "abc"}]))
    monkeypatch.setattr(publish.requests, "put", lambda u, **k: sent.append((u.rsplit("/", 1)[1], k["json"].get("sha"))) or R(200, {}))
    client.post("/api/books", json={"title": "One"})
    assert publish.push()["changed"] and sent == [("books.json", "abc"), ("status.json", None)]
    assert not publish.push()["changed"]
    client.post("/api/issue", json={"member": member(client)["member_no"], "book": "RAS-00001"})
    sent.clear()
    publish.push()
    assert [s[0] for s in sent] == ["status.json"]


def test_import_export(client):
    sheet = "Accession No,Book Name,Author,ISBN,Location\nX1,මහාවංසය,මහානාම,123,B2\nX1,Again,,,\n,No number,,0-306-40615-2,\n,,,,\n"
    r = client.post("/api/import", data={"file": (io.BytesIO(sheet.encode("utf-8-sig")), "b.csv")}).json
    assert r["added"] == 2 and r["skipped_count"] == 2
    b = client.get("/api/books?q=මහාවංසය").json["books"][0]
    assert b["accession"] == "X1" and b["shelf"] == "B2" and "123" in b["notes"]
    assert client.get("/api/books?q=978-0-306-40615-7").json["total"] == 1
    client.post("/api/books", json={"title": "=1+1"})
    out = client.get("/api/export/books.csv").data.decode("utf-8-sig")
    assert "'=1+1" in out and "මහාවංසය" in out


def test_backup_and_restore(client, tmp_path):
    client.post("/api/books", json={"title": "Keep me"})
    db.save_secrets(github_token="TOKENVALUE")
    z = client.get("/api/backup.zip").data
    assert b"TOKENVALUE" not in zipfile.ZipFile(io.BytesIO(z)).read("library.db")
    client.post("/api/books", json={"title": "Added later"})
    assert client.post("/api/restore", data={"file": (io.BytesIO(z), "b.zip")}).status_code == 200
    assert [b["title"] for b in client.get("/api/books").json["books"]] == ["Keep me"]
    assert client.post("/api/restore", data={"file": (io.BytesIO(b"nope"), "b.zip")}).status_code == 400


def test_locked_down(client):
    anon = app.create_app().test_client()
    assert anon.get("/api/members").status_code == 401
    assert anon.get("/api/backup.zip").status_code == 401
    assert anon.post("/api/login", json={"password": "x"}).status_code == 403          # no app header
    assert client.get("/api/members", headers={"Host": "evil.example"}).status_code == 403
    assert anon.get("/catalogue/data/books.json").status_code == 200
    assert "secrets" not in client.get("/api/admin").text and "correct horse" not in client.get("/api/admin").text


def test_card_barcode_scans(client):
    import cv2, numpy as np, zxingcpp
    code = zxingcpp.create_barcode("M-00001", zxingcpp.BarcodeFormat.Code128)
    assert zxingcpp.read_barcodes(np.array(code.to_image(scale=3)))[0].text == "M-00001"
    assert b"viewBox" in client.get("/api/barcode/M-00001.svg").data


def test_ten_thousand_books_stay_fast(client):
    import time
    with db.tx() as c:
        for n in range(10000):
            db.add_book(c, {"title": f"Book number {n}", "author": "Some Author", "edited": 1})
    t = time.time()
    assert client.get("/api/books?q=number 9999").json["total"] == 2   # a title and RAS-09999
    assert time.time() - t < 1


def test_sinhala_back_cover(client, drawn):
    if ocr.tesseract_langs() != ["sin", "tam"]:
        pytest.skip("Tesseract packs missing")
    b = client.get(f"/api/books/{scan(client, drawn, 'si_front.png', 'si_back.png')}").json
    assert (b["isbn"], b["isbn_source"], b["year"], b["language"]) == ("9789552034565", "text", "1998", "Sinhala")
    assert "ගොඩගේ" in b["publisher"]


def test_misread_titles_are_searched_again(client, monkeypatch):
    asked = []
    def catalogue(isbn=None, title="", author=""):
        asked.append(title)
        words = db.norm(f"{title} {author}").split()
        return [dict(MATCH, isbn="")] if set(words) <= set("the mahavamsa wilhelm geiger ceylon".split()) else []
    monkeypatch.setattr(lookup, "open_library", catalogue)
    monkeypatch.setattr(lookup, "google_books", lambda **k: [])
    monkeypatch.setattr(lookup.time, "sleep", lambda s: None)
    for title, author in (("The Mahavarnsa", "Wilhelrn Geiger"), ("The Mahavqmsa", "Wilhelm Geiger")):
        found, _ = lookup.check(None, title, author, f"{title} {author}")
        assert found and found[0]["title"] == "The Mahāvaṃsa"
    asked.clear()
    assert lookup.check(None, "Completely unknown words here", "Nobody Known", "x")[0] == []
    assert len(asked) <= 7
    assert lookup._name("Knox, Robert") == "Robert Knox"


def test_national_catalogue_gives_full_sinhala_records(client, monkeypatch):
    item = lambda rid, title, author, year: f"<item><title>{title}</title><link>https://x/Record/{rid}</link><dc:creator>{author}</dc:creator><dc:date>{year}</dc:date></item>"
    feed = lambda *i: f'<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>{"".join(i)}</channel></rss>'.encode()
    fields = [("020", "a9789553124289"), ("041", "asin"), ("245", "aකාසි =\x1fbCoins/\x1fcතාරකා"), ("260", "bනුගේගොඩ :\x1fcසරසවි ප්‍රකාශකයෝ,\x1fa2021."), ("650", "aනවකතා")]
    marc = ("0" * 24 + "".join(t + "0" * 9 for t, _ in fields) + "\x1e" + "".join(f"  \x1f{v}\x1e" for _, v in fields) + "\x1d").encode()
    answers = {"rss": feed(item("a.1", "කාසි /", "වාසලමුදලිආරච්චි, තාරකා", 2021), item("b.2", "කාසි", "වාසලමුදලිආරච්චි,තාරකා", 2021))}
    class Answer:
        status_code = 200
        def __init__(self, content): self.content = content
    monkeypatch.setattr(lookup.HTTP, "get", lambda url, params, timeout: Answer(marc if "Export" in url else answers["rss"]))
    monkeypatch.setattr(lookup, "national", NATIONAL)
    for other in ("open_library", "google_books"):
        monkeypatch.setattr(lookup, other, lambda **k: [])
    monkeypatch.setattr(lookup.time, "sleep", lambda s: None)
    (got,), _ = lookup.check("9789553124289", "කාසි", "තාරකා වාසලමුදලිආරච්චි", "කාසි තාරකා වාසලමුදලිආරච්චි")
    assert (got["title"], got["author"], got["publisher"], got["place"], got["year"], got["language"], got["by_isbn"]) == (
        "කාසි", "තාරකා වාසලමුදලිආරච්චි", "සරසවි ප්‍රකාශකයෝ", "නුගේගොඩ", "2021", "Sinhala", True)
    assert "record" not in got
    # Several editions and no ISBN to tell them apart: the edition details are left for a person
    answers["rss"] = feed(item("a.1", "කාසි", "වාසලමුදලිආරච්චි, තාරකා", 2013), item("b.2", "කාසි", "වාසලමුදලිආරච්චි, තාරකා", 2021))
    (got,), _ = lookup.check(None, "කාසි", "තාරකා", "කාසි තාරකා වාසලමුදලිආරච්චි")
    assert got["title"] == "කාසි" and not (got["year"] or got["publisher"] or got["isbn"])
    answers["rss"] = b"<html><p>down for maintenance"
    assert "unreadable" in lookup.check(None, "කාසි", "", "කාසි")[1]


def test_misprinted_isbn_is_caught_and_the_barcode_digits_used(client, monkeypatch):
    """A real book: the publisher printed the ISBN of another title in the series above the right barcode."""
    text = "ෆර්ඩිනන්ඩි මැගලන්\nISBN 978-955-683-201-3\n9789556332181\nBOOK CODE 09010970"
    assert extract.find_isbn(text) == "9789556832013"
    others = extract.other_isbns(text)
    assert "9789556832181" in others and len(others) <= 4   # one digit of the barcode number was misread
    books = {"9789556832013": "තෝමස් එඩිසන්", "9789556832181": "ෆර්ඩිනන්ඩ් මැගලන්"}
    monkeypatch.setattr(lookup, "open_library", lambda isbn=None, **k: [dict(MATCH, title=books[isbn], author="කුමාරි ගුණරත්න", isbn=isbn)] if isbn in books else [])
    monkeypatch.setattr(lookup, "google_books", lambda **k: [])
    monkeypatch.setattr(lookup.time, "sleep", lambda s: None)
    found, _ = lookup.check("9789556832013", "ෆර්ඩිනන්ඩි මැගලන්", "", text, others)
    assert [f["isbn"] for f in found] == ["9789556832181"] and not found[0]["by_isbn"] and found[0]["seen_isbn"]
    assert "තෝමස් එඩිසන්" in found[0]["note"]


def test_long_sinhala_subtitle_is_not_taken_for_an_author():
    line = lambda text, h, y: {"text": text, "h": h, "y": y, "x": 0, "conf": .9}
    g = extract.guess([line("ලොව වටා යාත්‍රා කළ පළමුවැන්නා", 22, 1), line("ෆර්ඩිනන්ඩ් මැගලන්", 90, 2)], [line("පොත්\u200c එකතුව", 27, 1)])
    assert g["title"] == "ෆර්ඩිනන්ඩ් මැගලන්" and "author" not in g and "publisher" not in g


def test_number_title_and_author_in_another_script(client, monkeypatch):
    """A real cover: 08:45, a novel by GIHAN MENDIS, catalogued nationally as 08 : 45 : ... by ගිහාන් මෙන්ඩිස්."""
    line = lambda text, h, y, conf=.99: {"text": text, "h": h, "y": y, "x": 0, "conf": conf}
    front = [line("08:45", 112, 70), line("5 80530 @e.?", 33, 201, .58), line("ANOVELBY", 27, 888), line("GIHAN MENDIS", 40, 914)]
    g = extract.guess(front)
    assert (g["title"], g["author"]) == ("08:45", "Gihan Mendis")
    assert extract.guess([line("The Mahavamsa", 60, 1), line("1912", 62, 2)])["title"] == "The Mahavamsa"   # a date is not a title
    feed = ('<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><item><title>08 : 45  : එක හිතක හිත් දෙකක් //</title>'
            '<link>https://x/Record/</link><dc:creator>මෙන්ඩිස්, ගිහාන්</dc:creator></item></channel></rss>').encode()
    class Answer:
        status_code, content = 200, feed
    monkeypatch.setattr(lookup.HTTP, "get", lambda url, params, timeout: Answer)
    monkeypatch.setattr(lookup, "national", NATIONAL)
    for other in ("open_library", "google_books"):
        monkeypatch.setattr(lookup, other, lambda **k: [])
    (got,), _ = lookup.check(None, g["title"], g["author"], "\n".join(l["text"] for l in front))
    assert (got["title"], got["subtitle"], got["author"], got["score"]) == ("08:45", "එක හිතක හිත් දෙකක්", "ගිහාන් මෙන්ඩිස්", 1.0)
    for a, b in (("වික්‍රමසිංහ", "wickramasinghe"), ("අජිත්", "ajith"), ("ගුණරත්න", "gunaratne")):
        assert lookup.coverage(a, [b]) == 1.0
    assert lookup.coverage("ගුණරත්න", ["mendis", "amarasinghe"]) == 0
