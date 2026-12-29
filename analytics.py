"""Derived dashboard metrics for My Tesla Stats. Standard library only."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tesla_snapshot as ts

MI_TO_KM = 1.609344
PSI_ATM = 14.6959
REF_K = 293.15
TIRE_NAMES = {"fl": "Front left", "fr": "Front right", "rl": "Rear left", "rr": "Rear right"}

DEFAULTS = {
    "car_name": "My car",
    "distance_unit": "mi",
    "temperature_unit": "F",
    "timezone": "UTC",
    "region": "NA",
    "public_key_domain": "",
    "mode": "both",
    "original_range_miles": None,
    "tire_rotation_interval_miles": 6250,
    "cabin_filter_interval_miles": 20000,
    "tire_rotation_last_odometer": None,
    "cabin_filter_last_odometer": None,
    "port": 8767,
}


def zone(name):
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return dt.timezone.utc


def load_config(root):
    cfg = dict(DEFAULTS)
    path = Path(root) / "config.json"
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            for k, v in saved.items():
                if k in DEFAULTS:
                    cfg[k] = v
    if cfg["distance_unit"] not in ("mi", "km"):
        cfg["distance_unit"] = "mi"
    if cfg["temperature_unit"] not in ("F", "C"):
        cfg["temperature_unit"] = "F"
    if cfg["mode"] not in ("both", "dashboard", "collector"):
        cfg["mode"] = "both"
    if str(cfg.get("region") or "NA").upper() not in ("NA", "EU"):
        cfg["region"] = "NA"
    else:
        cfg["region"] = str(cfg["region"]).upper()
    name = str(cfg.get("car_name") or "My car").strip() or "My car"
    cfg["car_name"] = name[:60]
    return cfg


def save_config(root, updates):
    cfg = load_config(root)
    allowed = {
        "car_name", "distance_unit", "temperature_unit", "timezone", "region",
        "public_key_domain", "mode", "original_range_miles",
        "tire_rotation_interval_miles", "cabin_filter_interval_miles",
        "tire_rotation_last_odometer", "cabin_filter_last_odometer",
    }
    for k, v in updates.items():
        if k in allowed:
            cfg[k] = v
    cfg = load_config_from(cfg)
    path = Path(root) / "config.json"
    path.write_text(json.dumps({k: cfg[k] for k in DEFAULTS}, indent=2) + "\n", encoding="utf-8")
    return cfg


def load_config_from(cfg):
    merged = dict(DEFAULTS)
    merged.update(cfg)
    # reuse validation by writing? just validate fields
    if merged["distance_unit"] not in ("mi", "km"):
        merged["distance_unit"] = "mi"
    if merged["temperature_unit"] not in ("F", "C"):
        merged["temperature_unit"] = "F"
    merged["car_name"] = (str(merged.get("car_name") or "My car").strip() or "My car")[:60]
    for key in ("original_range_miles", "tire_rotation_interval_miles", "cabin_filter_interval_miles",
                "tire_rotation_last_odometer", "cabin_filter_last_odometer"):
        if merged.get(key) in ("", None):
            merged[key] = None if key.endswith("odometer") or key == "original_range_miles" else DEFAULTS[key]
        elif merged.get(key) is not None:
            try:
                merged[key] = float(merged[key])
            except (TypeError, ValueError):
                merged[key] = DEFAULTS[key]
    return merged


def read_db(path):
    path = Path(path)
    result = {"snapshots": [], "extras": [], "usage": {}, "usage_events": [], "exists": path.exists()}
    if not path.exists():
        return result
    uri = path.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only=ON")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "snapshots" in tables:
            result["snapshots"] = [dict(r) for r in con.execute("SELECT * FROM snapshots ORDER BY collected_at, id")]
        if "extras" in tables:
            result["extras"] = [dict(r) for r in con.execute("SELECT * FROM extras ORDER BY collected_at, id")]
        if "monthly_usage" in tables:
            result["usage"] = {r["month"]: {"requests": r["requests"], "cost_micro": r["cost_micro"]}
                               for r in con.execute("SELECT * FROM monthly_usage")}
        if "usage_events" in tables:
            result["usage_events"] = [dict(r) for r in con.execute(
                "SELECT month, endpoint, COUNT(*) AS n, SUM(cost_micro) AS cost_micro FROM usage_events GROUP BY month, endpoint")]
    finally:
        con.close()
    return result


def parse_time(value):
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    import email.utils
    import re
    try:
        d = email.utils.parsedate_to_datetime(value)
        if d is not None:
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return d.timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        pass
    try:
        s = value.strip().replace("Z", "+00:00")
        s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.timestamp()
    except ValueError:
        return None


def fahrenheit(c):
    n = ts.number(c)
    return None if n is None else n * 9.0 / 5.0 + 32.0


def psi(bar):
    n = ts.number(bar)
    return None if n is None or n <= 0 else n * ts.BAR_TO_PSI


def normalized_psi(gauge_psi, temp_c):
    if gauge_psi is None or temp_c is None:
        return None
    kelvin = temp_c + 273.15
    if kelvin <= 0:
        return None
    return (gauge_psi + PSI_ATM) * (REF_K / kelvin) - PSI_ATM


def decode(row):
    try:
        d = json.loads(row.get("data_json") or "{}")
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def build_history(rows):
    history = []
    for r in rows:
        d = decode(r)
        ch = ts.obj(d.get("charge_state"))
        cl = ts.obj(d.get("climate_state"))
        vs = ts.obj(d.get("vehicle_state"))
        tires = {}
        outside_c = ts.number(r.get("outside_temp"))
        if outside_c is None:
            outside_c = ts.number(cl.get("outside_temp"))
        for key, _ in ts.TIRES:
            front = key in ("fl", "fr")
            p = psi(r.get("tire_" + key))
            tires[key] = {
                "psi": p,
                "normalized_psi": normalized_psi(p, outside_c),
                "recommended": psi(vs.get("tpms_rcp_front_value" if front else "tpms_rcp_rear_value")),
                "hard": vs.get("tpms_hard_warning_" + key) is True,
                "soft": vs.get("tpms_soft_warning_" + key) is True,
            }
        times = [t for t in (r.get("vehicle_time"), r.get("charge_time")) if t]
        software = vs.get("car_version")
        if isinstance(software, str):
            software = software.split(" ")[0]
        else:
            software = None
        history.append({
            "collected_at": r["collected_at"],
            "time": max(times) if times else r["collected_at"],
            "vehicle_time": r.get("vehicle_time") or r["collected_at"],
            "charge_time": r.get("charge_time") or r["collected_at"],
            "source": r["source"],
            "battery": r.get("battery_level"),
            "range": r.get("battery_range"),
            "full_range": r.get("full_range"),
            "odometer": r.get("odometer"),
            "limit": ts.number(ch.get("charge_limit_soc")),
            "charging": r.get("charging_state"),
            "energy_added": ts.number(ch.get("charge_energy_added")),
            "charge_rate": ts.number(ch.get("charge_rate")),
            "charger_power": ts.number(ch.get("charger_power")),
            "inside_c": ts.number(cl.get("inside_temp")),
            "outside_c": outside_c,
            "inside": fahrenheit(cl.get("inside_temp")),
            "outside": fahrenheit(outside_c),
            "software": software,
            "tires": tires,
        })
    history.sort(key=lambda h: (h["time"], h["collected_at"]))
    return history


def charging_summary(history):
    latest = history[-1] if history else None
    sessions = []
    current = None
    for h in history:
        charging = h.get("charging") in ("Charging", "Starting")
        if charging:
            if current is None:
                current = {"start": h["time"], "end": h["time"], "energy_added": h.get("energy_added"),
                           "max_power": h.get("charger_power"), "max_rate": h.get("charge_rate"),
                           "start_battery": h.get("battery"), "end_battery": h.get("battery")}
            else:
                current["end"] = h["time"]
                current["end_battery"] = h.get("battery")
                if h.get("energy_added") is not None:
                    current["energy_added"] = max(current["energy_added"] or 0, h["energy_added"])
                if h.get("charger_power") is not None:
                    current["max_power"] = max(current["max_power"] or 0, h["charger_power"])
                if h.get("charge_rate") is not None:
                    current["max_rate"] = max(current["max_rate"] or 0, h["charge_rate"])
        elif current is not None:
            sessions.append(current)
            current = None
    if current is not None:
        sessions.append(current)
    return {
        "state": None if not latest else latest.get("charging"),
        "energy_added": None if not latest else latest.get("energy_added"),
        "charge_rate": None if not latest else latest.get("charge_rate"),
        "charger_power": None if not latest else latest.get("charger_power"),
        "limit": None if not latest else latest.get("limit"),
        "sessions": sessions[-12:],
    }


def parked_drain(history):
    events = []
    for a, b in zip(history, history[1:]):
        if a.get("odometer") is None or b.get("odometer") is None:
            continue
        if abs(b["odometer"] - a["odometer"]) > 0.2:
            continue
        if a.get("charging") in ("Charging", "Starting") or b.get("charging") in ("Charging", "Starting"):
            continue
        if a.get("battery") is None or b.get("battery") is None:
            continue
        hours = (b["time"] - a["time"]) / 3600.0
        if hours < 2:
            continue
        drop = a["battery"] - b["battery"]
        if drop < 0:
            continue
        events.append({
            "start": a["time"],
            "end": b["time"],
            "hours": hours,
            "battery_drop": drop,
            "pct_per_day": drop / hours * 24.0,
            "range_drop": None if a.get("range") is None or b.get("range") is None else a["range"] - b["range"],
        })
    avg = None
    if events:
        weight = sum(e["hours"] for e in events)
        avg = sum(e["pct_per_day"] * e["hours"] for e in events) / weight if weight else None
    return {"events": events[-20:], "avg_pct_per_day": avg, "count": len(events)}


def battery_health(history, original):
    fulls = [h["full_range"] for h in history if h.get("full_range") is not None]
    latest = fulls[-1] if fulls else None
    health = None
    if latest is not None and original:
        health = latest / float(original) * 100.0
    return {
        "estimated_full_range": latest,
        "original_range_miles": original,
        "health_pct": health,
        "samples": len(fulls),
    }


def tire_leaks(history):
    result = {}
    for key, name in TIRE_NAMES.items():
        pts = [h for h in history if h["tires"][key].get("normalized_psi") is not None]
        item = {"name": name, "status": "unknown", "change": None, "per_week": None,
                "latest": None if not history else history[-1]["tires"][key].get("psi"),
                "normalized": None}
        if pts:
            item["normalized"] = pts[-1]["tires"][key]["normalized_psi"]
        if len(pts) >= 2:
            first, last = pts[0], pts[-1]
            span = (last["time"] - first["time"]) / 86400.0
            change = last["tires"][key]["normalized_psi"] - first["tires"][key]["normalized_psi"]
            item["change"] = change
            item["per_week"] = change / span * 7 if span >= 1 else None
            flagged = change <= -2.0 or (item["per_week"] is not None and item["per_week"] <= -1.5 and change <= -1.0)
            others = []
            for other in TIRE_NAMES:
                if other != key and history[-1]["tires"][other].get("normalized_psi") is not None:
                    others.append(history[-1]["tires"][other]["normalized_psi"])
            low = bool(others) and (sum(others) / len(others) - item["normalized"]) >= 3
            warn = history[-1]["tires"][key].get("hard") or history[-1]["tires"][key].get("soft")
            if warn or flagged or low:
                item["status"] = "watch"
            else:
                item["status"] = "ok"
        elif pts:
            item["status"] = "ok"
        result[key] = item
    return result


def efficiency_by_temp(history):
    buckets = [
        ("Below 32°F", None, 0),
        ("32–50°F", 0, 10),
        ("50–70°F", 10, 21.111),
        ("70–85°F", 21.111, 29.444),
        ("Above 85°F", 29.444, None),
    ]
    stats = [{"label": b[0], "miles": 0.0, "rated_used": 0.0, "rated_per_mile": None} for b in buckets]
    for a, b in zip(history, history[1:]):
        if a.get("odometer") is None or b.get("odometer") is None or a.get("range") is None or b.get("range") is None:
            continue
        miles = b["odometer"] - a["odometer"]
        drop = a["range"] - b["range"]
        if miles < 1 or drop <= 0:
            continue
        if b.get("charging") in ("Charging", "Starting"):
            continue
        if a.get("battery") is not None and b.get("battery") is not None and b["battery"] > a["battery"]:
            continue
        temps = [t for t in (a.get("outside_c"), b.get("outside_c")) if t is not None]
        if not temps:
            continue
        temp = sum(temps) / len(temps)
        for i, (_, lo, hi) in enumerate(buckets):
            if (lo is None or temp >= lo) and (hi is None or temp < hi):
                stats[i]["miles"] += miles
                stats[i]["rated_used"] += drop
                break
    for s in stats:
        if s["miles"] >= 1:
            s["rated_per_mile"] = s["rated_used"] / s["miles"]
    return stats


def software_history(history):
    out = []
    prev = None
    for h in history:
        ver = h.get("software")
        if not ver or ver == prev:
            continue
        out.append({"version": ver, "first_seen": h["time"]})
        prev = ver
    out.reverse()
    return out


def reminders(cfg, odometer):
    items = []
    specs = [
        ("tire_rotation", "Tire rotation", cfg.get("tire_rotation_interval_miles"), cfg.get("tire_rotation_last_odometer")),
        ("cabin_filter", "Cabin filter", cfg.get("cabin_filter_interval_miles"), cfg.get("cabin_filter_last_odometer")),
    ]
    for key, label, interval, last in specs:
        item = {"key": key, "label": label, "interval_miles": interval, "last_odometer": last,
                "due_odometer": None, "remaining_miles": None, "status": "unset"}
        if interval and last is not None and odometer is not None:
            due = float(last) + float(interval)
            remaining = due - float(odometer)
            item["due_odometer"] = due
            item["remaining_miles"] = remaining
            if remaining <= 0:
                item["status"] = "due"
            elif remaining <= float(interval) * 0.1:
                item["status"] = "soon"
            else:
                item["status"] = "ok"
        elif interval:
            item["status"] = "needs_last"
        items.append(item)
    return items


def extras_view(extras):
    result = {}
    for kind in ("recent_alerts", "service_history"):
        matches = [e for e in extras if e["kind"] == kind]
        items = []
        collected = None
        if matches:
            collected = matches[-1]["collected_at"]
            try:
                items = json.loads(matches[-1]["data_json"])
            except ValueError:
                items = []
        clean = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            if kind == "recent_alerts":
                clean.append({"time": parse_time(item.get("time")), "name": item.get("name") or "Alert",
                              "text": item.get("user_text") or ""})
            else:
                clean.append({"time": parse_time(item.get("completed_at") or item.get("service_visit_date")),
                              "type": item.get("visit_type") or "",
                              "status": item.get("status") or "",
                              "location": ts.obj(item.get("location")).get("name") or ""})
        clean.sort(key=lambda x: x["time"] or 0, reverse=True)
        result[kind] = {"collected_at": collected, "items": clean}
    return result


def weekly(history, driving, drain, leaks, health, fsd, reminders_list, alerts, now, tz):
    start = now - 7 * 86400
    week = [h for h in history if h["time"] >= start]
    miles = 0.0
    if len(week) >= 2:
        odos = [h["odometer"] for h in week if h.get("odometer") is not None]
        if len(odos) >= 2 and odos[-1] >= odos[0]:
            miles = odos[-1] - odos[0]
    notes = []
    if len(history) < 2:
        notes.append("Only one reading is saved so far. Trends fill in as more readings arrive.")
    else:
        notes.append("About %.1f miles were recorded in the last 7 days." % miles)
    if health.get("health_pct") is not None:
        notes.append("Estimated battery health is %.1f%% of the original range you entered." % health["health_pct"])
    elif health.get("estimated_full_range") is not None:
        notes.append("Estimated full range is %.1f miles. Enter the original range to estimate battery health." % health["estimated_full_range"])
    if drain.get("avg_pct_per_day") is not None:
        notes.append("Parked battery drain averages %.2f%% per day across %d parked intervals." % (drain["avg_pct_per_day"], drain["count"]))
    watch = [v["name"] for v in leaks.values() if v["status"] == "watch"]
    if watch:
        notes.append("Tire pressure deserves a look: " + ", ".join(watch) + ".")
    elif any(v["status"] == "ok" for v in leaks.values()):
        notes.append("No tire leak signal stood out after adjusting for outside temperature.")
    due = [r["label"] for r in reminders_list if r["status"] in ("due", "soon")]
    if due:
        notes.append("Maintenance coming due: " + ", ".join(due) + ".")
    if fsd:
        last = fsd[-1]
        if last.get("total_miles"):
            notes.append("Latest FSD log: %.0f of %.0f miles (%.1f%%)." % (
                last["fsd_miles"], last["total_miles"], last["fsd_miles"] / last["total_miles"] * 100))
    recent_alerts = [a for a in alerts if a.get("time") and a["time"] >= start]
    if recent_alerts:
        notes.append("%d alert%s in the last 7 days." % (len(recent_alerts), "" if len(recent_alerts) == 1 else "s"))
    return {"miles": miles, "notes": notes, "from": start, "to": now}


def collect(root, now=None, demo=False):
    import time
    root = Path(root)
    now = time.time() if now is None else now
    cfg = load_config(root)
    if demo:
        cfg = dict(cfg)
        cfg["car_name"] = "Example car"
        cfg["original_range_miles"] = 325
        cfg["tire_rotation_last_odometer"] = 8000
        cfg["cabin_filter_last_odometer"] = 10000
    db_path = root / "demo" / "demo.sqlite3" if demo else root / "data" / "tesla.sqlite3"
    src = read_db(db_path)
    rows = src["snapshots"]
    history = build_history(rows)
    latest = dict(history[-1]) if history else None
    tz = zone(cfg.get("timezone"))
    driving = {"daily": [], "total_miles": None, "miles_per_day": None, "rated_per_mile": None,
               "efficiency_miles": 0, "observed_days": 0}
    if rows:
        calc = []
        for i, r in enumerate(sorted(rows, key=lambda r: (r["collected_at"], r["id"])), 1):
            rr = dict(r)
            rr["id"] = i
            calc.append(rr)
        s = ts.summarize(calc, tz, now)
        driving = {
            "daily": [{"date": d.isoformat(), "miles": v["miles"], "estimated": v["estimated"]}
                      for d, v in sorted(s["daily"].items())],
            "total_miles": s["total_miles"],
            "miles_per_day": s["miles_per_day"],
            "rated_per_mile": s["rated_per_mile"],
            "efficiency_miles": s["efficiency_miles"],
            "observed_days": s["observed_days"],
        }
    extra = extras_view(src["extras"])
    fsd_path = root / "demo" / "fsd.json" if demo else root / "data" / "fsd.json"
    try:
        fsd = json.loads(fsd_path.read_text(encoding="utf-8")) if fsd_path.exists() else []
        if not isinstance(fsd, list):
            fsd = []
    except (OSError, ValueError):
        fsd = []
    month = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m")
    usage_row = src["usage"].get(month, {})
    usage = {
        "month": month,
        "requests": usage_row.get("requests", 0),
        "cost": usage_row.get("cost_micro", 0) / 1e6,
        "limit": 8.0,
        "endpoints": sorted(
            [{"endpoint": e["endpoint"], "requests": e["n"], "cost": (e["cost_micro"] or 0) / 1e6}
             for e in src["usage_events"] if e["month"] == month],
            key=lambda x: x["endpoint"]),
    }
    drain = parked_drain(history)
    leaks = tire_leaks(history)
    health = battery_health(history, cfg.get("original_range_miles"))
    rems = reminders(cfg, None if not latest else latest.get("odometer"))
    week = weekly(history, driving, drain, leaks, health, fsd, rems, extra["recent_alerts"]["items"], now, tz)
    tokens = (root / "secrets" / "tokens.json").exists()
    return {
        "generated_at": now,
        "demo": bool(demo),
        "car": cfg["car_name"],
        "config": cfg,
        "latest": latest,
        "history": history,
        "driving": driving,
        "charging": charging_summary(history),
        "drain": drain,
        "health": health,
        "leaks": leaks,
        "efficiency_temp": efficiency_by_temp(history),
        "software": software_history(history),
        "reminders": rems,
        "alerts": extra["recent_alerts"],
        "service": extra["service_history"],
        "fsd": fsd,
        "usage": usage,
        "weekly": week,
        "can_refresh": (not demo) and cfg.get("mode") == "both" and tokens,
        "mode": cfg.get("mode"),
        "warnings": [],
    }
