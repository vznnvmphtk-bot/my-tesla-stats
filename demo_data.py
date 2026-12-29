"""Build clearly labeled example data for previewing My Tesla Stats."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from pathlib import Path

import tesla_snapshot as ts

DEMO_VIN = "EXAMPLECAR0000001"


def build(root, now=None):
    root = Path(root)
    demo = root / "demo"
    demo.mkdir(parents=True, exist_ok=True)
    path = demo / "demo.sqlite3"
    if path.exists():
        path.unlink()
    now = time.time() if now is None else now
    con = sqlite3.connect(str(path))
    con.executescript("""
    CREATE TABLE snapshots (
     id INTEGER PRIMARY KEY AUTOINCREMENT, vin TEXT NOT NULL, collected_at REAL NOT NULL,
     source TEXT NOT NULL, vehicle_time REAL, charge_time REAL, odometer REAL,
     battery_level REAL, battery_range REAL, full_range REAL, charging_state TEXT,
     outside_temp REAL, tire_fl REAL, tire_fr REAL, tire_rl REAL, tire_rr REAL,
     tire_warnings TEXT, data_json TEXT NOT NULL);
    CREATE TABLE usage_events (
     id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, month TEXT NOT NULL,
     endpoint TEXT NOT NULL, status INTEGER, cost_micro INTEGER NOT NULL);
    CREATE TABLE monthly_usage (
     month TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0, cost_micro INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE extras (
     id INTEGER PRIMARY KEY AUTOINCREMENT, vin TEXT NOT NULL, collected_at REAL NOT NULL,
     kind TEXT NOT NULL, data_json TEXT NOT NULL);
    """)
    odo = 12000.0
    battery = 78.0
    full = 310.0
    versions = [(0, "2026.32.1"), (18, "2026.38.4"), (32, "2026.44.2")]
    start = now - 41 * 86400
    for i in range(42):
        t = start + i * 86400 + 19 * 3600
        outside = 4 + 10 * math.sin(i / 6.0) - (6 if i > 28 else 0)
        driven = 0 if i % 7 == 6 else 18 + (i % 5) * 6
        charging = i % 4 == 0
        if charging:
            battery = min(80, battery + 22)
            state = "Charging"
            energy = 14.5
            rate = 28
            power = 7
        else:
            battery = max(28, battery - driven * 0.28 - 0.4)
            state = "Disconnected"
            energy = 0
            rate = 0
            power = 0
        odo += driven
        full = round(312.0 - i * (2.0 / 41) + math.sin(i / 3.0) * 0.45, 2)
        rated = full * battery / 100.0
        # Slow leak on rear left, partly masked by temperature.
        base_bar = 2.90
        leak = max(0, i - 10) * 0.006
        tires = {
            "fl": base_bar + 0.02,
            "fr": base_bar + 0.01,
            "rl": base_bar - leak,
            "rr": base_bar,
        }
        version = versions[0][1]
        for idx, ver in versions:
            if i >= idx:
                version = ver
        stamp = int(t * 1000)
        sw_update = ({"status": "downloading", "version": "2026.48.1", "download_perc": 65, "install_perc": 0, "expected_duration_sec": 2400}
                     if i == 41 else {"status": "", "version": " ", "download_perc": 0, "install_perc": 0, "expected_duration_sec": 0})
        vehicle = {
            "timestamp": stamp, "odometer": round(odo, 1), "car_version": version,
            "vehicle_name": "Example car", "locked": True, "sentry_mode": False,
            "software_update": sw_update,
            "tpms_pressure_fl": tires["fl"], "tpms_pressure_fr": tires["fr"],
            "tpms_pressure_rl": tires["rl"], "tpms_pressure_rr": tires["rr"],
            "tpms_rcp_front_value": None if i == 41 else 2.9,
            "tpms_rcp_rear_value": None if i == 41 else 2.9,
            **{("tpms_last_seen_pressure_time_" + key): (None if i == 41 else stamp) for key, _ in ts.TIRES},
        }
        data = {
            "charge_state": {
                "timestamp": stamp, "battery_level": round(battery, 1), "usable_battery_level": round(max(0, battery - (1 if outside < 2 else 0)), 1),
                "battery_range": round(rated, 2), "charging_state": state, "charge_limit_soc": 80,
                "charge_energy_added": energy, "charge_miles_added_rated": round(energy * 3.8, 1) if energy else 0,
                "charge_rate": rate, "charger_power": power,
                "scheduled_charging_mode": "StartAt", "scheduled_charging_pending": False,
                "scheduled_charging_start_time_minutes": 30, "off_peak_charging_enabled": True,
                "charge_port_door_open": charging, "charge_port_latch": "Engaged",
                "conn_charge_cable": "SAE" if charging else "<invalid>",
            },
            "climate_state": {"timestamp": stamp, "inside_temp": outside + 3, "outside_temp": round(outside, 1),
                              "is_climate_on": False, "is_preconditioning": False},
            "vehicle_state": vehicle,
        }
        con.execute(
            """INSERT INTO snapshots
            (vin,collected_at,source,vehicle_time,charge_time,odometer,battery_level,battery_range,
             full_range,charging_state,outside_temp,tire_fl,tire_fr,tire_rl,tire_rr,tire_warnings,data_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (DEMO_VIN, t, "vehicle_data" if i % 3 == 0 else "vehicle_data_cached", t, t, round(odo, 1),
             round(battery, 1), round(rated, 2), full, state, round(outside, 1),
             tires["fl"], tires["fr"], tires["rl"], tires["rr"], "[]", json.dumps(data)),
        )
    alerts = [
        {"name": "EXAMPLE_tirePressure", "user_text": "Example: rear tire pressure is lower than usual",
         "time": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(now - 2 * 86400))},
        {"name": "EXAMPLE_charge", "user_text": "Example: charging session completed",
         "time": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(now - 5 * 86400))},
    ]
    service = [
        {"visit_type": "service_center", "status": "delivered", "completed_at": "2026-06-12T15:00:00Z",
         "location": {"name": "Example Service Center"}},
        {"visit_type": "mobile", "status": "delivered", "completed_at": "2025-11-03T15:00:00Z",
         "location": {"name": "Example Mobile Service"}},
    ]
    con.execute("INSERT INTO extras(vin,collected_at,kind,data_json) VALUES (?,?,?,?)",
                (DEMO_VIN, now, "recent_alerts", json.dumps(alerts)))
    con.execute("INSERT INTO extras(vin,collected_at,kind,data_json) VALUES (?,?,?,?)",
                (DEMO_VIN, now, "service_history", json.dumps(service)))
    month = time.strftime("%Y-%m", time.gmtime(now))
    con.execute("INSERT INTO monthly_usage(month,requests,cost_micro) VALUES (?,?,?)", (month, 46, 28000))
    for endpoint, n, cost in (("vehicle_data_cached", 32, 0), ("vehicle_data", 14, 28000),
                              ("recent_alerts", 6, 0), ("service_history", 2, 0)):
        for _ in range(n):
            con.execute("INSERT INTO usage_events(at,month,endpoint,status,cost_micro) VALUES (?,?,?,?,?)",
                        (now, month, endpoint, 200, cost // n if n else 0))
    con.commit()
    con.close()
    fsd = [
        {"id": "demo1", "date": time.strftime("%Y-%m-%d", time.gmtime(now - 21 * 86400)), "fsd_miles": 420, "total_miles": 980},
        {"id": "demo2", "date": time.strftime("%Y-%m-%d", time.gmtime(now - 14 * 86400)), "fsd_miles": 610, "total_miles": 1280},
        {"id": "demo3", "date": time.strftime("%Y-%m-%d", time.gmtime(now - 7 * 86400)), "fsd_miles": 790, "total_miles": 1510},
        {"id": "demo4", "date": time.strftime("%Y-%m-%d", time.gmtime(now - 1 * 86400)), "fsd_miles": 940, "total_miles": 1720},
    ]
    versions_for_log = ["2026.38.4", "2026.38.4", "2026.44.2", "2026.44.2"]
    notes = ["Example: weekly commute", "Example: highway trip", "", "Example: mixed city and highway driving"]
    for entry, version, note in zip(fsd, versions_for_log, notes):
        entry["software"] = version
        if note:
            entry["note"] = note
    (demo / "fsd.json").write_text(json.dumps(fsd, indent=2) + "\n", encoding="utf-8")
    return path
