#!/usr/bin/env python3
"""Local, read-only Tesla Fleet API snapshot tracker. Standard library only (Python 3.9+)."""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
import getpass
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
REGIONS = {
    "NA": "https://fleet-api.prd.na.vn.cloud.tesla.com",
    "EU": "https://fleet-api.prd.eu.vn.cloud.tesla.com",
}
API = REGIONS["NA"]
TOKEN_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
AUTH_URL = "https://auth.tesla.com/oauth2/v3/authorize"
SCOPES = "openid offline_access vehicle_device_data"
DEFAULT_DOMAIN = ""
DEFAULT_REDIRECT = "http://localhost:8767/callback"
PUBLIC_KEY = Path("public/.well-known/appspecific/com.tesla.3p.public-key.pem")

# Micro-dollars. Verified against developer.tesla.com on 2026-12-28.
PRICES = {
    "vehicles": 0,
    "vehicle": 0,
    "vehicle_data_cached": 0,
    "vehicle_data": 2000,
    "recent_alerts": 0,
    "service_history": 0,
    "wake_up": 20000,
    "register": 0,
}
LIMIT_MICRO = 8_000_000
FREE_STATUSES = {301, 302, 401, 403, 404, 429}
BAR_TO_PSI = 14.503773773
TIRES = (("fl", "Front left"), ("fr", "Front right"), ("rl", "Rear left"), ("rr", "Rear right"))
DEFAULT_TZ = "UTC"




def load_settings(base):
    path = Path(base) / "config.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise TeslaError("Could not read config.json.") from None
    return data if isinstance(data, dict) else {}


def lock_file(fd):
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    if os.fstat(fd).st_size == 0:
        os.write(fd, b"0")
        os.lseek(fd, 0, os.SEEK_SET)
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            return
        except OSError:
            time.sleep(0.2)


def unlock_file(fd):
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


class TeslaError(Exception):
    pass


class APIError(TeslaError):
    def __init__(self, status, code=""):
        self.status = status
        self.code = code
        super().__init__("Tesla returned HTTP %s%s" % (status, (" (" + code + ")") if code else ""))


