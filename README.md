# My Tesla Stats

A free, read-only dashboard for your Tesla. It saves battery, range, tire pressure, mileage, charging sessions and estimated electricity costs, software update status and version history, security/climate state, maintenance reminders, alerts, and service history, and shows them on a local dashboard.

Nothing here includes anyone's account, keys, or vehicle data. You create your own Tesla developer app.

## Preview with example data

```bash
python3 server.py demo --open
```

The demo is labeled **Example data**. It does not contact Tesla.

## Two ways to run it

1. **One computer.** The collector and dashboard run together. Set `"mode": "both"` in `config.json`. The dashboard can refresh using the authorization stored on that computer.
2. **Collector elsewhere.** The collector runs on the bot's computer and writes `data/export.json`. The dashboard on your computer uses `"mode": "dashboard"` and imports that file. Only the collector computer stores tokens.

Copy `config.example.json` to `config.json` and set your car name, units, time zone, region (`NA` or `EU`), and public-key domain.

## Launch

- macOS: double-click `start.command`
- Linux: run `./start.sh`
- Windows: double-click `start.bat`

The dashboard listens only on `127.0.0.1`, port 8767 by default.

Offline copy: `python3 server.py export` writes `MyTeslaStats.html`.

## Collector

```bash
python3 tesla_snapshot.py configure
python3 tesla_snapshot.py register
python3 tesla_snapshot.py auth-url
python3 tesla_snapshot.py exchange
python3 tesla_snapshot.py snapshot --require-odometer --alerts --service
python3 tesla_snapshot.py export
python3 tesla_snapshot.py import data/export.json
```

The client secret can be the environment variable `TESLA_CLIENT_SECRET`. Refresh tokens rotate and are single-use, so only one collector copy should run.

Reads prefer cached data. A live read is used for a missing odometer only when the car is online. The car is never woken, and no commands are sent. Location is discarded. Paid calls stop before $8 in a month.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Electricity rates & software updates

- Set your local electricity rate ($/kWh), optional off-peak time-of-use rate and hours, AC charging loss adjustment (%), and optional gas price in the dashboard settings. All rates are blank by default.
- Charging sessions and costs are estimated from saved snapshots. Multiple charges between daily readings cannot all be separated.
- Software updates show your installed version, any pending download/install progress reported by the car, and your version history. Tesla's API does not expose rollout queue position or arrival dates.

## Battery health and FSD log

- Battery health is estimated from full rated range (rated range divided by battery fraction). Enter the original 100% range in the dashboard, or clear it to compare with the highest observed full range. Repeated cached readings count once. The annualized trend needs at least three distinct readings spanning 14 days or more.
- The manual FSD log shows lifetime and interval percentages, tags entries with the vehicle software version, accepts an optional note of up to 160 characters, and prefills total distance with the odometer. Adjust that value to match the car's stats screen. The dashboard displays FSD distances in the selected unit; CSV exports store miles and include software versions and notes.
- Tire recommendations and tire reading times are retained when a cached reading omits them. The dashboard warns about possible sync conflict copies without reading or deleting them.
- Tap or hover charts to see values. The dashboard follows the device's light or dark mode, including offline exports.

## Multiple time-of-use periods

Add optional periods to `tou_periods` in `config.json`, or use the editor under Maintenance. The default list is empty. The first matching period applies. Days are Monday = 0 through Sunday = 6; months are 1–12. Start hours are inclusive and end hours exclusive; a start later than the end crosses midnight. Optional `months` and `days` default to every month and day.

~~~json
"tou_periods": [
  {"name": "Night", "start_hour": 0, "end_hour": 6, "rate_kwh": 0.12},
  {"name": "Evening", "start_hour": 16, "end_hour": 21, "days": [0, 1, 2, 3, 4], "rate_kwh": 0.30},
  {"name": "Other times", "start_hour": 0, "end_hour": 24, "rate_kwh": 0.20}
]
~~~

Use separate periods with different months for seasonal prices. Optional `"exclude_holidays": true` excludes New Year's Day, Memorial Day, Independence Day, Labor Day, Thanksgiving, and Christmas. Home charging with a scheduled start uses that scheduled time rather than the later snapshot time. Unmatched periods fall back to the standard and optional off-peak rates.
