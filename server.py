#!/usr/bin/env python3
"""My Tesla Stats local dashboard. Python 3.9+ standard library only."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import hmac
import json
import math
import secrets
import sqlite3
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analytics
import demo_data
import tesla_snapshot as ts

ASSETS = HERE / "dashboard"


class UserError(Exception):
    pass


def standalone(root, demo=False):
    data = analytics.collect(root, demo=demo)
    index = (ASSETS / "index.html").read_text(encoding="utf-8")
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    js = (ASSETS / "dashboard.js").read_text(encoding="utf-8")
    embedded = json.dumps(data, ensure_ascii=False, allow_nan=False)
    embedded = embedded.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    index = index.replace('<link rel="stylesheet" href="/dashboard.css">', "<style>\n" + css + "\n</style>")
    index = index.replace('<script src="/dashboard.js" defer></script>',
                          '<script id="embedded-data" type="application/json">' + embedded + "</script>")
    index = index.replace("</body>", "<script>\n" + js.replace("</script", "<" + chr(92) + "/script") + "\n</script>\n</body>")
    return index


def export_html(root, output=None, demo=False):
    root = Path(root)
    output = Path(output) if output else root / ("demo.html" if demo else "MyTeslaStats.html")
    output.write_text(standalone(root, demo=demo), encoding="utf-8")
    return output


class App:
    def __init__(self, root, demo=False, transport=None):
        self.root = Path(root).resolve()
        self.demo = demo
        self.transport = transport
        self.csrf = secrets.token_urlsafe(32)
        self.lock = threading.RLock()

    def data(self):
        data = analytics.collect(self.root, demo=self.demo)
        data["csrf"] = self.csrf
        return data

    def refresh(self):
        if self.demo:
            raise UserError("Demo mode uses example data and does not contact Tesla.")
        cfg = analytics.load_config(self.root)
        if cfg.get("mode") != "both":
            raise UserError("This dashboard only views imported exports. Refresh on the computer that runs the collector.")
        if not (self.root / "secrets" / "tokens.json").exists():
            raise UserError("Authorize this computer first with tesla_snapshot.py auth-url and exchange.")
        t = ts.Tracker(self.root, transport=self.transport)
        with t.locked():
            vin = t.resolve_vin()
            t.snapshot(vin=vin, wake=False, require_odometer=True)
            for kind in ("recent_alerts", "service_history"):
                try:
                    t.extras(kind, vin)
                except ts.TeslaError:
                    pass
        export_html(self.root)
        return {"message": "Reading saved."}

    def import_file(self, body):
        if self.demo:
            raise UserError("Leave demo mode before importing real data.")
        text = body.get("content")
        if not isinstance(text, str) or not text.strip():
            raise UserError("Choose an export file.")
        if len(text) > 8_000_000:
            raise UserError("That export is too large.")
        tmp = self.root / "data" / "incoming-export.json"
        tmp.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        t = ts.Tracker(self.root)
        try:
            with t.locked():
                added, skipped = ts.import_snapshots(t.db, tmp)
        finally:
            if tmp.exists():
                tmp.unlink()
        export_html(self.root)
        return {"message": "Imported %d new snapshots; %d already present or skipped." % (added, skipped)}

    def fsd_change(self, body, delete=False):
        if self.demo:
            raise UserError("Demo entries are examples. Leave demo mode to save your own log.")
        path = self.root / "data" / "fsd.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.lock:
            entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            if not isinstance(entries, list):
                raise UserError("Could not read data/fsd.json.")
            if delete:
                ident = body.get("id")
                remaining = [e for e in entries if e.get("id") != ident]
                if len(remaining) == len(entries):
                    raise UserError("FSD entry not found.")
                entries = remaining
            else:
                date = str(body.get("date") or "")
                try:
                    parsed = time.strptime(date, "%Y-%m-%d")
                except ValueError:
                    raise UserError("Enter a valid date.") from None
                if time.strftime("%Y-%m-%d", parsed) != date:
                    raise UserError("Enter a valid date.")
                values = []
                for key in ("fsd_miles", "total_miles"):
                    try:
                        if isinstance(body.get(key), bool):
                            raise ValueError()
                        n = float(body.get(key))
                    except (TypeError, ValueError):
                        raise UserError("Enter FSD miles and total miles as numbers.") from None
                    if not math.isfinite(n) or n < 0:
                        raise UserError("Distance must be zero or greater.")
                    values.append(n)
                if values[0] > values[1]:
                    raise UserError("FSD distance cannot be greater than total distance.")
                note = body.get("note")
                if note is None:
                    note = ""
                if not isinstance(note, str):
                    raise UserError("Enter the note as text.")
                note = note.strip()
                if len(note) > 160:
                    raise UserError("The note can be at most 160 characters.")
                software = None
                tracker = analytics.read_db(self.root / "data" / "tesla.sqlite3")
                history = analytics.build_history(tracker["snapshots"])
                cfg = analytics.load_config(self.root)
                tz = analytics.zone(cfg.get("timezone"))
                import datetime as dt
                # For a backdated entry, use the software known on that date.
                today = dt.datetime.now(tz).date().isoformat()
                for h in reversed(history):
                    if not h.get("software"):
                        continue
                    day = dt.datetime.fromtimestamp(h["time"], tz).date().isoformat()
                    if date >= today or day <= date:
                        software = str(h["software"]).split(" ")[0][:60]
                        break
                entry = {"id": secrets.token_hex(8), "date": date, "fsd_miles": values[0], "total_miles": values[1]}
                if software:
                    entry["software"] = software
                if note:
                    entry["note"] = note
                entries = [e for e in entries if e.get("date") != date]
                entries.append(entry)
                entries.sort(key=lambda e: e["date"])
            analytics.atomic_json(path, entries)
            export_html(self.root)
        return {"message": "FSD entry deleted." if delete else "FSD entry saved."}

    def settings(self, body):
        if self.demo:
            raise UserError("Demo settings are examples.")
        body = dict(body)
        if "original_range_miles" in body:
            raw = body["original_range_miles"]
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                body["original_range_miles"] = None
            else:
                value = analytics.positive(raw)
                if value is None or not 50 <= value <= 1000:
                    raise UserError("Original 100% rated range must be between 50 and 1,000 miles (about 80.5 to 1,609 km).")
                body["original_range_miles"] = value
        with self.lock:
            try:
                cfg = analytics.save_config(self.root, body)
            except ValueError as e:
                raise UserError(str(e)) from None
            export_html(self.root)
        return {"message": "Settings saved.", "config": cfg}


def safe_message(e):
    if isinstance(e, (UserError, ts.TeslaError)):
        return str(e)
    if isinstance(e, sqlite3.Error):
        return "Could not access the local vehicle database."
    if isinstance(e, OSError):
        return "Could not read or write a local file."
    return "Something went wrong. Try again."


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, app):
        if address[0] != "127.0.0.1":
            raise ValueError("The dashboard binds only to 127.0.0.1.")
        self.app = app
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "MyTeslaStats"

    def log_message(self, *args):
        pass

    def send(self, status, body, content_type="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            if content_type.startswith("application/json"):
                body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        port = self.server.server_address[1]
        return (self.headers.get("Host") or "") in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    def do_GET(self):
        if not self.valid_host():
            self.send(403, {"error": "Invalid host."})
            return
        path = urllib.parse.urlsplit(self.path).path
        app = self.server.app
        try:
            static = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
                "/dashboard.js": ("dashboard.js", "application/javascript; charset=utf-8"),
            }
            if path in static:
                name, typ = static[path]
                self.send(200, (ASSETS / name).read_bytes(), typ)
            elif path == "/api/health":
                self.send(200, {"app": "my-tesla-stats"})
            elif path == "/api/data":
                self.send(200, app.data())
            elif path == "/MyTeslaStats.html":
                content = export_html(app.root, demo=app.demo).read_bytes()
                self.send(200, content, "text/html; charset=utf-8",
                          {"Content-Disposition": 'attachment; filename="MyTeslaStats.html"'})
            else:
                self.send(404, {"error": "Not found."})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": safe_message(e)})

    def do_POST(self):
        app = self.server.app
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        token = self.headers.get("X-CSRF-Token") or ""
        if (not self.valid_host()
                or (origin and origin not in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port))
                or not hmac.compare_digest(token.encode(), app.csrf.encode())):
            self.send(403, {"error": "Request rejected. Reload the dashboard."})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > 8_500_000:
                raise UserError("Request is too large.")
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                raise UserError("Expected a JSON request.")
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise UserError("Expected a JSON object.")
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/refresh":
                result = app.refresh()
            elif path == "/api/import":
                result = app.import_file(body)
            elif path == "/api/fsd":
                result = app.fsd_change(body)
            elif path == "/api/fsd/delete":
                result = app.fsd_change(body, delete=True)
            elif path == "/api/settings":
                result = app.settings(body)
            else:
                self.send(404, {"error": "Not found."})
                return
            self.send(200, result)
        except ValueError:
            self.send(400, {"error": "Invalid request."})
        except (UserError, ts.TeslaError) as e:
            self.send(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send(500, {"error": safe_message(e)})


def main(argv=None):
    p = argparse.ArgumentParser(description="My Tesla Stats dashboard")
    p.add_argument("command", nargs="?", choices=("serve", "export", "demo"), default="serve")
    p.add_argument("--root", type=Path, default=HERE)
    p.add_argument("--output", type=Path)
    p.add_argument("--open", action="store_true")
    p.add_argument("--demo", action="store_true", help="Show clearly labeled example data")
    p.add_argument("--port", type=int)
    args = p.parse_args(argv)
    root = args.root.resolve()
    demo = args.demo or args.command == "demo"
    if demo:
        demo_data.build(root)
    if args.command == "export":
        print("Saved %s" % export_html(root, args.output, demo=demo))
        return 0

    cfg = analytics.load_config(root)
    port = args.port or int(cfg.get("port") or 8767)
    app = App(root, demo=demo)
    url = "http://127.0.0.1:%d/" % port
    try:
        server = Server(("127.0.0.1", port), app)
    except OSError:
        print("Port %d is being used by another program. Close it or choose another port." % port, file=sys.stderr)
        return 1
    try:
        export_html(root, demo=demo)
    except (OSError, sqlite3.Error, UserError):
        print("Could not write the offline page; continuing.", file=sys.stderr)
    print(("Demo dashboard" if demo else "My Tesla Stats") + ": " + url)
    print("Keep this window open. Press Control-C to stop.", flush=True)
    listener = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    listener.start()
    if args.open:
        webbrowser.open(url)
    try:
        while listener.is_alive():
            listener.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
