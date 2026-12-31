"""Start the library system and open it in the browser."""
import logging
import os
import threading
import webbrowser

from waitress import serve

from library import app, worker

if __name__ == "__main__":
    port = int(os.environ.get("RASSL_PORT", 8848))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M")
    a = app.create_app()
    worker.start()
    url = f"http://localhost:{port}"
    print(f"\n  Library system is running at {url}\n  Keep this window open. Close it to stop.\n")
    if not os.environ.get("RASSL_NO_BROWSER"):
        threading.Timer(1.5, webbrowser.open, [url]).start()
    serve(a, host="127.0.0.1", port=port, threads=8, max_request_body_size=2 * 1024 ** 3)
