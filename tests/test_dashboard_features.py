#!/usr/bin/env python3
import csv
import datetime as dt
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

import analytics
import demo_data
import server
import tesla_snapshot as ts

NOW = 1_800_000_000


def point(day, full):
    return {"charge_time": NOW + day * 86400, "full_range": full, "odometer": 1000 + day}


class DashboardFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        demo_data.build(self.root, now=NOW)
        (self.root / "data").mkdir()
        shutil.copy2(self.root / "demo" / "demo.sqlite3", self.root / "data" / "tesla.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_battery_health_deduplication_and_trend(self):
        history = [point(30, 290), point(0, 300), point(15, 295), point(30, 290)]
        h = analytics.battery_health(history, 320)
        self.assertEqual(h["samples"], 3)
        self.assertEqual(h["baseline_source"], "configured")
        self.assertAlmostEqual(h["health_pct"], 290 / 320 * 100)
        self.assertAlmostEqual(h["degradation_pct"], 30 / 320 * 100)
        self.assertEqual(h["range_loss_miles"], 30)
        self.assertEqual(h["observed_change_miles"], -10)
        self.assertAlmostEqual(h["observed_change_pct"], -10 / 300 * 100)
        self.assertAlmostEqual(h["annual_degradation_pct"], (10 / 30) / 320 * 100 * 365.25)

        observed = analytics.battery_health(history, None)
        self.assertEqual(observed["baseline_source"], "observed_peak")
        self.assertAlmostEqual(observed["health_pct"], 290 / 300 * 100)
        self.assertIsNone(analytics.battery_health([point(0, 300), point(20, 290)], None)["annual_degradation_pct"])
        self.assertIsNone(analytics.battery_health([point(0, 300), point(7, 295), point(13, 290)], None)["annual_degradation_pct"])
        self.assertIsNotNone(analytics.battery_health([point(0, 300), point(7, 295), point(14, 290)], None)["annual_degradation_pct"])
        empty = analytics.battery_health([], None)
        self.assertEqual(empty["series"], [])
        self.assertIsNone(empty["health_pct"])

    def test_save_and_clear_baseline_preserves_settings(self):
        analytics.save_config(self.root, {"distance_unit": "km", "electricity_rate_kwh": .2, "mode": "dashboard"})
        app = server.App(self.root)
        app.settings({"original_range_miles": "320"})
        cfg = analytics.load_config(self.root)
        self.assertEqual(cfg["original_range_miles"], 320)
        self.assertEqual(cfg["distance_unit"], "km")
        self.assertEqual(cfg["electricity_rate_kwh"], .2)
        self.assertEqual(cfg["mode"], "dashboard")
        if os.name != "nt":
            self.assertEqual((self.root / "config.json").stat().st_mode & 0o777, 0o600)
        self.assertIn('"baseline_source": "configured"', (self.root / "MyTeslaStats.html").read_text())
        for bad in (0, -1, 49, 1001, True, "nan", "inf", "bad", []):
            with self.assertRaises(server.UserError):
                app.settings({"original_range_miles": bad})
        self.assertEqual(analytics.load_config(self.root)["original_range_miles"], 320)
        app.settings({"original_range_miles": None})
        self.assertEqual(analytics.collect(self.root)["health"]["baseline_source"], "observed_peak")
        with self.assertRaises(server.UserError):
            server.App(self.root, demo=True).settings({"original_range_miles": 300})

    def test_tires_carry_forward_independently_and_import(self):
        db = self.root / "data" / "tesla.sqlite3"
        con = sqlite3.connect(str(db))
        rows = con.execute("SELECT id, data_json FROM snapshots ORDER BY collected_at").fetchall()
        earlier_id, earlier_json = rows[-3]
        middle_id, middle_json = rows[-2]
        last_id, last_json = rows[-1]
        middle = json.loads(middle_json)
        last = json.loads(last_json)
        middle["vehicle_state"]["tpms_rcp_front_value"] = 3.0
        middle["vehicle_state"]["tpms_rcp_rear_value"] = None
        middle["vehicle_state"]["tpms_last_seen_pressure_time_fl"] = None
        earlier = json.loads(earlier_json)
        earlier["vehicle_state"]["tpms_rcp_rear_value"] = 2.8
        last["vehicle_state"]["tpms_rcp_front_value"] = None
        con.executemany("UPDATE snapshots SET data_json=? WHERE id=?", [
            (json.dumps(earlier), earlier_id), (json.dumps(middle), middle_id), (json.dumps(last), last_id)])
        con.execute("UPDATE snapshots SET tire_fr=NULL WHERE id=?", (last_id,))
        con.commit()
        con.row_factory = sqlite3.Row
        export = self.root / "export.json"
        ts.export_snapshots(con, export)
        con.close()

        data = analytics.collect(self.root, now=NOW)
        tires = data["latest"]["tires"]
        self.assertAlmostEqual(tires["fl"]["recommended"], 3.0 * ts.BAR_TO_PSI)
        self.assertAlmostEqual(tires["rl"]["recommended"], 2.8 * ts.BAR_TO_PSI)
        self.assertEqual(tires["fl"]["last_seen"], earlier["vehicle_state"]["timestamp"] / 1000)
        self.assertEqual(tires["fr"]["last_seen"], middle["vehicle_state"]["timestamp"] / 1000)
        self.assertIsNotNone(tires["fr"]["psi"])
        self.assertIsNone(data["history"][-1]["tires"]["fl"]["recommended"])

        dest = ts.Tracker(self.root / "dest", env={})
        with dest.locked():
            ts.import_snapshots(dest.db, export)
        imported = analytics.collect(self.root / "dest", now=NOW)
        self.assertEqual(imported["latest"]["tires"], tires)
        self.assertEqual(imported["health"]["samples"], data["health"]["samples"])

    def test_fsd_notes_versions_and_intervals(self):
        app = server.App(self.root)
        app.fsd_change({"date": "2027-01-15", "fsd_miles": 200, "total_miles": 400, "note": "  Highway trip  "})
        entries = analytics.collect(self.root)["fsd"]
        self.assertEqual(entries[-1]["note"], "Highway trip")
        self.assertEqual(entries[-1]["software"], "2026.44.2")
        backdate = dt.datetime.fromtimestamp(NOW - 40 * 86400, dt.timezone.utc).date().isoformat()
        app.fsd_change({"date": backdate, "fsd_miles": 10, "total_miles": 20, "note": "x" * 160})
        self.assertEqual(analytics.collect(self.root)["fsd"][0]["software"], "2026.32.1")
        for bad in ("x" * 161, 123):
            with self.assertRaises(server.UserError):
                app.fsd_change({"date": "2027-01-16", "fsd_miles": 210, "total_miles": 420, "note": bad})
        legacy = [
            {"date": "2026-01-01", "fsd_miles": 100, "total_miles": 200},
            {"date": "2026-01-02", "fsd_miles": 180, "total_miles": 300},
            {"date": "2026-01-03", "fsd_miles": 10, "total_miles": 20},
        ]
        details = analytics.fsd_summary(list(reversed(legacy)))
        self.assertEqual(details[0]["lifetime_pct"], 50)
        self.assertIsNone(details[0]["interval_pct"])
        self.assertEqual(details[1]["interval_pct"], 80)
        self.assertIsNone(details[2]["interval_pct"])
        app.fsd_change({"id": entries[-1]["id"]}, delete=True)
        self.assertEqual(len(analytics.collect(self.root)["fsd"]), 1)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to execute CSV export")
    def test_csv_columns_and_formula_escaping(self):
        js = (ROOT / "dashboard" / "dashboard.js").read_text()
        code = js[js.index("function csvCell"):js.index("function exportFsdCsv")]
        entry = analytics.fsd_summary([
            {"date": "2026-01-01", "fsd_miles": 100, "total_miles": 200},
            {"date": "2026-01-02", "fsd_miles": 180, "total_miles": 300, "software": "2026.44.2", "note": '=HYPERLINK("example")'},
        ])
        script = "const has=v=>v!==null&&v!==undefined&&Number.isFinite(Number(v));\n" + code
        script += "\nprocess.stdout.write(fsdCsv(" + json.dumps(entry) + "));"
        out = subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True).stdout
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0][:4], ["date", "fsd_distance", "total_distance", "fsd_pct"])
        self.assertEqual(rows[2][6], "80.00")
        self.assertEqual(rows[2][7], "2026.44.2")
        self.assertEqual(rows[2][8], '\'=HYPERLINK("example")')
        self.assertEqual(rows[2][9], "mi")

    def test_sync_conflicts_in_live_and_offline_views(self):
        (self.root / "secrets").mkdir()
        (self.root / "data" / "fsd 2.json").write_text("[]")
        (self.root / "data" / "tesla (1).sqlite3").write_text("")
        (self.root / "secrets" / "tokens 2.json").write_text("not read")
        (self.root / "config 2.json").write_text("{}")
        (self.root / "data" / "fsd.json").write_text("[]")
        expected = {"config 2.json", "data/fsd 2.json", "data/tesla (1).sqlite3", "secrets/tokens 2.json"}
        data = analytics.collect(self.root)
        self.assertEqual(set(data["sync_conflicts"]), expected)
        self.assertEqual(len(data["warnings"]), 1)
        page = server.standalone(self.root)
        self.assertIn("Possible sync conflict", page)
        self.assertNotIn("not read", page)
        self.assertEqual(analytics.collect(self.root, demo=True)["sync_conflicts"], [])

    def test_multiple_tou_periods_use_scheduled_start(self):
        tz = ZoneInfo("America/Chicago")
        periods = [
            {"name": "night", "start_hour": 23, "end_hour": 6, "rate_kwh": .10},
            {"name": "summer evening", "start_hour": 16, "end_hour": 21, "days": [0, 1, 2, 3, 4], "months": [6, 7, 8, 9], "rate_kwh": .40},
            {"name": "other", "start_hour": 0, "end_hour": 24, "rate_kwh": .20},
        ]
        analytics.save_config(self.root, {"tou_periods": periods, "charging_loss_pct": 10, "electricity_rate_kwh": .25})
        cfg = analytics.load_config(self.root)
        analytics.save_config(self.root, {"car_name": "Example"})
        self.assertEqual(analytics.load_config(self.root)["tou_periods"], cfg["tou_periods"])

        def summary(when, **kw):
            t = when.timestamp()
            h = {"time": t, "charge_time": t, "energy_added": 10, "charging": "Disconnected", "battery": 70}
            h.update(kw)
            return analytics.charging_summary([h], cfg, {}, t, tz)["sessions"][0]

        winter = dt.datetime(2026, 12, 29, 18, 0, tzinfo=tz)
        s = summary(winter, scheduled_charging_mode="StartAt", scheduled_charging_start_time_minutes=15)
        self.assertEqual(s["tier"], "night")
        self.assertEqual(s["cost"], 1.10)
        self.assertEqual(dt.datetime.fromtimestamp(s["pricing_time"], tz).hour, 0)
        self.assertEqual(summary(winter)["tier"], "other")
        summer = dt.datetime(2026, 7, 14, 18, 0, tzinfo=tz)
        self.assertEqual(summary(summer)["tier"], "summer evening")
        fast = summary(winter, scheduled_charging_mode="StartAt", scheduled_charging_start_time_minutes=15, fast_charger_present=True)
        self.assertEqual(fast["tier"], "standard")
        with self.assertRaises(server.UserError):
            server.App(self.root).settings({"tou_periods": [{"name": "bad", "start_hour": 30, "end_hour": 2, "rate_kwh": .1}]})
        analytics.save_config(self.root, {"tou_periods": []})
        self.assertEqual(analytics.load_config(self.root)["tou_periods"], [])

    def test_settings_endpoint_requires_csrf(self):
        app = server.App(self.root)
        httpd = server.Server(("127.0.0.1", 0), app)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        try:
            url = "http://127.0.0.1:%d/api/settings" % httpd.server_address[1]
            body = json.dumps({"original_range_miles": 310}).encode()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req)
            self.assertEqual(err.exception.code, 403)
            err.exception.close()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "X-CSRF-Token": app.csrf})
            with urllib.request.urlopen(req) as response:
                self.assertEqual(response.status, 200)
            self.assertEqual(analytics.load_config(self.root)["original_range_miles"], 310)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
