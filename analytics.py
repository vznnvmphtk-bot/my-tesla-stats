"""Derived dashboard metrics for My Tesla Stats. Standard library only."""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import tempfile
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
    "electricity_rate_kwh": None,
    "off_peak_rate_kwh": None,
    "off_peak_start_hour": 0,
    "off_peak_end_hour": 6,
    "charging_loss_pct": 0,
    "gas_price_per_gal": None,
    "comparison_mpg": 28,
    "tou_periods": [],
    "port": 8767,
}


def zone(name):
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return dt.timezone.utc


def load_config(root):
    cfg = dict(DEFAULTS)
    cfg["tou_periods"] = []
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
        "electricity_rate_kwh", "off_peak_rate_kwh", "off_peak_start_hour",
        "off_peak_end_hour", "charging_loss_pct", "gas_price_per_gal", "comparison_mpg", "tou_periods",
    }
    for k, v in updates.items():
        if k in allowed:
            cfg[k] = v
    cfg = load_config_from(cfg)
    path = Path(root) / "config.json"
    atomic_json(path, {k: cfg[k] for k in DEFAULTS})
    return cfg


def atomic_json(path, data):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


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
                "tire_rotation_last_odometer", "cabin_filter_last_odometer",
                "electricity_rate_kwh", "off_peak_rate_kwh", "charging_loss_pct",
                "gas_price_per_gal", "comparison_mpg"):
        if merged.get(key) in ("", None):
            merged[key] = None if key.endswith("odometer") or key == "original_range_miles" else DEFAULTS[key]
        elif merged.get(key) is not None:
            try:
                merged[key] = float(merged[key])
            except (TypeError, ValueError):
                merged[key] = DEFAULTS[key]
    for hk in ("off_peak_start_hour", "off_peak_end_hour"):
        try:
            merged[hk] = int(float(merged.get(hk))) % 24
        except (TypeError, ValueError):
            merged[hk] = DEFAULTS[hk]
    merged["tou_periods"] = validate_tou_periods(merged.get("tou_periods"))
    if merged.get("charging_loss_pct") is None:
        merged["charging_loss_pct"] = 0
    if merged.get("comparison_mpg") is None:
        merged["comparison_mpg"] = 28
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
                "last_seen": ts.millis(vs.get("tpms_last_seen_pressure_time_" + key)),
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
            "software_update": ts.obj(vs.get("software_update")),
            "usable_battery": ts.number(ch.get("usable_battery_level")),
            "miles_added": ts.number(ch.get("charge_miles_added_rated") if ch.get("charge_miles_added_rated") is not None else ch.get("charge_miles_added_ideal")),
            "charge_amps": ts.number(ch.get("charge_amps")),
            "time_to_full_charge": ts.number(ch.get("time_to_full_charge")),
            "minutes_to_full_charge": ts.number(ch.get("minutes_to_full_charge")),
            "charge_port_door_open": ch.get("charge_port_door_open"),
            "charge_port_latch": ch.get("charge_port_latch"),
            "conn_charge_cable": ch.get("conn_charge_cable"),
            "fast_charger_present": ch.get("fast_charger_present"),
            "scheduled_charging_mode": ch.get("scheduled_charging_mode"),
            "scheduled_charging_pending": ch.get("scheduled_charging_pending"),
            "scheduled_charging_start_time_minutes": ts.number(ch.get("scheduled_charging_start_time_minutes")),
            "off_peak_charging_enabled": ch.get("off_peak_charging_enabled"),
            "preconditioning_enabled": ch.get("preconditioning_enabled"),
            "battery_heater_on": ch.get("battery_heater_on") or cl.get("battery_heater"),
            "security": {
                "locked": vs.get("locked"),
                "sentry_mode": vs.get("sentry_mode"),
                "dashcam_state": vs.get("dashcam_state"),
            },
            "climate": {
                "is_climate_on": cl.get("is_climate_on"),
                "is_preconditioning": cl.get("is_preconditioning"),
                "cabin_overheat_protection": cl.get("cabin_overheat_protection"),
            },
            "tires": tires,
        })
    history.sort(key=lambda h: (h["time"], h["collected_at"]))
    return history



