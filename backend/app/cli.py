"""`testpilot ui` starts the server on 127.0.0.1 and opens the browser."""
from __future__ import annotations

import argparse
import threading
import time
import webbrowser


def main() -> None:
    parser = argparse.ArgumentParser(prog="testpilot")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ui = sub.add_parser("ui", help="Start the Test Pilot web app")
    ui.add_argument("--port", type=int, default=None)
    ui.add_argument("--no-open", action="store_true", help="Don't open the browser")
    ui.add_argument("--reload", action="store_true", help="Auto-reload on code changes (development)")
    args = parser.parse_args()

    if args.cmd == "ui":
        import uvicorn

        from app.config import get_settings

        port = args.port or get_settings().port
        url = f"http://127.0.0.1:{port}"
        if not args.no_open:
            threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()
        print(f"Test Pilot running at {url}  (Ctrl+C to stop)")
        # Open WebSockets (the job pages) shouldn't keep Ctrl+C waiting
        uvicorn.run("app.main:app", host="127.0.0.1", port=port, reload=args.reload, log_level="info",
                    timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
