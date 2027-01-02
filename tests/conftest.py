import os
import sys
import tempfile
from pathlib import Path

os.environ["RASSL_DATA"] = tempfile.mkdtemp()   # never touch the real library
sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]

import pytest

from library import app, cloud, db, lookup


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(cloud, "config", dict)   # tests must never reach the real website
    monkeypatch.setattr(lookup, "national", lambda **k: [])   # nor any real catalogue
    db.init()
    with db.tx() as c:
        for t in ("loans", "books", "members", "settings", "audit", "public_covers"):
            c.execute(f"DELETE FROM {t}")
    db.save_secrets(password="", github_token="", gemini_key="", firebase_login="")
    a = app.create_app()
    c = a.test_client()
    c.environ_base["HTTP_X_LIBRARY"] = "1"
    assert c.post("/api/login", json={"password": "correct horse"}).status_code == 200
    return c
