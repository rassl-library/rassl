import subprocess

import pytest

import launch


def sh(cwd, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A maintainer's copy, a 'GitHub', and the librarian's computer."""
    dev, hub, pc = tmp_path / "dev", tmp_path / "hub.git", tmp_path / "pc"
    (dev / "library").mkdir(parents=True)
    (dev / "docs/data").mkdir(parents=True)
    sh(tmp_path, "init", "-q", "-b", "main", "dev")
    for f, t in {".gitignore": "/data/\n", "requirements.txt": "", "library/__init__.py": "", "library/app.py": "V=1\n",
                 "library/worker.py": "", "docs/data/books.json": "[]"}.items():
        (dev / f).write_text(t)
    sh(dev, "add", "-A"); sh(dev, "commit", "-qm", "1")
    sh(tmp_path, "clone", "-q", "--bare", "dev", "hub.git"); sh(tmp_path, "clone", "-q", "hub.git", "pc")
    (pc / "data").mkdir()
    (pc / "data/library.db").write_text("PRECIOUS")
    copies = []
    monkeypatch.setattr(launch, "save_copy", copies.append)

    def release(**files):
        for f, t in files.items():
            (dev / f.replace("__", "/").replace("_py", ".py").replace("_txt", ".txt").replace("_json", ".json")).write_text(t)
        sh(dev, "commit", "-qam", "next"); sh(dev, "push", "-q", str(hub), "main")
    yield pc, release, copies, hub
    assert (pc / "data/library.db").read_text() == "PRECIOUS"


def test_gets_an_update(pc):
    root, release, copies, _ = pc
    assert "newest" in launch.update(root) and not copies
    release(library__app_py="V=2\n")
    assert launch.update(root).startswith("Updated")
    assert (root / "library/app.py").read_text() == "V=2\n" and len(copies) == 1


def test_published_catalogue_is_not_called_an_update(pc):
    root, release, copies, _ = pc
    release(docs__data__books_json="[1]")
    assert launch.update(root) == "This is the newest version." and not copies
    assert (root / "docs/data/books.json").read_text() == "[1]"


def test_broken_update_is_undone(pc):
    root, release, _, _ = pc
    release(library__app_py="this is not python\n")
    assert "undone" in launch.update(root)
    assert (root / "library/app.py").read_text() == "V=1\n"
    release(library__app_py="V=3\n")
    assert launch.update(root).startswith("Updated")


def test_uninstallable_update_is_undone(pc, monkeypatch):
    root, release, _, _ = pc
    monkeypatch.setattr(launch, "install", lambda r: False)
    release(requirements_txt="something\n", library__app_py="V=2\n")
    assert "undone" in launch.update(root) and (root / "library/app.py").read_text() == "V=1\n"


def test_edits_on_the_computer_do_not_block_updates(pc):
    root, release, _, _ = pc
    (root / "library/app.py").write_text("V=99\n")
    release(library__app_py="V=2\n")
    assert launch.update(root).startswith("Updated") and (root / "library/app.py").read_text() == "V=2\n"
    assert "V=99" in sh(root, "stash", "show", "-p")


def test_no_internet(pc):
    root, _, _, hub = pc
    hub.rename(hub.with_name("gone"))
    assert "could not be reached" in launch.update(root)
