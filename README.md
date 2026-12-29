# My Tesla Stats

A free, read-only dashboard for your Tesla. It saves battery, range, tire pressure, mileage, charging, alerts, and service history, and shows them on a local dashboard.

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
