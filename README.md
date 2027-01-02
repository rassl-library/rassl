# RASSL library system

Library system for the Royal Asiatic Society of Sri Lanka. It runs on one computer in the library and keeps working without internet. The public searches a small website that holds only book details and availability. Everything it uses is free.

| Tab | What it does |
|---|---|
| Scan | Photographs the front and back of each book by itself, then reads them in English, Sinhala and Tamil |
| Review | Shows the photos beside the details so a person can confirm or correct them |
| Books | Search, edit, add by hand, print spine labels |
| Members | Registration with photo, and printing of membership cards with a barcode |
| Loans | Issue, return, renew, overdue list. This is what decides "Available" on the website |
| Admin | Publishing, backups, spreadsheet import and export, settings |

## Install (Windows 10 or 11)

On the library computer, open **PowerShell** from the Start menu, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/rassl-library/rassl/main/install.ps1 | iex
```

It installs Git, Python and Tesseract, puts the system in `C:\RASSL` and adds a **RASSL Library** icon to the desktop. Say Yes if Windows asks for permission. The first time you open it, you set the staff password.

## Updates

The desktop icon gets the newest version from `main` each time the system is opened, then starts it. To update a computer that is already running the system, close its black window and double-click the icon again.

- No token is needed, because this repository is public.
- Without internet, the present version starts as usual.
- If an update cannot be installed or does not load, it is undone and the previous version starts.
- The database is backed up before each update, and `data` is never touched.

Whatever is merged into `main` reaches the library, so test changes on a branch first.

If setup says Tesseract is missing, install it from <https://github.com/UB-Mannheim/tesseract/wiki> and run `C:\RASSL\setup.bat`.
On Linux or macOS, install Tesseract, then run `./setup.sh` and `.venv/bin/python run.py`.

## Scanning

Fix the camera above a plain table that contrasts with most covers, with steady light and no glare. Use at least a 1080p camera with autofocus.

1. Leave the table empty and press **Start camera**. It learns what the empty table looks like.
2. Type the shelf you are working on. Every book scanned gets that shelf.
3. Place a book face up and take your hands away. After one beep, turn it over. After two beeps it is saved; place the next one.

You never wait for the reading. It continues in the background and books queue up.

Many older books have no barcode and little on the cover. For those, turn on **Always photograph the title page too** under Camera options, or press T after a book.

## How details are checked

1. **Barcode.** The ISBN barcode is read directly. Its check digit exposes misreads.
2. **Offline text reading.** RapidOCR finds the lines and reads Latin script. Tesseract reads Sinhala and Tamil lines. Both run on this computer.
3. **Free library catalogues.** Sri Lanka's National Virtual Union Catalogue (best for Sinhala and Tamil), Open Library and Google Books are searched by ISBN, or by title and author. The record is compared with the words on the cover.
4. **Gemini AI, optional.** Only for books steps 1 to 3 could not confirm. The free allowance is limited, so these wait in a queue and continue the next day.

A book is filed without review only when the barcode, the online record and the cover all agree, and no other copy exists. Everything else goes to Review, with suggestions to accept by clicking.

## Free keys (Admin, Settings)

| Key | Where | Needed? |
|---|---|---|
| Google Books | [Google Cloud console](https://console.cloud.google.com/apis/library/books.googleapis.com): enable Books API, create an API key | Recommended. Without it Google often refuses |
| Gemini | [Google AI Studio](https://aistudio.google.com/apikey) | Optional. Leave billing off and it cannot cost anything. On the free tier Google may use what is sent; only book photos are sent |

## Public website

GitHub Pages hosts the search page. Firebase Firestore holds the book list, what is on loan, and small front covers. Everything fits the free Spark plan, so never add a payment card.

1. In the [Firebase console](https://console.firebase.google.com), signed in as `rassl.library@gmail.com`, create a project.
2. **Firestore Database**: create a database in Standard edition, location `asia-south1` (Mumbai), production mode. Under **Rules**, paste `firebase/firestore.rules` and publish.
3. **Authentication**: turn on **Google** under Sign-in method. Under Settings, Authorized domains, add `localhost`.
4. **Project settings**: add a web app and copy `projectId`, `apiKey` and `authDomain` into `docs/firebase-config.json`. These identify the project and are not secret; the rules protect the data.
5. In the GitHub repository open **Settings, Pages** and choose `main` and `/docs`.
6. In the library app open Admin, press **Sign in with Google** once, then **Publish now**.

After that, changes appear on the website within about a minute. Do not turn on Firebase Storage: it needs a paid plan. If it is ever on, use `firebase/storage.rules`, which keeps it shut.

To hand the project over, add the new owner under Project settings, Users and permissions. To change the admin account, change the address in `firebase/firestore.rules` and in `library/cloud.py`.

Without a project in `docs/firebase-config.json`, the app publishes files to this repository with a GitHub token instead, without covers.

The site is at `https://rassl-library.github.io/rassl/`. To show it at `royalasiaticsociety.lk/library`, add this to that page:

```html
<iframe src="https://rassl-library.github.io/rassl/" title="Library catalogue" style="width:100%;height:90vh;border:0"></iframe>
```

## Where things are kept

Everything private is in the `data` folder: database, photos, backups, password and keys. This repository is public, so `data` is excluded from it. Never upload that folder.

A backup is made daily and the last 30 are kept. Set a **second backup folder** on a USB drive or synced folder in Admin; otherwise a broken disk loses everything. Backups do not contain the password or keys.

## For developers

Python (Flask, SQLite) and plain JavaScript, no build step. `library/` is the local app and `docs/` is the public site.

```
pip install -r requirements.txt pytest
python -m pytest tests
node --test tests/detector.test.mjs
npx firebase-tools emulators:exec --project demo-rassl --only auth,firestore "python -m pytest tests/test_firebase.py"
```

The cover-reading tests need Tesseract with `sin` and `tam`, the Noto fonts and Playwright. They are skipped otherwise.
Fonts: Abhaya Libre and Yaldevi, SIL Open Font License.