class BudgetError(TeslaError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_transport(method, url, headers, body):
    """Return (status, parsed JSON). Never forward credentials through redirects."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context))
    try:
        try:
            resp = opener.open(req, timeout=30)
        except urllib.error.HTTPError as e:
            resp = e
        with contextlib.closing(resp):
            status = resp.getcode()
            raw = resp.read()
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TeslaError("Network error communicating with Tesla (%s)." % type(e).__name__) from None
    if not raw:
        return status, {}
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return status, None


def number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def obj(v):
    return v if isinstance(v, dict) else {}


def jwt_scopes(token):
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8"))
        scp = payload.get("scp", payload.get("scope"))
        if isinstance(scp, str):
            return scp.replace(",", " ").split()
        if isinstance(scp, list):
            return scp
    except (AttributeError, IndexError, ValueError, UnicodeError):
        pass
    return None


def atomic_write(path, text):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def parse_env(path):
    result = {}
    if not path.exists():
        return result
    if path.stat().st_mode & 0o077:
        raise TeslaError("secrets/%s must be readable only by you. Run chmod 600 on that file." % path.name)
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise TeslaError("Invalid line %d in secrets/%s." % (n, path.name))
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            raise TeslaError("Invalid variable name on line %d in secrets/%s." % (n, path.name))
        if value[:1] in ("'", '"'):
            q = value[0]
            end = value.find(q, 1)
            if end < 0:
                raise TeslaError("Unclosed quote on line %d in secrets/%s." % (n, path.name))
            rest = value[end + 1:].strip()
            if rest and not rest.startswith("#"):
                raise TeslaError("Unexpected text on line %d in secrets/%s." % (n, path.name))
            value = value[1:end]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        result[key] = value
    return result


def clean_domain(value):
    value = (value or "").strip().lower()
    if not re.match(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", value):
        raise TeslaError("Domain must be a bare hostname, for example yourname.github.io.")
    return value


def clean_vin(value):
    value = (value or "").strip().upper()
    if not re.match(r"^[A-Z0-9]{11,17}$", value):
        raise TeslaError("Invalid vehicle VIN.")
    return value


def fmt(v, digits=1, suffix=""):
    return "n/a" if v is None else ("%.*f%s" % (digits, v, suffix))


class Tracker:
    def __init__(self, base=BASE_DIR, transport=None, env=None, clock=None, sleep=None, out=None):
        self.base = Path(base)
        self.secret_dir = self.base / "secrets"
        self.data_dir = self.base / "data"
        self.transport = transport or http_transport
        self.env = os.environ if env is None else env
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.out = out or print
        self.db = None
        self.config = {}

    # ---------- local state ----------
    def dirs(self):
        for d in (self.secret_dir, self.data_dir):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(str(d), 0o700)

    @contextlib.contextmanager
    def locked(self):
        self.dirs()
        fd = os.open(str(self.secret_dir / ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            lock_file(fd)
            self.load_config()
            self.open_db()
            yield self
        finally:
            if self.db is not None:
                self.db.close()
                self.db = None
            unlock_file(fd)
            os.close(fd)

    def load_config(self):
        cfg = parse_env(self.secret_dir / ".env")
        settings = load_settings(self.base)
        if settings.get("public_key_domain"):
            cfg.setdefault("TESLA_DOMAIN", settings["public_key_domain"])
        if settings.get("region"):
            cfg.setdefault("TESLA_REGION", settings["region"])
        for k, v in self.env.items():
            if k.startswith("TESLA_") and v:
                cfg[k] = v
        self.config = cfg
        region = str(cfg.get("TESLA_REGION") or "NA").strip().upper()
        if region not in REGIONS:
            raise TeslaError("Region must be NA or EU.")
        self.api_base = REGIONS[region]
        self.region = region

    def setting(self, key, required=True, default=None):
        value = self.config.get(key) or default
        if required and not value:
            raise TeslaError("Missing %s. Set it as an environment variable or in secrets/.env." % key)
        return value

    def open_db(self):
        path = self.data_dir / "tesla.sqlite3"
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(str(path), 0o600)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vin TEXT NOT NULL,
            collected_at REAL NOT NULL,
            source TEXT NOT NULL,
            vehicle_time REAL,
            charge_time REAL,
            odometer REAL,
            battery_level REAL,
            battery_range REAL,
            full_range REAL,
            charging_state TEXT,
            outside_temp REAL,
            tire_fl REAL, tire_fr REAL, tire_rl REAL, tire_rr REAL,
            tire_warnings TEXT,
            data_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at REAL NOT NULL,
            month TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            status INTEGER,
            cost_micro INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS monthly_usage (
            month TEXT PRIMARY KEY,
            requests INTEGER NOT NULL DEFAULT 0,
            cost_micro INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS extras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vin TEXT NOT NULL,
            collected_at REAL NOT NULL,
            kind TEXT NOT NULL,
            data_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """)
        self.db.commit()

    def read_secret(self, name):
        path = self.secret_dir / name
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raise TeslaError("Cannot read secrets/%s." % name) from None

    def write_secret(self, name, data):
        atomic_write(self.secret_dir / name, json.dumps(data, indent=2) + "\n")

    def configure(self):
        path = self.secret_dir / ".env"
        current = parse_env(path)
        self.out("Enter Tesla app credentials. Leave a field blank to keep its existing value.")
        values = [
            ("TESLA_CLIENT_ID", "Client ID", False),
            ("TESLA_CLIENT_SECRET", "Client secret", True),
            ("TESLA_DOMAIN", "Public-key domain (hostname only)", False),
            ("TESLA_VIN", "VIN (optional with one vehicle)", False),
        ]
        for key, label, hidden in values:
            value = (getpass.getpass(label + ": ") if hidden else input(label + ": ")).strip()
            if value:
                if any(c in value for c in "'\r\n"):
                    raise TeslaError("Unsupported character in %s." % key)
                if key == "TESLA_DOMAIN":
                    value = clean_domain(value)
                if key == "TESLA_VIN":
                    value = clean_vin(value)
                current[key] = value
        lines = []
        for k, v in current.items():
            if "'" in v or "\n" in v or "\r" in v:
                raise TeslaError("Unsupported character in %s." % k)
            lines.append("%s='%s'" % (k, v))
        atomic_write(path, "\n".join(lines) + "\n")
        self.load_config()
        self.out("Saved secrets/.env with permissions 600.")

    # ---------- usage ----------
    def month(self, zone="UTC"):
        return dt.datetime.fromtimestamp(self.clock(), ZoneInfo(zone)).strftime("%Y-%m")

    def usage(self):
        row = self.db.execute("SELECT requests, cost_micro FROM monthly_usage WHERE month=?", (self.month(),)).fetchone()
        return (row["requests"], row["cost_micro"]) if row else (0, 0)

    def budget_used(self):
        # Tesla does not document the billing time zone. Use the highest count
        # among plausible calendar months around a month boundary.
        months = {self.month(z) for z in ("UTC", "Pacific/Honolulu", "Pacific/Kiritimati")}
        used = 0
        for m in months:
            row = self.db.execute("SELECT cost_micro FROM monthly_usage WHERE month=?", (m,)).fetchone()
            if row:
                used = max(used, row["cost_micro"])
        return used

    def check_budget(self, cost):
        if cost and self.budget_used() + cost >= LIMIT_MICRO:
            raise BudgetError("Monthly Tesla usage limit reached: next call was blocked to stay below $8.00.")

    def reserve(self, endpoint):
        cost = PRICES[endpoint]
        self.check_budget(cost)
        month = self.month()
        with self.db:
            cur = self.db.execute(
                "INSERT INTO usage_events(at,month,endpoint,status,cost_micro) VALUES (?,?,?,?,?)",
                (self.clock(), month, endpoint, None, cost),
            )
            self.db.execute(
                """INSERT INTO monthly_usage(month,requests,cost_micro) VALUES (?,1,?)
                   ON CONFLICT(month) DO UPDATE SET requests=requests+1,
                   cost_micro=cost_micro+excluded.cost_micro""",
                (month, cost),
            )
        return cur.lastrowid, month, cost

    def settle(self, reservation, status):
        event_id, month, cost = reservation
        charged = cost
        if status >= 500 or status in FREE_STATUSES:
            charged = 0
        with self.db:
            self.db.execute("UPDATE usage_events SET status=?,cost_micro=? WHERE id=?", (status, charged, event_id))
            self.db.execute(
                "UPDATE monthly_usage SET cost_micro=cost_micro-? WHERE month=?",
                (cost - charged, month),
            )

    def show_usage(self):
        requests, cost = self.usage()
        self.out("Usage for %s (UTC): %d API requests, estimated $%.3f; collector stops paid calls before $8.00."
                 % (self.month(), requests, cost / 1e6))
        for r in self.db.execute(
            "SELECT endpoint,COUNT(*) n,SUM(cost_micro) c FROM usage_events WHERE month=? GROUP BY endpoint ORDER BY endpoint",
            (self.month(),),
        ):
            self.out("  %-22s %5d  $%.3f" % (r["endpoint"], r["n"], r["c"] / 1e6))

    # ---------- authentication ----------
    def token_request(self, fields):
        body = urllib.parse.urlencode(fields).encode("utf-8")
        status, data = self.transport(
            "POST", TOKEN_URL,
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body,
        )
        if not 200 <= status < 300:
            code = safe_error(data)
            raise APIError(status, code)
        if not isinstance(data, dict) or not data.get("access_token"):
            raise TeslaError("Tesla token response did not contain an access token.")
        return data

    def save_tokens(self, data, client_id):
        now = self.clock()
        if not data.get("refresh_token"):
            raise TeslaError("Tesla did not return a refresh token. Authorize again and grant offline access.")
        # Persist rotated tokens before doing anything else.
        saved = {
            "client_id": client_id,
            "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires_at": now + float(data.get("expires_in") or 0),
            "refresh_obtained_at": now,
            "scopes": jwt_scopes(data["access_token"]),
        }
        self.write_secret("tokens.json", saved)
        return saved

    def refresh(self):
        saved = self.read_secret("tokens.json")
        if not saved:
            raise TeslaError("Not authorized yet. Run auth-url, then exchange.")
        client_id = self.setting("TESLA_CLIENT_ID")
        if saved.get("client_id") != client_id:
            raise TeslaError("Saved tokens belong to a different client ID. Authorize again.")
        try:
            data = self.token_request({
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": saved["refresh_token"],
            })
        except APIError as e:
            if e.status in (400, 401) or e.code == "login_required":
                raise TeslaError("Tesla rejected the refresh token (%s). Run auth-url and exchange again." % e) from None
            raise
        return self.save_tokens(data, client_id)["access_token"]

    def access_token(self):
        saved = self.read_secret("tokens.json")
        if not saved:
            raise TeslaError("Not authorized yet. Run auth-url, then exchange.")
        if saved.get("client_id") != self.setting("TESLA_CLIENT_ID"):
            raise TeslaError("Saved tokens belong to a different client ID. Authorize again.")
        if saved.get("access_token") and float(saved.get("expires_at") or 0) > self.clock() + 60:
            return saved["access_token"]
        return self.refresh()

    def register(self, domain=None):
        domain = clean_domain(domain or self.setting("TESLA_DOMAIN", False, DEFAULT_DOMAIN))
        partner = self.token_request({
            "grant_type": "client_credentials",
            "client_id": self.setting("TESLA_CLIENT_ID"),
            "client_secret": self.setting("TESLA_CLIENT_SECRET"),
            "audience": self.api_base,
            "scope": "openid vehicle_device_data",
        })
        result = self.raw_api("register", None, partner["access_token"], body={"domain": domain})
        self.out("Registered %s with Tesla Fleet API (%s). Public key: https://%s/%s"
                 % (obj(result.get("response")).get("domain", domain), self.region, domain,
                    ".well-known/appspecific/com.tesla.3p.public-key.pem"))

    def auth_url(self):
        client_id = self.setting("TESLA_CLIENT_ID")
        redirect = self.setting("TESLA_REDIRECT_URI", False, DEFAULT_REDIRECT)
        state = secrets.token_urlsafe(32)
        self.write_secret("oauth_state.json", {
            "state": state, "client_id": client_id, "redirect_uri": redirect, "created_at": self.clock()
        })
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": SCOPES,
            "state": state,
            "nonce": secrets.token_urlsafe(32),
            "prompt_missing_scopes": "true",
            "require_requested_scopes": "true",
            "show_keypair_step": "false",
            "locale": "en-US",
        }
        url = AUTH_URL + "?" + urllib.parse.urlencode(params)
        self.out(url)
        return url

    def exchange(self, value=None):
        if not value:
            value = getpass.getpass("Paste the full redirect URL from the browser address bar: ")
        value = value.strip().strip("<>").strip()
        pending = self.read_secret("oauth_state.json")
        if not pending:
            raise TeslaError("No pending authorization. Run auth-url first.")
        if self.clock() - float(pending["created_at"]) > 3600:
            raise TeslaError("Authorization link is more than an hour old. Run auth-url again.")
        client_id = self.setting("TESLA_CLIENT_ID")
        if pending["client_id"] != client_id:
            raise TeslaError("Client ID changed since auth-url. Run auth-url again.")
        parsed = urllib.parse.urlsplit(value)
        expected = urllib.parse.urlsplit(pending["redirect_uri"])
        if (parsed.scheme, parsed.netloc, parsed.path) != (expected.scheme, expected.netloc, expected.path):
            raise TeslaError("The pasted URL does not match the registered redirect URI.")
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        states = query.get("state", [])
        if len(states) != 1 or not hmac.compare_digest(states[0].encode(), pending["state"].encode()):
            raise TeslaError("OAuth state mismatch. Start again with auth-url.")
        if query.get("error"):
            raise TeslaError("Tesla authorization was not completed or was denied.")
        codes = query.get("code", [])
        if len(codes) != 1 or not codes[0]:
            raise TeslaError("The redirect URL contains no authorization code.")
        data = self.token_request({
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": self.setting("TESLA_CLIENT_SECRET"),
            "code": codes[0],
            "audience": self.api_base,
            "redirect_uri": pending["redirect_uri"],
        })
        saved = self.save_tokens(data, client_id)
        (self.secret_dir / "oauth_state.json").unlink()
        granted = saved.get("scopes")
        if granted is not None and "vehicle_device_data" not in granted:
            self.out("Warning: the granted token does not include vehicle_device_data.")
        self.out("Authorization saved to secrets/tokens.json (permissions 600).")

    # ---------- API ----------
    def raw_api(self, endpoint, access, token, params=None, body=None, wake_allowed=False):
        # Strict allowlist: no vehicle control commands exist here.
        if endpoint == "vehicles":
            method, path = "GET", "/api/1/vehicles"
        elif endpoint == "register":
            method, path = "POST", "/api/1/partner_accounts"
            if not isinstance(body, dict) or set(body) != {"domain"}:
                raise TeslaError("Invalid registration body.")
        elif endpoint in ("vehicle", "vehicle_data_cached", "vehicle_data", "recent_alerts", "service_history"):
            vin = clean_vin(access)
            method, path = "GET", "/api/1/vehicles/" + vin
            if endpoint != "vehicle":
                path += "/" + endpoint
        elif endpoint == "wake_up":
            raise TeslaError("This tracker never wakes the car.")
        else:
            raise TeslaError("Endpoint is not allowed.")
        url = self.api_base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json"}
        encoded = None
        if method == "POST":
            encoded = json.dumps(body if body is not None else {}).encode("utf-8")
        reservation = self.reserve(endpoint)
        status, data = self.transport(method, url, headers, encoded)
        self.settle(reservation, status)
        if not 200 <= status < 300:
            raise APIError(status, safe_error(data))
        if not isinstance(data, dict):
            raise TeslaError("Tesla returned an unreadable response for %s." % endpoint)
        return data

    def api(self, endpoint, vin=None, params=None, wake_allowed=False):
        token = self.access_token()
        try:
            return self.raw_api(endpoint, vin, token, params=params, wake_allowed=wake_allowed)
        except APIError as e:
            if e.status != 401:
                raise
        token = self.refresh()
        return self.raw_api(endpoint, vin, token, params=params, wake_allowed=wake_allowed)

    def list_vehicles(self):
        vehicles = []
        page = 1
        while True:
            data = self.api("vehicles", params={"page": page, "per_page": 100})
            items = data.get("response")
            if not isinstance(items, list):
                raise TeslaError("Unexpected vehicle list response.")
            vehicles.extend(v for v in items if isinstance(v, dict))
            nxt = obj(data.get("pagination")).get("next")
            if not nxt:
                break
            page += 1
            if page > 20:
                raise TeslaError("Too many vehicle list pages.")
        return vehicles

    def vehicles(self):
        for v in self.list_vehicles():
            self.out("%s  %s  %s" % (v.get("vin", "?"), v.get("display_name") or "(unnamed)", v.get("state", "?")))

    def resolve_vin(self, requested=None):
        configured = requested or self.config.get("TESLA_VIN")
        if configured:
            return clean_vin(configured)
        row = self.db.execute("SELECT value FROM metadata WHERE key='vin'").fetchone()
        identity = self.setting("TESLA_CLIENT_ID")
        owner = self.db.execute("SELECT value FROM metadata WHERE key='vin_client'").fetchone()
        if row and owner and owner["value"] == identity:
            return clean_vin(row["value"])
        vins = [clean_vin(v.get("vin")) for v in self.list_vehicles() if v.get("vin")]
        if row and row["value"] in vins:
            return row["value"]
        if len(vins) == 1:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('vin',?)", (vins[0],))
                self.db.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('vin_client',?)", (identity,))
            return vins[0]
        if not vins:
            raise TeslaError("No vehicles are available on this Tesla account.")
        raise TeslaError("More than one vehicle found. Run vehicles, then set TESLA_VIN or pass --vin.")

    # ---------- snapshots ----------
    def live(self, vin, wake=False):
        if wake:
            raise TeslaError("This tracker never wakes the car.")
        state = obj(self.api("vehicle", vin).get("response")).get("state")
        if state != "online":
            raise TeslaError("Vehicle is %s. No live data saved; it was not woken." % (state or "not online"))
        data = self.api("vehicle_data", vin, params={"endpoints": "charge_state;climate_state;vehicle_state"})
        response = obj(data.get("response"))
        if not usable(response):
            raise TeslaError("Tesla returned no usable live vehicle data.")
        return response

    def snapshot(self, vin=None, wake=False, require_odometer=False, max_age_hours=None):
        vin = self.resolve_vin(vin)
        cached = None
        try:
            cached = obj(self.api("vehicle_data_cached", vin).get("response"))
        except APIError as e:
            # Fall back when cache is missing/unsupported or Tesla had a temporary failure.
            if e.status not in (404, 408, 412, 500, 502, 503, 504, 540):
                raise
            self.out("Cached data unavailable (HTTP %d); trying live data." % e.status)

        reason = None
        if not cached or not usable(cached):
            reason = "cached data missing"
        elif wake:
            reason = "explicit wake requested; reading live data"
        elif require_odometer and number(obj(cached.get("vehicle_state")).get("odometer")) is None:
            reason = "cached data has no odometer"
        elif max_age_hours is not None:
            times = block_times(cached)
            if not times or self.clock() - min(times) > max_age_hours * 3600:
                reason = "cached data is older than %.1f hours" % max_age_hours

        # Explicit --wake should produce a fresh snapshot even if the cache exists.
        if reason:
            try:
                if wake:
                    data = self.live(vin, wake=True)
                else:
                    data = self.live(vin, wake=False)
                source = "vehicle_data"
            except (APIError, TeslaError) as e:
                # Keep useful cached data if an optional refresh fails, but never hide budget stops silently.
                if cached and usable(cached):
                    self.out("Live refresh failed (%s). Saving the cached reading instead." % e)
                    self.store_snapshot(vin, "vehicle_data_cached", cached)
                    raise TeslaError("Cached snapshot saved, but the requested live refresh failed: %s" % e) from None
                raise
        else:
            data, source = cached, "vehicle_data_cached"

        sid = self.store_snapshot(vin, source, data)
        r = self.db.execute("SELECT * FROM snapshots WHERE id=?", (sid,)).fetchone()
        tires = ", ".join("%s %s" % (name, fmt(None if r[k] is None else r[k] * BAR_TO_PSI, 1))
                          for k, name in [("tire_" + x[0], x[0].upper()) for x in TIRES])
        self.out("Saved snapshot %d from %s. Battery %s, rated range %s, odometer %s."
                 % (sid, source, fmt(r["battery_level"], 0, "%"), fmt(r["battery_range"], 1, " mi"),
                    fmt(r["odometer"], 1, " mi")))
        self.out("Tires (psi): " + tires)
        times = block_times(data)
        if times:
            age = max(0, self.clock() - min(times)) / 3600
            self.out("Oldest data block is %.1f hours old." % age)
        if r["odometer"] is None:
            self.out("Note: this reading has no odometer, so it cannot be used for miles driven.")
        return sid

    def store_snapshot(self, vin, source, data):
        charge = obj(data.get("charge_state"))
        climate = obj(data.get("climate_state"))
        vehicle = obj(data.get("vehicle_state"))
        level = number(charge.get("battery_level"))
        rated = number(charge.get("battery_range"))
        full = rated / (level / 100.0) if level is not None and 10 <= level <= 100 and rated is not None and rated > 0 else None
        tires = []
        warnings = []
        for key, name in TIRES:
            p = number(vehicle.get("tpms_pressure_" + key))
            tires.append(p if p is not None and p > 0 else None)
            for kind in ("hard", "soft"):
                if vehicle.get("tpms_%s_warning_%s" % (kind, key)) is True:
                    warnings.append("%s %s warning" % (name, kind))
        # Store only the relevant blocks; discard location and any vehicle tokens.
        stored = {k: data[k] for k in ("charge_state", "climate_state", "vehicle_state", "gui_settings") if isinstance(data.get(k), dict)}
        stored = strip_location(stored)
        with self.db:
            cur = self.db.execute(
                """INSERT INTO snapshots
                (vin,collected_at,source,vehicle_time,charge_time,odometer,battery_level,battery_range,
                 full_range,charging_state,outside_temp,tire_fl,tire_fr,tire_rl,tire_rr,tire_warnings,data_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (vin, self.clock(), source, millis(vehicle.get("timestamp")), millis(charge.get("timestamp")),
                 number(vehicle.get("odometer")), level, rated, full,
                 charge.get("charging_state") if isinstance(charge.get("charging_state"), str) else None,
                 number(climate.get("outside_temp")), tires[0], tires[1], tires[2], tires[3],
                 json.dumps(warnings), json.dumps(stored)),
            )
        return cur.lastrowid

    def extras(self, kind, vin=None):
        vin = self.resolve_vin(vin)
        if kind == "recent_alerts":
            data = self.api(kind, vin).get("response")
            items = obj(data).get("recent_alerts", []) if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise TeslaError("Unexpected alerts response.")
        elif kind == "service_history":
            items, seen = [], set()
            page = 1
            while True:
                data = self.api(kind, vin, params={"page": page, "per_page": 50})
                batch = data.get("response")
                if not isinstance(batch, list):
                    raise TeslaError("Unexpected service history response.")
                for item in batch:
                    ident = obj(item).get("service_visit_id")
                    if ident is not None and ident in seen:
                        continue
                    if ident is not None:
                        seen.add(ident)
                    items.append(item)
                nxt = obj(data.get("pagination")).get("next")
                if nxt is None:
                    break
                page += 1
                if page > 50:
                    raise TeslaError("Too many service history pages.")
        else:
            raise TeslaError("Unknown data type.")
        with self.db:
            self.db.execute("INSERT INTO extras(vin,collected_at,kind,data_json) VALUES (?,?,?,?)",
                            (vin, self.clock(), kind, json.dumps(items)))
        if not items:
            self.out("No %s found." % ("recent alerts" if kind == "recent_alerts" else "service history"))
        for item in items:
            i = obj(item)
            if kind == "recent_alerts":
                self.out("%s  %s  %s" % (local_iso(i.get("time")), i.get("name", ""), i.get("user_text") or ""))
            else:
                self.out("%s  %s  %s  %s" % (local_iso(i.get("completed_at")), i.get("visit_type", ""),
                                             i.get("status", ""), obj(i.get("location")).get("name", "")))
        return items

    # ---------- report ----------
    def report(self, days=30, vin=None, timezone=DEFAULT_TZ):
        if days < 1:
            raise TeslaError("--days must be at least 1.")
        try:
            tz = ZoneInfo(timezone)
        except Exception:
            raise TeslaError("Unknown time zone: %s" % timezone) from None
        now = self.clock()
        start = now - days * 86400
        vins = [clean_vin(vin)] if vin else [r["vin"] for r in self.db.execute("SELECT DISTINCT vin FROM snapshots ORDER BY vin")]
        if not vins:
            self.out("No snapshots saved yet.")
            self.show_usage()
            return {}
        result = {}
        for v in vins:
            rows = [dict(r) for r in self.db.execute(
                "SELECT * FROM snapshots WHERE vin=? AND collected_at>=? ORDER BY id", (v, start))]
            if not rows:
                continue
            result[v] = summarize(rows, tz, now)
            print_summary(result[v], self.out, timezone)
            for kind, label in (("recent_alerts", "Latest saved alerts"), ("service_history", "Latest saved service history")):
                extra = self.db.execute(
                    "SELECT * FROM extras WHERE vin=? AND kind=? ORDER BY id DESC LIMIT 1", (v, kind)).fetchone()
                if extra:
                    items = json.loads(extra["data_json"])
                    self.out("%s: %d (collected %s)" % (label, len(items), local_ts(extra["collected_at"], tz)))
                    for item in items[:5]:
                        i = obj(item)
                        if kind == "recent_alerts":
                            self.out("  %s  %s  %s" % (local_iso(i.get("time"), timezone), i.get("name", ""), i.get("user_text") or ""))
                        else:
                            self.out("  %s  %s  %s" % (local_iso(i.get("completed_at"), timezone), i.get("visit_type", ""), i.get("status", "")))
        if not result:
            self.out("No snapshots in the last %d days." % days)
        self.show_usage()
        return result


def safe_error(data):
    code = obj(data).get("error")
    if isinstance(code, str) and re.match(r"^[A-Za-z0-9_ .-]{1,100}$", code):
        return code
    return ""


def millis(v):
    n = number(v)
    if n is None or n <= 0:
        return None
    return n / 1000.0 if n > 100000000000 else n


def block_times(data):
    return [t for t in (millis(obj(data.get(k)).get("timestamp"))
                        for k in ("charge_state", "climate_state", "vehicle_state")) if t is not None]


def usable(data):
    return bool(obj(data.get("charge_state")) or obj(data.get("vehicle_state")))


def strip_location(value):
    if isinstance(value, dict):
        return {k: strip_location(v) for k, v in value.items()
                if k.lower() not in {
                    "latitude", "longitude", "native_latitude", "native_longitude", "native_location_supported",
                    "heading", "location", "drive_state", "location_data", "location_state", "tokens",
                    "backseat_token", "active_route_destination", "active_route_latitude", "active_route_longitude"
                }}
    if isinstance(value, list):
        return [strip_location(v) for v in value]
    return value


def local_ts(t, tz):
    d = dt.datetime.fromtimestamp(t, tz)
    return d.strftime("%Y-%m-%d %I:%M %p %Z")


def local_iso(value, timezone=DEFAULT_TZ):
    if not isinstance(value, str):
        return "?"
    try:
        s = value.replace("Z", "+00:00")
        # Python 3.9 accepts only 3 or 6 fractional digits.
        s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d %I:%M %p %Z")
    except ValueError:
        return value


def series(rows, value, time_key):
    """Timestamped, deduplicated readings. Repeated cached snapshots count once."""
    points = {}
    for r in rows:
        val = value(r)
        if val is None:
            continue
        t = r[time_key] if r[time_key] is not None else r["collected_at"]
        points[t] = dict(r, _t=t, _v=val)
    return [points[t] for t in sorted(points)]


def summarize(rows, tz, now):
    rows = sorted(rows, key=lambda r: (r["collected_at"], r["id"]))
    out = {"vin": rows[-1]["vin"], "snapshots": len(rows), "tires": {}}
    latest = rows[-1]
    out["latest"] = latest

    for key, name in TIRES:
        pts = series(rows, lambda r, key=key: None if r["tire_" + key] is None else r["tire_" + key] * BAR_TO_PSI, "vehicle_time")
        if not pts:
            out["tires"][key] = None
            continue
        first, last = pts[0], pts[-1]
        span = (last["_t"] - first["_t"]) / 86400.0
        change = last["_v"] - first["_v"]
        out["tires"][key] = {
            "name": name, "first": first["_v"], "last": last["_v"],
            "min": min(p["_v"] for p in pts), "max": max(p["_v"] for p in pts),
            "change": change, "per_week": change / span * 7 if span >= 1 else None,
        }

    full = series(rows, lambda r: r["full_range"], "charge_time")
    out["full_range"] = None
    if full:
        out["full_range"] = {
            "first": full[0]["_v"], "last": full[-1]["_v"],
            "average": sum(p["_v"] for p in full) / len(full),
            "change": full[-1]["_v"] - full[0]["_v"],
        }

    odo = series(rows, lambda r: r["odometer"], "vehicle_time")
    daily = {}
    total = 0.0
    observed = set()
    day = lambda t: dt.datetime.fromtimestamp(t, tz).date()
    for a, b in zip(odo, odo[1:]):
        delta = b["odometer"] - a["odometer"]
        if delta < 0:
            continue
        d0, d1 = day(a["_t"]), day(b["_t"])
        count = (d1 - d0).days + 1
        days = [d0 + dt.timedelta(days=i) for i in range(count)]
        if count == 1 or delta == 0:
            # Unchanged readings are zero for every day in between.
            for d in days:
                observed.add(d)
                daily.setdefault(d, {"miles": 0.0, "estimated": False})
            if delta == 0:
                continue
        if count == 1:
            daily[d0]["miles"] += delta
        else:
            # Split a cross-midnight interval in proportion to elapsed time.
            duration = b["_t"] - a["_t"]
            for d in days:
                ds = dt.datetime.combine(d, dt.time(), tzinfo=tz).timestamp()
                de = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(), tzinfo=tz).timestamp()
                overlap = max(0.0, min(de, b["_t"]) - max(ds, a["_t"]))
                observed.add(d)
                entry = daily.setdefault(d, {"miles": 0.0, "estimated": False})
                entry["miles"] += delta * overlap / duration if duration > 0 else 0
                entry["estimated"] = True
        total += delta
    out["daily"] = daily
    out["total_miles"] = total if len(odo) >= 2 else None
    out["miles_per_day"] = total / len(observed) if observed else None
    out["observed_days"] = len(observed)

    # Compare consecutive readings whose charge and vehicle data advanced together.
    driving_miles = 0.0
    rated_used = 0.0
    paired = []
    seen = set()
    for r in rows:
        if r["odometer"] is None or r["battery_range"] is None:
            continue
        sig = (r["vehicle_time"] if r["vehicle_time"] is not None else r["collected_at"],
               r["charge_time"] if r["charge_time"] is not None else r["collected_at"],
               r["odometer"], r["battery_range"])
        if sig in seen:
            continue
        seen.add(sig)
        paired.append(r)
    paired.sort(key=lambda r: (r["vehicle_time"] or r["collected_at"], r["charge_time"] or r["collected_at"]))
    for a, b in zip(paired, paired[1:]):
        miles = b["odometer"] - a["odometer"]
        drop = a["battery_range"] - b["battery_range"]
        if miles <= 0 or drop <= 0:
            continue
        if a["charge_time"] is not None and b["charge_time"] is not None and b["charge_time"] <= a["charge_time"]:
            continue
        if b["charging_state"] in ("Charging", "Starting"):
            continue
        if a["battery_level"] is not None and b["battery_level"] is not None and b["battery_level"] > a["battery_level"]:
            continue
        driving_miles += miles
        rated_used += drop
    out["rated_per_mile"] = rated_used / driving_miles if driving_miles >= 1 else None
    out["efficiency_miles"] = driving_miles
    out["rated_used"] = rated_used
    return out


def print_summary(s, out, timezone):
    tz = ZoneInfo(timezone)
    latest = s["latest"]
    out("Vehicle ending %s: %d snapshots; latest collected %s"
        % (s["vin"][-4:], s["snapshots"], local_ts(latest["collected_at"], tz)))
    out("Tire pressure (psi)")
    for key, name in TIRES:
        col = key
        t = s["tires"][col]
        if not t:
            out("  %-12s n/a" % name)
            continue
        trend = "n/a" if t["per_week"] is None else "%+.1f/week" % t["per_week"]
        flag = "  ** possible slow leak **" if (
            t["change"] <= -3 or (t["per_week"] is not None and t["change"] <= -2 and t["per_week"] <= -2)
        ) else ""
        others = [x["last"] for k, x in s["tires"].items() if k != col and x]
        if others and (sum(others) / len(others) - t["last"]) >= 3 and not flag:
            flag = "  ** lower than other tires **"
        out("  %-12s %.1f -> %.1f (%+.1f), min %.1f, max %.1f, trend %s%s"
            % (name, t["first"], t["last"], t["change"], t["min"], t["max"], trend, flag))
    warnings = json.loads(latest["tire_warnings"] or "[]")
    if warnings:
        out("  Vehicle tire warnings: " + ", ".join(warnings))
    if latest["outside_temp"] is not None:
        out("  Latest outside temperature: %.0f F (tire pressure changes with temperature)" % (latest["outside_temp"] * 9 / 5 + 32))

    f = s["full_range"]
    if f:
        out("Estimated full range at 100%%: %.1f mi latest; %.1f mi first; %+.1f mi change; %.1f mi average"
            % (f["last"], f["first"], f["change"], f["average"]))
    else:
        out("Estimated full range at 100%: n/a")

    if s["total_miles"] is None:
        out("Miles per day: n/a (need at least two readings with an odometer)")
    else:
        out("Miles driven: %.1f total; %.1f miles/day across %d observed days (%s)"
            % (s["total_miles"], s["miles_per_day"], s["observed_days"], timezone))
        for d in sorted(s["daily"])[-14:]:
            e = s["daily"][d]
            out("  %s  %.1f mi%s" % (d.isoformat(), e["miles"], " (estimated across interval)" if e["estimated"] else ""))
    if s["rated_per_mile"] is not None:
        out("Rated range used per mile: %.2f (%.1f rated miles used over %.1f driven miles; intervals with charging excluded where detectable)"
            % (s["rated_per_mile"], s["rated_used"], s["efficiency_miles"]))
    else:
        out("Rated range used per mile: n/a (not enough driving data)")
    out("")



EXPORT_FORMAT = "my-tesla-stats-export"
SNAPSHOT_COLS = (
    "vin", "collected_at", "source", "vehicle_time", "charge_time", "odometer",
    "battery_level", "battery_range", "full_range", "charging_state", "outside_temp",
    "tire_fl", "tire_fr", "tire_rl", "tire_rr", "tire_warnings", "data_json",
)


def export_snapshots(db, path):
    snapshots = []
    for r in db.execute("SELECT * FROM snapshots ORDER BY collected_at, id"):
        item = {k: r[k] for k in SNAPSHOT_COLS}
        try:
            item["data_json"] = json.dumps(strip_location(json.loads(item["data_json"] or "{}")), separators=(",", ":"))
        except ValueError:
            item["data_json"] = "{}"
        snapshots.append(item)
    extras = []
    for r in db.execute("SELECT vin, collected_at, kind, data_json FROM extras ORDER BY collected_at, id"):
        extras.append({k: r[k] for k in ("vin", "collected_at", "kind", "data_json")})
    usage = []
    for r in db.execute("SELECT at, month, endpoint, status, cost_micro FROM usage_events ORDER BY at, id"):
        usage.append({k: r[k] for k in ("at", "month", "endpoint", "status", "cost_micro")})
    payload = {
        "format": EXPORT_FORMAT,
        "version": 1,
        "exported_at": time.time(),
        "snapshots": snapshots,
        "extras": extras,
        "usage_events": usage,
    }
    atomic_write(Path(path), json.dumps(payload, indent=2) + "\n")
    return len(snapshots)


def import_snapshots(db, path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise TeslaError("Could not read the export file.") from None
    if not isinstance(payload, dict) or payload.get("format") != EXPORT_FORMAT:
        raise TeslaError("This file is not a My Tesla Stats export.")
    added = 0
    skipped = 0
    with db:
        for item in payload.get("snapshots") or []:
            if not isinstance(item, dict):
                continue
            vin = clean_vin(item.get("vin"))
            collected = number(item.get("collected_at"))
            source = item.get("source")
            if collected is None or source not in ("vehicle_data", "vehicle_data_cached"):
                skipped += 1
                continue
            exists = db.execute(
                "SELECT 1 FROM snapshots WHERE vin=? AND collected_at=? AND source=?",
                (vin, collected, source),
            ).fetchone()
            if exists:
                skipped += 1
                continue
            try:
                data = strip_location(json.loads(item.get("data_json") or "{}"))
            except ValueError:
                data = {}
            values = []
            for k in SNAPSHOT_COLS:
                if k == "vin":
                    values.append(vin)
                elif k == "data_json":
                    values.append(json.dumps(data))
                elif k == "source":
                    values.append(source)
                elif k == "collected_at":
                    values.append(collected)
                else:
                    values.append(item.get(k))
            db.execute(
                "INSERT INTO snapshots (" + ",".join(SNAPSHOT_COLS) + ") VALUES (" + ",".join("?" for _ in SNAPSHOT_COLS) + ")",
                values,
            )
            added += 1
        for item in payload.get("extras") or []:
            if not isinstance(item, dict) or item.get("kind") not in ("recent_alerts", "service_history"):
                continue
            vin = clean_vin(item.get("vin"))
            collected = number(item.get("collected_at"))
            if collected is None:
                continue
            exists = db.execute(
                "SELECT 1 FROM extras WHERE vin=? AND collected_at=? AND kind=?",
                (vin, collected, item["kind"]),
            ).fetchone()
            if exists:
                continue
            db.execute(
                "INSERT INTO extras(vin,collected_at,kind,data_json) VALUES (?,?,?,?)",
                (vin, collected, item["kind"], item.get("data_json") or "[]"),
            )
        for item in payload.get("usage_events") or []:
            if not isinstance(item, dict):
                continue
            at = number(item.get("at"))
            month = item.get("month")
            endpoint = item.get("endpoint")
            if at is None or not isinstance(month, str) or not isinstance(endpoint, str):
                continue
            exists = db.execute(
                "SELECT 1 FROM usage_events WHERE at=? AND endpoint=? AND month=?",
                (at, endpoint, month),
            ).fetchone()
            if exists:
                continue
            cost = int(item.get("cost_micro") or 0)
            db.execute(
                "INSERT INTO usage_events(at,month,endpoint,status,cost_micro) VALUES (?,?,?,?,?)",
                (at, month, endpoint, item.get("status"), cost),
            )
            db.execute(
                """INSERT INTO monthly_usage(month,requests,cost_micro) VALUES (?,1,?)
                   ON CONFLICT(month) DO UPDATE SET requests=requests+1,
                   cost_micro=cost_micro+excluded.cost_micro""",
                (month, cost),
            )
    return added, skipped


def parser():
    p = argparse.ArgumentParser(description="Read-only Tesla snapshot tracker")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("configure", help="Save credentials privately to secrets/.env")
    r = sub.add_parser("register", help="Register the app domain with Tesla (once)")
    r.add_argument("--domain")
    sub.add_parser("auth-url", help="Print the Tesla user authorization URL")
    e = sub.add_parser("exchange", help="Exchange a pasted redirect URL for tokens")
    e.add_argument("redirect", nargs="?", help="Full redirect URL; omit to be prompted privately")
    sub.add_parser("vehicles", help="List vehicles")
    s = sub.add_parser("snapshot", help="Save one vehicle snapshot")
    s.add_argument("--vin")
    s.add_argument("--require-odometer", action="store_true", help="Try live data if the cache lacks an odometer")
    s.add_argument("--max-age-hours", type=float, help="Try live data if cached data is older than this")
    s.add_argument("--alerts", action="store_true", help="Also save recent alerts")
    s.add_argument("--service", action="store_true", help="Also save service history")
    for name, help_text in (("alerts", "Read and save recent alerts"), ("service-history", "Read and save service history")):
        x = sub.add_parser(name, help=help_text)
        x.add_argument("--vin")
    r = sub.add_parser("report", help="Summarize saved snapshots (offline)")
    r.add_argument("--days", type=int, default=30)
    r.add_argument("--vin")
    r.add_argument("--timezone", default=DEFAULT_TZ)
    r.add_argument("--json", action="store_true")
    sub.add_parser("usage", help="Show this month's API usage (offline)")
    ex = sub.add_parser("export", help="Write a snapshot export with no tokens or secrets")
    ex.add_argument("--output", default=None)
    im = sub.add_parser("import", help="Merge a snapshot export into the local database")
    im.add_argument("file")
    return p


def main(argv=None, tracker=None):
    args = parser().parse_args(argv)
    t = tracker or Tracker()
    try:
        with t.locked():
            if args.command == "configure":
                t.configure()
            elif args.command == "register":
                t.register(args.domain)
            elif args.command == "auth-url":
                t.auth_url()
            elif args.command == "exchange":
                if args.redirect == "-":
                    t.exchange(sys.stdin.readline())
                else:
                    t.exchange(args.redirect)
            elif args.command == "vehicles":
                t.vehicles()
            elif args.command == "snapshot":
                if args.max_age_hours is not None and args.max_age_hours < 0:
                    raise TeslaError("--max-age-hours cannot be negative.")
                vin = t.resolve_vin(args.vin)
                t.snapshot(vin=vin, wake=False, require_odometer=args.require_odometer, max_age_hours=args.max_age_hours)
                if args.alerts:
                    t.extras("recent_alerts", vin)
                if args.service:
                    t.extras("service_history", vin)
            elif args.command == "alerts":
                t.extras("recent_alerts", args.vin)
            elif args.command == "service-history":
                t.extras("service_history", args.vin)
            elif args.command == "report":
                if args.json:
                    original = t.out
                    t.out = lambda *a, **k: None
                    try:
                        result = t.report(args.days, args.vin, args.timezone)
                    finally:
                        t.out = original
                    for s in result.values():
                        s.pop("latest", None)
                        s["daily"] = {d.isoformat(): v for d, v in s["daily"].items()}
                    original(json.dumps(result, indent=2))
                else:
                    t.report(args.days, args.vin, args.timezone)
            elif args.command == "usage":
                t.show_usage()
            elif args.command == "export":
                out = Path(args.output) if args.output else t.data_dir / "export.json"
                n = export_snapshots(t.db, out)
                t.out("Exported %d snapshots to %s" % (n, out))
            elif args.command == "import":
                added, skipped = import_snapshots(t.db, args.file)
                t.out("Imported %d new snapshots; %d already present or skipped." % (added, skipped))
        return 0
    except (TeslaError, OSError, sqlite3.Error) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Cancelled.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
