#!/usr/bin/env python3
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

import analytics
import demo_data
import server
import tesla_snapshot as ts


class StatsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_demo_is_labeled_and_rich(self):
        demo_data.build(self.root, now=1_800_000_000)
        data = analytics.collect(self.root, now=1_800_000_000, demo=True)
        self.assertTrue(data["demo"])
        self.assertEqual(data["car"], "Example car")
        self.assertGreaterEqual(len(data["history"]), 30)
        self.assertIsNotNone(data["health"]["health_pct"])
        self.assertEqual(data["leaks"]["rl"]["status"], "watch")
        self.assertTrue(data["software"])
        self.assertTrue(data["weekly"]["notes"])
        self.assertTrue(data["fsd"])
        self.assertFalse(data["can_refresh"])

    def test_export_import_roundtrip_without_tokens(self):
        demo_data.build(self.root, now=1_800_000_000)
        src = sqlite3.connect(str(self.root / "demo" / "demo.sqlite3"))
        src.row_factory = sqlite3.Row
        export = self.root / "export.json"
        n = ts.export_snapshots(src, export)
        src.close()
        self.assertGreater(n, 10)
        text = export.read_text()
        self.assertNotIn("refresh_token", text)
        self.assertNotIn("access_token", text)
        dest = ts.Tracker(self.root / "dest", env={})
        with dest.locked():
            added, skipped = ts.import_snapshots(dest.db, export)
            again, skipped2 = ts.import_snapshots(dest.db, export)
        self.assertEqual(added, n)
        self.assertEqual(again, 0)
        self.assertEqual(skipped2, n)

    def test_location_stripped_on_export(self):
        demo_data.build(self.root, now=1_800_000_000)
        con = sqlite3.connect(str(self.root / "demo" / "demo.sqlite3"))
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT id, data_json FROM snapshots LIMIT 1").fetchone()
        data = json.loads(row["data_json"])
        data["drive_state"] = {"latitude": 1.23, "longitude": 4.56}
        con.execute("UPDATE snapshots SET data_json=? WHERE id=?", (json.dumps(data), row["id"]))
        con.commit()
        out = self.root / "export.json"
        ts.export_snapshots(con, out)
        con.close()
        text = out.read_text()
        self.assertNotIn("latitude", text)
        self.assertNotIn("longitude", text)

    def test_never_wake(self):
        t = ts.Tracker(self.root, env={})
        with self.assertRaises(ts.TeslaError):
            t.raw_api("wake_up", "EXAMPLECAR0000001", "token", wake_allowed=True)
        with self.assertRaises(ts.TeslaError):
            t.live("EXAMPLECAR0000001", wake=True)

    def test_region_eu(self):
        (self.root / "config.json").write_text(json.dumps({"region": "EU"}))
        t = ts.Tracker(self.root, env={})
        t.load_config()
        self.assertEqual(t.api_base, ts.REGIONS["EU"])

    def test_dashboard_mode_blocks_refresh(self):
        (self.root / "config.json").write_text(json.dumps({"mode": "dashboard"}))
        app = server.App(self.root)
        with self.assertRaises(server.UserError):
            app.refresh()

    def test_units_and_timezone_defaults(self):
        cfg = analytics.load_config(self.root)
        self.assertEqual(cfg["timezone"], "UTC")
        self.assertEqual(cfg["distance_unit"], "mi")
        self.assertEqual(cfg["car_name"], "My car")

    def test_reminders(self):
        cfg = analytics.load_config(self.root)
        cfg["tire_rotation_last_odometer"] = 1000
        cfg["tire_rotation_interval_miles"] = 500
        items = analytics.reminders(cfg, 1600)
        rot = [i for i in items if i["key"] == "tire_rotation"][0]
        self.assertEqual(rot["status"], "due")

    def test_server_demo_page(self):
        demo_data.build(self.root, now=1_800_000_000)
        app = server.App(self.root, demo=True)
        httpd = server.Server(("127.0.0.1", 0), app)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            port = httpd.server_address[1]
            with urllib.request.urlopen("http://127.0.0.1:%d/api/data" % port) as r:
                data = json.loads(r.read().decode())
            self.assertTrue(data["demo"])
            html = server.standalone(self.root, demo=True)
            self.assertIn("Example data", html)
            self.assertIn("embedded-data", html)
            self.assertNotIn('src="/dashboard.js"', html)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_release_has_no_personal_strings(self):
        banned = ["Tes"+"sa", "Den"+"zil", "vznn"+"vmphtk", "iCl"+"oud", "America/"+"New_York", "Connect this "+"Mac"]
        for path in ROOT.rglob("*"):
            if ".git" in path.relative_to(ROOT).parts:
                continue
            if not path.is_file() or path.suffix in {".png", ".sqlite3", ".pyc"}:
                continue
            if path.name == "test_stats.py" or "demo" in path.parts or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for word in banned:
                self.assertNotIn(word, text, str(path))


    def test_charging_costs_software_updates_and_csv_escape(self):
        demo_data.build(self.root, now=1798600000.0)
        d = analytics.collect(self.root, now=1798600000.0, demo=True)
        self.assertGreater(d["charging"]["session_count"], 0)
        self.assertIsNotNone(d["charging"]["spend"]["total_cost"])
        self.assertIsNotNone(d["charging"]["gas_savings"])
        self.assertIsNotNone(d["software_updates"]["pending"])
        self.assertEqual(d["software_updates"]["pending"]["status"], "downloading")
        self.assertIsNotNone(d["software_updates"]["avg_days_between_updates"])
        self.assertIsNotNone(d["driving"]["projected_annual_miles"])
        # Default non-demo config leaves electricity rate blank
        self.assertIsNone(analytics.DEFAULTS["electricity_rate_kwh"])
        # CSV formula-injection guard in dashboard.js
        js_txt = (ROOT / "dashboard" / "dashboard.js").read_text(encoding="utf-8")
        self.assertIn("/^[=+\\-@\\t\\r]/", js_txt)

if __name__ == "__main__":
    unittest.main()
