"""What the desktop icon runs: fetch the newest version, then start the library system.

Rules: no internet, or a bad update, must never stop the library from opening; and data/ is never touched.
"""
import os
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = os.environ.get("RASSL_PORT", "8848")
BRANCH = "main"


def find_git():
    places = [Path(os.environ.get("ProgramFiles", "")) / "Git/cmd/git.exe",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Git/cmd/git.exe"]
    return shutil.which("git") or next((str(p) for p in places if p.is_file()), None)


def git(*args, root=ROOT, timeout=120):
    # Never stop to ask for a password; accept a folder that another Windows user installed.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    r = subprocess.run([find_git(), "-c", f"safe.directory={root.as_posix()}", "-c", "user.name=Library", "-c", "user.email=library@localhost", *args],
                       cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
    return r.stdout.strip()


def install(root):
    return subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt"], cwd=root).returncode == 0


def works(root):
    """Does this version at least load?"""
    return subprocess.run([sys.executable, "-c", "import library.app, library.worker"], cwd=root).returncode == 0


def save_copy(root):
    """Back up the database before a new version opens it. Keeps the last five."""
    data = Path(os.environ.get("RASSL_DATA", root / "data"))
    if (data / "library.db").exists():
        from library import backup
        folder = data / "backups"
        folder.mkdir(exist_ok=True)
        backup.make(folder / f"before-update-{datetime.now():%Y-%m-%d-%H%M%S}.zip")
        for old in sorted(folder.glob("before-update-*.zip"))[:-5]:
            old.unlink()


def update(root=ROOT):
    """Bring the program to the newest version. Returns a line to show the librarian."""
    if not find_git() or not (root / ".git").exists():
        return "Updates are off: this copy was not installed with install.ps1."
    try:
        git("fetch", "--quiet", "origin", BRANCH, root=root)
    except (RuntimeError, subprocess.TimeoutExpired):
        return "No update check: GitHub could not be reached. Starting the present version."
    old, new = git("rev-parse", "HEAD", root=root), git("rev-parse", "FETCH_HEAD", root=root)
    if old == new:
        return "This is the newest version."
    changed = git("diff", "--name-only", old, new, root=root).splitlines()
    program = [f for f in changed if not f.startswith("docs/data/")]   # the rest is the catalogue this computer published
    try:
        if program:
            print("  Installing an update. Please wait.")
            save_copy(root)
        if git("status", "--porcelain", "--untracked-files=no", root=root):
            git("stash", "push", "--quiet", "-m", "Edits found on this computer before an update", root=root)   # kept, not lost
        git("merge", "--ff-only", "--quiet", new, root=root)
        if "requirements.txt" in program and not install(root):
            raise RuntimeError("a needed component could not be installed")
        if program and not works(root):
            raise RuntimeError("the new version does not start")
    except Exception as e:
        git("reset", "--hard", "--quiet", old, root=root)
        if "requirements.txt" in program:
            install(root)
        return f"The update was undone and the previous version is starting. Tell the person who maintains the system: {e}"
    return "Updated to the newest version." if program else "This is the newest version."


def running():
    try:
        with urllib.request.urlopen(f"http://localhost:{PORT}/api/session", timeout=2) as r:
            return b"first_run" in r.read()
    except OSError:
        return False


def main():
    if running():
        print("  The library system is already open. Showing it in the browser.")
        webbrowser.open(f"http://localhost:{PORT}")
        return 0
    print("  Checking for updates")
    try:
        print("  " + update())
    except Exception as e:
        print(f"  The update check failed ({e}). Starting the present version.")
    return subprocess.run([sys.executable, "run.py"], cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