def validate_tou_periods(value):
    """Validate an ordered list of time-of-use periods; the first match applies."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("Time-of-use periods must be a valid JSON list.") from None
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 48:
        raise ValueError("Time-of-use periods must be a list of at most 48 entries.")
    out = []
    def numval(v, lo, hi, label):
        if isinstance(v, bool):
            raise ValueError("Invalid time-of-use %s." % label)
        try:
            n = float(v)
        except (TypeError, ValueError):
            raise ValueError("Invalid time-of-use %s." % label) from None
        if not math.isfinite(n) or n < lo or n > hi:
            raise ValueError("Invalid time-of-use %s." % label)
        return n
    for p in value:
        if not isinstance(p, dict):
            raise ValueError("Each time-of-use period must be an object.")
        name = p.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            raise ValueError("Each time-of-use period needs a name of 1 to 40 characters.")
        item = {
            "name": name.strip(),
            "start_hour": numval(p.get("start_hour"), 0, 23.999, "start hour"),
            "end_hour": numval(p.get("end_hour"), 0, 24, "end hour"),
            "rate_kwh": numval(p.get("rate_kwh"), 0, 5, "rate ($/kWh)"),
        }
        if item["start_hour"] == item["end_hour"]:
            raise ValueError("Time-of-use start and end hours must differ.")
        for key, lo, hi in (("days", 0, 6), ("months", 1, 12)):
            vals = p.get(key, list(range(lo, hi + 1)))
            if not isinstance(vals, list) or not vals or any(
                    isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi for v in vals):
                raise ValueError("Invalid time-of-use %s." % key)
            item[key] = sorted(set(vals))
        holiday = p.get("exclude_holidays", False)
        if not isinstance(holiday, bool):
            raise ValueError("exclude_holidays must be true or false.")
        if holiday:
            item["exclude_holidays"] = True
        out.append(item)
    return out


def _tou_holiday(day):
    """Fixed and floating holidays commonly excluded from weekday utility periods."""
    fixed = ((1, 1), (7, 4), (12, 25))
    for year in (day.year - 1, day.year, day.year + 1):
        for month, dd in fixed:
            h = dt.date(year, month, dd)
            if day == h:
                return True
    if day.month == 5 and day.weekday() == 0 and (day + dt.timedelta(days=7)).month != 5:
        return True
    if day.month == 9 and day.weekday() == 0 and day.day <= 7:
        return True
    if day.month == 11 and day.weekday() == 3 and 22 <= day.day <= 28:
        return True
    return False


def tou_pricing(session, periods, timezone):
    end = session.get("end_time")
    if not end:
        return None
    observed = dt.datetime.fromtimestamp(end, timezone)
    when = observed
    scheduled = False
    minutes = ts.number(session.get("sched_mins"))
    if session.get("sched_mode") == "StartAt" and minutes is not None and 0 <= minutes < 1440:
        hour, minute = divmod(int(minutes), 60)
        candidate = observed.replace(hour=hour, minute=minute, second=0, microsecond=0)
        # Choose the most recent scheduled start no later than the reading.
        if candidate.timestamp() > end:
            previous = observed.date() - dt.timedelta(days=1)
            candidate = dt.datetime(previous.year, previous.month, previous.day, hour, minute, tzinfo=timezone)
        when = candidate
        scheduled = True
    hour = when.hour + when.minute / 60.0
    for p in periods:
        if when.weekday() not in p["days"] or when.month not in p["months"]:
            continue
        if p.get("exclude_holidays") and _tou_holiday(when.date()):
            continue
        a, b = p["start_hour"], p["end_hour"]
        inside = a <= hour < b if a < b else (hour >= a or hour < b)
        if inside:
            return {"rate": p["rate_kwh"], "name": p["name"], "time": when.timestamp(), "scheduled": scheduled}
    return {"rate": None, "name": "standard", "time": when.timestamp(), "scheduled": scheduled}


def _format_minutes_of_day(minutes):
    if minutes is None:
        return None
    try:
        m = int(minutes) % 1440
    except (TypeError, ValueError):
        return None
    h, mm = divmod(m, 60)
    ampm = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return "%d:%02d %s" % (h12, mm, ampm)


def _in_off_peak(hour, start_h, end_h):
    if hour is None or start_h is None or end_h is None or start_h == end_h:
        return False
    if start_h < end_h:
        return start_h <= hour < end_h
    return hour >= start_h or hour < end_h


def charging_summary(history, cfg=None, driving=None, now=None, tz=None):
    import time as _time
    cfg = cfg or {}
    driving = driving or {}
    now = _time.time() if now is None else now
    tz = tz or dt.timezone.utc
    tou = validate_tou_periods(cfg.get("tou_periods"))
    rate_std = ts.number(cfg.get("electricity_rate_kwh"))
    rate_off = ts.number(cfg.get("off_peak_rate_kwh"))
    off_start = int(cfg.get("off_peak_start_hour") if cfg.get("off_peak_start_hour") is not None else 0) % 24
    off_end = int(cfg.get("off_peak_end_hour") if cfg.get("off_peak_end_hour") is not None else 6) % 24
    loss_pct = ts.number(cfg.get("charging_loss_pct"))
    loss_pct = max(0.0, min(40.0, loss_pct)) if loss_pct is not None else 0.0
    gas_price = ts.number(cfg.get("gas_price_per_gal"))
    mpg = ts.number(cfg.get("comparison_mpg")) or 28.0

    latest = history[-1] if history else None
    latest_detail = None
    if latest:
        st = latest.get("charging")
        cable = latest.get("conn_charge_cable")
        plugged = (st in ("Charging", "Complete", "Stopped", "NoPower")
                   or (latest.get("charge_port_door_open") is True
                       and latest.get("charge_port_latch") == "Engaged"
                       and cable not in (None, "", "<invalid>")))
        lim = latest.get("limit")
        bat = latest.get("battery")
        sched_pending = bool(latest.get("scheduled_charging_pending"))
        plugged_not_charging = bool(
            plugged and (
                st in ("Stopped", "NoPower")
                or (st != "Charging" and not sched_pending and lim is not None and bat is not None and bat < lim - 2)
            )
        )
        guidance = None
        if lim is not None:
            if lim <= 80:
                guidance = "Daily limit %d%% is within the recommended <=80%% range for battery longevity." % int(round(lim))
            else:
                guidance = "Charge limit is %d%%. Consider 80%% for daily driving unless preparing for a trip." % int(round(lim))
        usable = latest.get("usable_battery")
        cold_locked = round(max(0.0, bat - usable), 1) if (bat is not None and usable is not None and bat > usable) else 0.0
        sched_mode = latest.get("scheduled_charging_mode")
        sched_mins = latest.get("scheduled_charging_start_time_minutes")
        sched_label = None
        if sched_mode and sched_mode != "Off":
            tlabel = _format_minutes_of_day(sched_mins)
            if sched_mode == "StartAt" and tlabel:
                sched_label = "Start at %s" % tlabel
            elif sched_mode == "DepartBy" and tlabel:
                sched_label = "Depart by %s" % tlabel
            else:
                sched_label = str(sched_mode)
        latest_detail = {
            "state": st,
            "plugged_in": plugged,
            "plugged_not_charging": plugged_not_charging,
            "charge_limit": lim,
            "charge_limit_guidance": guidance,
            "energy_added_kwh": latest.get("energy_added"),
            "miles_added": latest.get("miles_added"),
            "charge_rate_mph": latest.get("charge_rate"),
            "charger_power_kw": latest.get("charger_power"),
            "minutes_to_full": latest.get("minutes_to_full_charge"),
            "scheduled_label": sched_label,
            "scheduled_pending": sched_pending,
            "off_peak_enabled": bool(latest.get("off_peak_charging_enabled")),
            "cold_locked_pct": cold_locked,
            "battery_heater_on": bool(latest.get("battery_heater_on")),
        }

    sessions = []
    prev = None
    known_sched = (None, None)
    for h in history:
        e = h.get("energy_added")
        st = h.get("charging")
        bat = h.get("battery")
        t = h.get("charge_time") or h.get("time")
        fast = bool(h.get("fast_charger_present"))
        sm = h.get("scheduled_charging_mode")
        smin = h.get("scheduled_charging_start_time_minutes")
        if tou:
            if sm is not None:
                if smin is None and sm == known_sched[0]:
                    smin = known_sched[1]
                known_sched = (sm, smin)
            sm, smin = known_sched
        if prev is None:
            if e is not None and e > 0.05:
                sessions.append({
                    "window_start": None, "window_end": t, "end_time": t,
                    "energy_kwh": round(e, 2),
                    "miles_added": round(h["miles_added"], 1) if h.get("miles_added") is not None else None,
                    "start_soc": None, "end_soc": bat, "fast_charger": fast,
                    "sched_mode": sm, "sched_mins": smin, "source": "latest_reported", "estimated": True,
                })
        else:
            last = sessions[-1] if sessions else None
            if (last is not None and (st in ("Charging", "Starting") or prev.get("charging") in ("Charging", "Starting"))
                    and e is not None and last["energy_kwh"] is not None and e >= last["energy_kwh"]
                    and (t - last["end_time"]) <= 86400):
                last["end_time"] = t
                last["window_end"] = t
                last["energy_kwh"] = round(e, 2)
                if h.get("miles_added") is not None:
                    last["miles_added"] = round(h["miles_added"], 1)
                last["end_soc"] = bat
                last["source"] = "observed_charging"
            elif e is not None and e > 0.05 and (
                    last is None or last["energy_kwh"] is None
                    or abs(e - last["energy_kwh"]) > 0.1
                    or (bat is not None and prev.get("battery") is not None and bat >= prev["battery"] + 2)):
                sessions.append({
                    "window_start": prev["time"], "window_end": t, "end_time": t,
                    "energy_kwh": round(e, 2),
                    "miles_added": round(h["miles_added"], 1) if h.get("miles_added") is not None else None,
                    "start_soc": prev.get("battery"), "end_soc": bat, "fast_charger": fast,
                    "sched_mode": sm, "sched_mins": smin,
                    "source": "snapshot_delta" if (bat is not None and prev.get("battery") is not None and bat > prev["battery"]) else "snapshot_reported",
                    "estimated": True,
                })
            elif (e is None or e <= 0.05) and bat is not None and prev.get("battery") is not None and bat >= prev["battery"] + 3:
                sessions.append({
                    "window_start": prev["time"], "window_end": t, "end_time": t,
                    "energy_kwh": None, "miles_added": None,
                    "start_soc": prev.get("battery"), "end_soc": bat, "fast_charger": fast,
                    "sched_mode": sm, "sched_mins": smin, "source": "soc_jump_only", "estimated": True,
                })
        prev = h

    week_cut = now - 7 * 86400
    month_cut = now - 30 * 86400
    totals = {"week_kwh": 0.0, "week_wall_kwh": 0.0, "week_cost": 0.0,
              "month_kwh": 0.0, "month_wall_kwh": 0.0, "month_cost": 0.0,
              "total_kwh": 0.0, "total_wall_kwh": 0.0, "total_cost": 0.0,
              "costed_miles_added": 0.0, "has_cost": False}

    for s in sessions:
        ek = s["energy_kwh"]
        if ek is None:
            s["wall_kwh"] = s["rate_used"] = s["tier"] = s["cost"] = None
            continue
        wall = round(ek * (1.0 + loss_pct / 100.0), 2)
        s["wall_kwh"] = wall
        hour = None
        if s.get("sched_mode") == "StartAt" and s.get("sched_mins") is not None and not s["fast_charger"]:
            hour = (int(s["sched_mins"]) // 60) % 24
        elif s["end_time"]:
            hour = dt.datetime.fromtimestamp(s["end_time"], tz).hour
        if rate_off is not None and not s["fast_charger"] and _in_off_peak(hour, off_start, off_end):
            r_use, tier = rate_off, "off-peak"
        else:
            r_use, tier = rate_std, "standard"
        if tou and not s["fast_charger"]:
            priced = tou_pricing(s, tou, tz)
            if priced is not None:
                if priced["rate"] is not None:
                    r_use, tier = priced["rate"], priced["name"]
                s["pricing_time"] = priced["time"]
                s["pricing_basis"] = "scheduled start" if priced["scheduled"] else "snapshot time"
        s["rate_used"] = r_use
        s["tier"] = tier if r_use is not None else None
        s["cost"] = round(wall * r_use, 2) if r_use is not None else None
        totals["total_kwh"] += ek
        totals["total_wall_kwh"] += wall
        if s["cost"] is not None:
            totals["has_cost"] = True
            totals["total_cost"] += s["cost"]
            if s.get("miles_added"):
                totals["costed_miles_added"] += s["miles_added"]
        if s["end_time"] and s["end_time"] >= week_cut:
            totals["week_kwh"] += ek
            totals["week_wall_kwh"] += wall
            if s["cost"] is not None:
                totals["week_cost"] += s["cost"]
        if s["end_time"] and s["end_time"] >= month_cut:
            totals["month_kwh"] += ek
            totals["month_wall_kwh"] += wall
            if s["cost"] is not None:
                totals["month_cost"] += s["cost"]

    for s in sessions:
        s.pop("sched_mode", None)
        s.pop("sched_mins", None)

    cpm = cpm_basis = basis_miles = None
    if totals["has_cost"]:
        if driving.get("total_miles") and driving["total_miles"] >= 5:
            cpm = round(totals["total_cost"] / driving["total_miles"], 3)
            cpm_basis = "odometer"
            basis_miles = driving["total_miles"]
        elif totals["costed_miles_added"] > 0:
            cpm = round(totals["total_cost"] / totals["costed_miles_added"], 3)
            cpm_basis = "rated_miles_added"
            basis_miles = totals["costed_miles_added"]

    gas_savings = None
    if gas_price is not None and gas_price > 0 and mpg > 0 and cpm is not None and basis_miles:
        gas_cpm = round(gas_price / mpg, 3)
        sav_pm = round(gas_cpm - cpm, 3)
        gas_savings = {
            "gas_price_per_gal": gas_price, "comparison_mpg": mpg,
            "gas_cost_per_mile": gas_cpm, "ev_cost_per_mile": cpm,
            "savings_per_mile": sav_pm, "estimated_savings": round(sav_pm * basis_miles, 2),
            "basis_miles": round(basis_miles, 1), "basis": cpm_basis,
        }

    return {
        "state": None if not latest else latest.get("charging"),
        "energy_added": None if not latest else latest.get("energy_added"),
        "charge_rate": None if not latest else latest.get("charge_rate"),
        "charger_power": None if not latest else latest.get("charger_power"),
        "limit": None if not latest else latest.get("limit"),
        "latest": latest_detail,
        "sessions": list(reversed(sessions))[:20],
        "session_count": len(sessions),
        "rate": {
            "tou_periods": tou,
            "electricity_rate_kwh": rate_std,
            "off_peak_rate_kwh": rate_off,
            "off_peak_start_hour": off_start,
            "off_peak_end_hour": off_end,
            "charging_loss_pct": loss_pct,
        },
        "spend": {
            "week_kwh": round(totals["week_kwh"], 2),
            "week_wall_kwh": round(totals["week_wall_kwh"], 2),
            "week_cost": round(totals["week_cost"], 2) if totals["has_cost"] else None,
            "month_kwh": round(totals["month_kwh"], 2),
            "month_wall_kwh": round(totals["month_wall_kwh"], 2),
            "month_cost": round(totals["month_cost"], 2) if totals["has_cost"] else None,
            "total_kwh": round(totals["total_kwh"], 2),
            "total_wall_kwh": round(totals["total_wall_kwh"], 2),
            "total_cost": round(totals["total_cost"], 2) if totals["has_cost"] else None,
            "cost_per_mile": cpm,
            "cost_per_mile_basis": cpm_basis,
        },
        "gas_savings": gas_savings,
        "estimate_note": "Charging sessions and costs are estimated from periodic snapshots. Multiple charges between daily readings cannot all be separated.",
    }


def software_updates(history, now):
    versions = []
    for h in history:
        ver = h.get("software")
        if not ver:
            continue
        t = h["time"]
        if versions and versions[-1]["version"] == ver:
            versions[-1]["last_seen"] = t
            versions[-1]["readings"] += 1
        else:
            versions.append({"version": ver, "first_seen": t, "last_seen": t, "readings": 1})
    for v in versions:
        v["days_on_version"] = round(max(0.0, (v["last_seen"] - v["first_seen"]) / 86400.0), 1)
    avg_days = None
    if len(versions) >= 2:
        gaps = [(versions[i]["first_seen"] - versions[i - 1]["first_seen"]) / 86400.0
                for i in range(1, len(versions)) if versions[i]["first_seen"] >= versions[i - 1]["first_seen"]]
        if gaps:
            avg_days = round(sum(gaps) / len(gaps), 1)
    pending = None
    for h in reversed(history):
        su = h.get("software_update")
        if isinstance(su, dict):
            status = str(su.get("status") or "").strip()
            ver = str(su.get("version") or "").strip()
            if status or ver:
                dur = ts.number(su.get("expected_duration_sec"))
                pending = {
                    "status": status or "available",
                    "version": ver or None,
                    "download_perc": ts.number(su.get("download_perc")),
                    "install_perc": ts.number(su.get("install_perc")),
                    "expected_duration_min": int(round(dur / 60.0)) if dur is not None else None,
                }
            break
    return {
        "current_version": versions[-1]["version"] if versions else None,
        "pending": pending,
        "history": list(reversed(versions)),
        "avg_days_between_updates": avg_days,
        "queue_note": "Tesla does not expose rollout queue position or arrival dates. Pending updates appear here once pushed to the car.",
    }


def staleness(latest, now):
    if not latest:
        return {"stale": False, "age_hours": None}
    age_h = max(0.0, (now - latest["time"]) / 3600.0)
    return {"stale": age_h > 36.0, "age_hours": round(age_h, 1)}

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


def positive(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and n > 0 else None


def battery_health(history, original):
    original_value = positive(original)
    by_time = {}
    for h in history:
        fr = positive(h.get("full_range"))
        if fr is None:
            continue
        t = h.get("charge_time")
        if t is None:
            t = h.get("time")
        if t is None:
            t = h.get("collected_at")
        t = parse_time(t)
        if t is None or not math.isfinite(t):
            continue
        by_time[t] = {
            "time": t,
            "full_range": fr,
            "battery": ts.number(h.get("battery")),
            "odometer": ts.number(h.get("odometer")),
            "outside_c": ts.number(h.get("outside_c")),
        }
    points = [by_time[t] for t in sorted(by_time)]
    result = {
        "estimated_full_range": None,
        "original_range_miles": original_value,
        "baseline_range": original_value,
        "baseline_source": "configured" if original_value is not None else "observed_peak",
        "health_pct": None,
        "degradation_pct": None,
        "range_loss_miles": None,
        "observed_change_miles": None,
        "observed_change_pct": None,
        "annual_degradation_pct": None,
        "first_full_range": None,
        "peak_full_range": None,
        "span_days": 0.0,
        "samples": 0,
        "series": [],
    }
    if not points:
        return result
    first, latest = points[0], points[-1]
    peak = max(p["full_range"] for p in points)
    baseline = original_value if original_value is not None else peak
    span = max(0.0, (latest["time"] - first["time"]) / 86400.0)
    change = latest["full_range"] - first["full_range"] if len(points) >= 2 else None
    annual = None
    if len(points) >= 3 and span >= 14:
        xs = [(p["time"] - first["time"]) / 86400.0 for p in points]
        ys = [p["full_range"] / baseline * 100.0 for p in points]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        denom = sum((x - mx) ** 2 for x in xs)
        if denom > 0:
            annual = -sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom * 365.25
    result.update({
        "estimated_full_range": latest["full_range"],
        "baseline_range": baseline,
        "health_pct": latest["full_range"] / baseline * 100.0,
        "degradation_pct": (baseline - latest["full_range"]) / baseline * 100.0,
        "range_loss_miles": baseline - latest["full_range"],
        "observed_change_miles": change,
        "observed_change_pct": change / first["full_range"] * 100.0 if change is not None else None,
        "annual_degradation_pct": annual,
        "first_full_range": first["full_range"],
        "peak_full_range": peak,
        "span_days": span,
        "samples": len(points),
        "series": [dict(p, health_pct=p["full_range"] / baseline * 100.0,
                        degradation_pct=(baseline - p["full_range"]) / baseline * 100.0) for p in points],
    })
    return result


def current_tires(history):
    if not history:
        return {}
    tires = {key: dict(value) for key, value in history[-1]["tires"].items()}
    for key, tire in tires.items():
        for field in ("psi", "recommended", "last_seen"):
            if tire.get(field) is not None:
                continue
            for h in reversed(history[:-1]):
                previous = h["tires"][key]
                if previous.get(field) is not None:
                    tire[field] = previous[field]
                    if field == "psi":
                        tire["normalized_psi"] = previous.get("normalized_psi")
                        tire["carried_from"] = h["time"]
                    break
    return tires


def detect_sync_conflicts(root, demo=False):
    """Find possible conflict copies by filename only; never read secret files."""
    root = Path(root)
    conflicts = []
    pattern = re.compile(r"(?: [0-9]+| \([0-9]+\)|[ _-]*\(conflicted copy[^)]*\)|[ _-]+conflicted copy.*)\.(?:sqlite3?|db|json)(?:-wal|-shm)?$", re.I)
    folders = [("demo", root / "demo")] if demo else [("", root), ("data", root / "data"), ("secrets", root / "secrets"), ("secrets/mac", root / "secrets" / "mac")]
    for label, folder in folders:
        try:
            if not folder.is_dir():
                continue
            for item in sorted(folder.iterdir()):
                if not item.is_file() or not pattern.search(item.name):
                    continue
                if not label and not item.name.lower().startswith(("config", "myteslastats")):
                    continue
                conflicts.append((label + "/" if label else "") + item.name)
        except OSError:
            continue
    return conflicts


def fsd_summary(entries):
    valid = [e for e in entries if isinstance(e, dict) and isinstance(e.get("date"), str)
             and ts.number(e.get("fsd_miles")) is not None and ts.number(e.get("total_miles")) is not None]
    valid.sort(key=lambda e: e["date"])
    out = []
    for i, e in enumerate(valid):
        item = dict(e)
        item["lifetime_pct"] = e["fsd_miles"] / e["total_miles"] * 100.0 if e["total_miles"] > 0 else None
        item["interval_fsd_miles"] = item["interval_total_miles"] = item["interval_pct"] = None
        if i:
            prev = valid[i - 1]
            df = e["fsd_miles"] - prev["fsd_miles"]
            dtot = e["total_miles"] - prev["total_miles"]
            item["interval_fsd_miles"] = df
            item["interval_total_miles"] = dtot
            if dtot > 0 and 0 <= df <= dtot:
                item["interval_pct"] = df / dtot * 100.0
        out.append(item)
    return out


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
    if health.get("health_pct") is not None and health.get("baseline_source") != "observed_peak":
        notes.append("Estimated battery health is %.1f%% of the original range you entered." % health["health_pct"])
    elif health.get("estimated_full_range") is not None:
        notes.append("Estimated full range is %.1f miles. Showing health relative to the highest observed range; enter the original range to estimate total degradation." % health["estimated_full_range"])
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
        cfg["electricity_rate_kwh"] = 0.18
        cfg["off_peak_rate_kwh"] = 0.12
        cfg["off_peak_start_hour"] = 0
        cfg["off_peak_end_hour"] = 6
        cfg["charging_loss_pct"] = 10
        cfg["gas_price_per_gal"] = 3.50
        cfg["comparison_mpg"] = 28
    db_path = root / "demo" / "demo.sqlite3" if demo else root / "data" / "tesla.sqlite3"
    src = read_db(db_path)
    rows = src["snapshots"]
    history = build_history(rows)
    latest = dict(history[-1]) if history else None
    if latest is not None:
        latest["tires"] = current_tires(history)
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
            "projected_annual_miles": round(s["miles_per_day"] * 365) if (s["observed_days"] and s["observed_days"] >= 7 and s["miles_per_day"]) else None,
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
    fsd = [e for e in fsd if isinstance(e, dict)]
    fsd_details = fsd_summary(fsd)
    week = weekly(history, driving, drain, leaks, health, fsd_details, rems, extra["recent_alerts"]["items"], now, tz)
    conflicts = detect_sync_conflicts(root, demo=demo)
    warnings = []
    if conflicts:
        warnings.append("Possible sync conflict file(s) detected: %s. Review these copies to avoid using stale data." % ", ".join(conflicts))
    tokens = (root / "secrets" / "tokens.json").exists()
    return {
        "generated_at": now,
        "demo": bool(demo),
        "car": cfg["car_name"],
        "config": cfg,
        "latest": latest,
        "history": history,
        "driving": driving,
        "charging": charging_summary(history, cfg, driving, now, tz),
        "software_updates": software_updates(history, now),
        "staleness": staleness(latest, now),
        "drain": drain,
        "health": health,
        "leaks": leaks,
        "efficiency_temp": efficiency_by_temp(history),
        "software": software_history(history),
        "reminders": rems,
        "alerts": extra["recent_alerts"],
        "service": extra["service_history"],
        "fsd": fsd,
        "fsd_details": fsd_details,
        "usage": usage,
        "weekly": week,
        "can_refresh": (not demo) and cfg.get("mode") == "both" and tokens,
        "mode": cfg.get("mode"),
        "warnings": warnings,
        "sync_conflicts": conflicts,
    }
