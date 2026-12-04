"""ALWAYS-ON RUNNER — watches live prices nonstop on a small cloud server and alerts you instantly.

How the pieces fit:
  · GitHub Actions still own the scans, the dashboard and the track records (every ~10 minutes).
  · This runner sits on an always-on server. Every ~15 seconds it reads LIVE prices straight from
    Alpaca (free IEX feed, real time) for every symbol that matters right now, and Telegrams you the
    moment one of them does something you need to act on:
        - a fresh BUY reaches its planned entry price          ("buy now")
        - a fresh BUY drops through its stop before you got in ("skip it")
        - an open trade hits its first target                  ("sell half, stop to breakeven")
        - an open trade hits its stop                          ("get out")
        - a quick/range trade hits its target                  ("take profit")
  · Every couple of minutes it re-reads the latest published signals and open trades from your
    dashboard site, so new signals are picked up without touching the repo.

Safety: it NEVER places an order and never writes to the repo — it only reads and alerts. Each alert
fires once (remembered in runner_state.json). It keeps itself up to date: every 30 minutes it pulls
the latest code and restarts if anything changed (the server's service manager restarts it).

Run on the server via the systemd service in deploy/. Locally:  python3 runner.py --once
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

import requests

SITE = os.getenv("SITE_URL", "https://shak977.github.io/trading-bot/").rstrip("/")
POLL_SECS = int(os.getenv("RUNNER_POLL_SECS", "15"))
REFRESH_SECS = int(os.getenv("RUNNER_REFRESH_SECS", "120"))
UPDATE_SECS = int(os.getenv("RUNNER_UPDATE_SECS", "1800"))
STATE_PATH = os.getenv("RUNNER_STATE", "runner_state.json")
ENTRY_BAND = (0.01, 0.005)          # alert when price is within 1% below .. 0.5% above the planned entry


def _log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z] {msg}", flush=True)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ state
def load_state(path: str = STATE_PATH) -> dict:
    try:
        with open(path) as f:
            s = json.load(f)
    except Exception:  # noqa: BLE001
        s = {}
    s.setdefault("sent", {})
    return s


def save_state(s: dict, path: str = STATE_PATH) -> None:
    # forget alerts older than 30 days so the file stays small
    cut = time.time() - 30 * 86400
    s["sent"] = {k: v for k, v in s.get("sent", {}).items() if v >= cut}
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, path)


# ------------------------------------------------------------------ what to watch
def fetch_site_json(name: str):
    r = requests.get(f"{SITE}/{name}", params={"t": int(time.time())}, timeout=20)
    r.raise_for_status()
    return r.json()


def build_watch(snap: dict | None, track: list | None, range_track: list | None = None) -> list[dict]:
    """Turn the published snapshot + open trades into a list of things to watch."""
    items: list[dict] = []
    snap = snap or {}
    for s in snap.get("signals") or []:
        p = s.get("plan") or {}
        if s.get("action") == "BUY" and (s.get("direction") or "LONG") == "LONG" and p.get("entry") and p.get("stop"):
            items.append({"kind": "entry", "symbol": s["symbol"], "source": "main", "entry": p["entry"],
                          "stop": p["stop"], "target": p.get("target"), "t1": p.get("t1"),
                          "style": p.get("style") or s.get("trade_style")})
    rb = snap.get("range_book") or {}
    if rb.get("enabled"):
        for s in rb.get("signals") or []:
            p = s.get("plan") or {}
            if p.get("entry") and p.get("stop"):
                items.append({"kind": "entry", "symbol": s["symbol"], "source": "swing range", "entry": p["entry"],
                              "stop": p["stop"], "target": p.get("target"), "t1": None, "style": "range"})
    for book, rows in (("main", track or []), ("swing range", range_track or [])):
        for t in rows:
            if t.get("status") != "open" or (t.get("direction") or "LONG") != "LONG":
                continue
            if book == "swing range" and not rb.get("enabled"):
                continue
            items.append({"kind": "open", "id": t.get("id"), "symbol": t.get("symbol"), "source": book,
                          "entry": t.get("entry"), "stop": t.get("stop"), "target": t.get("target"),
                          "t1": t.get("t1"), "t1_hit": bool(t.get("t1_hit")), "style": t.get("style")})
    return items


# ------------------------------------------------------------------ the rules (pure — unit-tested)
def check(items: list[dict], prices: dict[str, float], sent: dict, today: str) -> list[tuple[str, str, str]]:
    """Return (key, title, body) for every alert that should fire now and hasn't fired before."""
    out = []

    def add(key, title, body):
        if key not in sent and all(k != key for k, _, _ in out):
            out.append((key, title, body))

    for it in items:
        px = prices.get(it.get("symbol"))
        if not px or not it.get("entry") or not it.get("stop"):
            continue
        sym, e, s = it["symbol"], float(it["entry"]), float(it["stop"])
        tag = "" if it.get("source") == "main" else f" [{it['source']}]"
        plan = (f"Entry ${e:,.2f} · stop ${s:,.2f}"
                + (f" · first target ${float(it['t1']):,.2f} (sell half there)" if it.get("t1") else "")
                + (f" · target ${float(it['target']):,.2f}" if it.get("target") else ""))
        if it["kind"] == "entry":
            if px <= s:
                add(f"invalid:{sym}:{today}", f"⚠️ {sym} fell through its stop — skip it{tag}",
                    f"{sym} is at ${px:,.2f}, below the planned stop before you got in. Don't buy it today.")
            elif e * (1 - ENTRY_BAND[0]) <= px <= e * (1 + ENTRY_BAND[1]):
                add(f"entry:{sym}:{today}", f"🟢 {sym} is at its entry — buy zone{tag}",
                    f"{sym} is at ${px:,.2f}. {plan}.")
        else:
            tid = it.get("id") or f"{sym}:{e}"
            eff_stop = e if it.get("t1_hit") else s
            if px <= eff_stop:
                why = "breakeven stop (half already booked)" if it.get("t1_hit") else "stop"
                add(f"stop:{tid}", f"🔴 {sym} hit its {why} — get out{tag}",
                    f"{sym} is at ${px:,.2f}, at or below the {why} ${eff_stop:,.2f}. Close the position.")
            elif it.get("t1") and not it.get("t1_hit") and px >= float(it["t1"]):
                add(f"t1:{tid}", f"💰 {sym} hit its first target — sell half{tag}",
                    f"{sym} is at ${px:,.2f}, past the first target ${float(it['t1']):,.2f}. Sell HALF, and move the "
                    f"stop on the rest to your entry (${e:,.2f}) so it can't turn into a loss. Let the rest run.")
            elif it.get("target") and px >= float(it["target"]):
                if it.get("style") in ("quick", "range"):
                    add(f"target:{tid}", f"✅ {sym} hit its target — take profit{tag}",
                        f"{sym} is at ${px:,.2f}, at the target ${float(it['target']):,.2f}. Sell.")
                else:
                    add(f"target:{tid}", f"📈 {sym} passed its target — keep trailing{tag}",
                        f"{sym} is at ${px:,.2f}, past the target ${float(it['target']):,.2f}. Swing plan: don't sell "
                        "yet — tighten the stop behind the price and let it run.")
    return out


# ------------------------------------------------------------------ data + market clock
def latest_prices(symbols: list[str], cfg) -> dict[str, float]:
    """Real-time last trade per symbol from Alpaca's free IEX feed — one request for all symbols."""
    if not symbols:
        return {}
    from alpaca.data.enums import DataFeed
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockLatestTradeRequest
    client = StockHistoricalDataClient(cfg.api_key, cfg.secret_key)
    out = {}
    for i in range(0, len(symbols), 200):
        res = client.get_stock_latest_trade(StockLatestTradeRequest(symbol_or_symbols=symbols[i:i + 200],
                                                                    feed=DataFeed.IEX))
        for sym, tr in (res or {}).items():
            try:
                out[sym] = float(tr.price)
            except Exception:  # noqa: BLE001
                continue
    return out


def market_is_open(cfg) -> bool:
    try:
        from alpaca.trading.client import TradingClient
        return bool(TradingClient(cfg.api_key, cfg.secret_key, paper=True).get_clock().is_open)
    except Exception:  # noqa: BLE001
        now = datetime.now(timezone.utc)
        mins = now.hour * 60 + now.minute
        return now.weekday() < 5 and 13 * 60 + 30 <= mins < 20 * 60


def send(title: str, body: str) -> bool:
    try:
        import notify
        return notify._deliver(notify._channels(), title, body + f"\n\n{SITE}/")
    except Exception:  # noqa: BLE001
        return False


def self_update() -> bool:
    """git pull; True if the code changed (caller exits so the service restarts on the new code)."""
    try:
        before = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30).stdout.strip()
        subprocess.run(["git", "pull", "--ff-only", "-q"], capture_output=True, text=True, timeout=120)
        after = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30).stdout.strip()
        if before and after and before != after:
            changed = subprocess.run(["git", "diff", "--name-only", before, after],
                                     capture_output=True, text=True, timeout=30).stdout.split()
            if "requirements.txt" in changed:
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], timeout=600)
            code = [f for f in changed if f.endswith(".py") or f == "requirements.txt"]
            return bool(code)
    except Exception:  # noqa: BLE001
        pass
    return False


# ------------------------------------------------------------------ main loop
def main(once: bool = False) -> None:
    from config import CONFIG
    state = load_state()
    items, last_refresh, last_update = [], 0.0, time.time()
    _log(f"runner starting — site {SITE}, poll {POLL_SECS}s")
    while True:
        now = time.time()
        if now - last_refresh >= REFRESH_SECS or not items:
            try:
                snap = fetch_site_json("signals.json")
                track = fetch_site_json("track_record.json")
                try:
                    rtrack = fetch_site_json("track_record_range.json")
                except Exception:  # noqa: BLE001
                    rtrack = []
                items = build_watch(snap, track, rtrack)
                last_refresh = now
                _log(f"watching {len(items)} items across {len({i['symbol'] for i in items})} symbols")
            except Exception as e:  # noqa: BLE001
                _log(f"refresh failed: {type(e).__name__}: {e}")
        if market_is_open(CONFIG):
            today = _today()
            if f"hello:{today}" not in state["sent"]:
                n_e = sum(1 for i in items if i["kind"] == "entry")
                n_o = sum(1 for i in items if i["kind"] == "open")
                if send("🟢 Runner live", f"Market open. Watching {n_e} buy setups and {n_o} open trades in real time."):
                    state["sent"][f"hello:{today}"] = now
                    save_state(state)
            try:
                syms = sorted({i["symbol"] for i in items if i.get("symbol")})
                prices = latest_prices(syms, CONFIG)
                for key, title, body in check(items, prices, state["sent"], today):
                    if send(title, body):
                        state["sent"][key] = time.time()
                        _log(f"alert: {title}")
                save_state(state)
            except Exception as e:  # noqa: BLE001
                _log(f"price check failed: {type(e).__name__}: {e}")
        if once:
            return
        if now - last_update >= UPDATE_SECS:
            last_update = now
            if self_update():
                _log("new code pulled — restarting")
                sys.exit(0)
        time.sleep(POLL_SECS)


if __name__ == "__main__":
    main(once="--once" in sys.argv)
