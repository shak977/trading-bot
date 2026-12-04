"""SWING SCANNER — find stocks that genuinely swing up and down in a range, and trade the bounces.

The engine's main strategies buy TRENDS. This is a different trade: stocks that oscillate — clean,
repeated up-and-down moves inside a range with little net drift. Buy near the bottom of the range
as it turns up, take profit near the top, cut it if the range breaks.

The idea only works if swinging is PERSISTENT — a stock that swung cleanly over the last six months
keeps doing it. That is exactly what the walk-forward study here tests (scores use only past bars).
The engine's existing dip-buy strategy loses money because it buys dips in EVERY stock; this buys
them only in stocks that have proven they bounce.

Swing score (0-100), on the last 120 bars:
  · legs      — how many completed up/down swings (zigzag with a volatility-scaled threshold)
  · amplitude — how big the swings are (worth trading: >= ~6%)
  · chop      — 1 − efficiency ratio: lots of back-and-forth, little net drift
Range buy (bar t, data up to t only):
  · price in the bottom 25% of its 40-bar range, range wide enough to trade
  · closes up on the day (turning) and back above the prior range low (range not broken)
  · stop  = range low − 0.5 × ATR;  target = 70% of the way up the range;  reward >= risk
  · out after 20 trading days if neither is hit

Deep universe: every active, tradable US-listed stock on Alpaca (batch-fetched), filtered to price
>= $8 and real liquidity. Needs Alpaca keys — runs in the nightly GitHub workflow. Never trades.

    python3 swing_scanner.py --study     # walk-forward test on real prices -> range_study.json
    python3 swing_scanner.py --scan      # today's candidates           -> range_candidates.json
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys

import numpy as np
import pandas as pd

STUDY_PATH = "range_study.json"
CANDIDATES_PATH = "range_candidates.json"
TRACK_PATH = "track_record_range.json"

WINDOW = 120          # bars used to judge "does it swing?"
RANGE_BARS = 40       # bars that define the current trading range
HOLD = 20             # trading days before a stale trade is closed
TOP_SCORE = 70        # "proven swinger" threshold — fixed BEFORE testing, not tuned on results

_LEV = re.compile(r"\b(2x|3x|ultra|leveraged|inverse|bull|bear|daily|-1x)\b", re.I)


# ------------------------------------------------------------------ swing measurement
def _atr(df, n=14):
    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def zigzag_legs(close: np.ndarray, th_pct: float) -> list[float]:
    """Completed swing legs (signed % moves between turning points). A turn is confirmed once price
    reverses th_pct from the running extreme. The final, still-forming leg is not counted."""
    if len(close) < 3:
        return []
    legs, direction = [], 0
    ext = piv = float(close[0])
    for px in close[1:]:
        px = float(px)
        if direction >= 0:
            if px > ext:
                ext = px
            elif ext > 0 and (ext - px) / ext * 100 >= th_pct:
                if direction == 1:
                    legs.append((ext - piv) / piv * 100)
                piv, ext, direction = ext, px, -1
                continue
            if direction == 0 and piv > 0 and (px - piv) / piv * 100 >= th_pct:
                direction = 1
        if direction == -1:
            if px < ext:
                ext = px
            elif ext > 0 and (px - ext) / ext * 100 >= th_pct:
                legs.append((ext - piv) / piv * 100)
                piv, ext, direction = ext, px, 1
    return legs


def swing_metrics(df: pd.DataFrame) -> dict | None:
    """Score how cleanly a stock swings over the given window (pass only past bars)."""
    if df is None or len(df) < 60:
        return None
    c = df["close"].to_numpy(dtype=float)
    atr = _atr(df).to_numpy(dtype=float)
    atr_pct = np.nanmedian(atr / c * 100)
    if not np.isfinite(atr_pct) or atr_pct <= 0:
        return None
    th = float(np.clip(2.5 * atr_pct, 4.0, 15.0))
    legs = zigzag_legs(c, th)
    n_legs = len(legs)
    amp = float(np.mean(np.abs(legs))) if legs else 0.0
    path = float(np.sum(np.abs(np.diff(c))))
    er = abs(c[-1] - c[0]) / path if path > 0 else 1.0
    trips = round_trips(c)
    rng_pct = (c.max() - c.min()) / c.min() * 100 if c.min() > 0 else 0.0
    contain = amp / rng_pct if rng_pct > 0 else 0.0
    # Round trips (bottom quarter of the range -> top quarter -> back) carry the most weight: on
    # simulated data they separated real swingers (6-10 per 120 bars) from random wanderers (1-2,
    # 90th pct 3) and trends (1). Choppiness alone could NOT — a random walk scored 78 on it.
    score = (45 * float(np.clip((trips - 2) / 5.0, 0, 1))
             + 25 * float(np.clip((amp - 4.0) / 10.0, 0, 1))
             + 15 * float(np.clip((contain - 0.4) / 0.4, 0, 1))
             + 15 * (1 - min(er * 3.0, 1.0)))
    return {"score": round(float(score), 1), "round_trips": int(trips), "legs": n_legs,
            "avg_swing_pct": round(amp, 1), "containment": round(float(contain), 2),
            "efficiency": round(float(er), 3), "threshold_pct": round(th, 1)}


def round_trips(c: np.ndarray, lo_q: float = 0.25, hi_q: float = 0.75) -> int:
    """How many times price travelled between the bottom and top quarter of the window's range."""
    lo, hi = float(np.min(c)), float(np.max(c))
    if hi <= lo:
        return 0
    state, alts = None, 0
    for v in (c - lo) / (hi - lo):
        s = "lo" if v <= lo_q else ("hi" if v >= hi_q else None)
        if s and s != state:
            if state is not None:
                alts += 1
            state = s
    return alts


def range_signal(df: pd.DataFrame, t: int, atr: np.ndarray | None = None) -> dict | None:
    """Range-buy check at bar t using bars <= t. Returns the plan or None."""
    if t < RANGE_BARS + 1:
        return None
    lo_s, hi_s, c = df["low"].to_numpy(float), df["high"].to_numpy(float), df["close"].to_numpy(float)
    win_lo = lo_s[t - RANGE_BARS + 1: t + 1]
    win_hi = hi_s[t - RANGE_BARS + 1: t + 1]
    lo, hi = float(win_lo.min()), float(win_hi.max())
    if lo <= 0 or hi <= lo:
        return None
    width = (hi - lo) / lo * 100
    if width < 6.0:
        return None
    pos = (c[t] - lo) / (hi - lo)
    prior_lo = float(lo_s[t - RANGE_BARS + 1: t].min())
    if not (pos <= 0.25 and c[t] > c[t - 1] and c[t] >= prior_lo):
        return None
    a = float(atr[t]) if atr is not None else float(_atr(df).iloc[t])
    if not np.isfinite(a) or a <= 0:
        return None
    entry = float(c[t])
    stop = min(lo, float(lo_s[t])) - 0.5 * a
    target = lo + 0.7 * (hi - lo)
    if entry <= stop or target - entry < (entry - stop):
        return None
    return {"entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "range_low": round(lo, 2), "range_high": round(hi, 2), "range_pct": round(width, 1),
            "position_in_range": round(float(pos), 2),
            "rr": round((target - entry) / (entry - stop), 2)}


def _simulate(df, t, plan, hold=HOLD):
    lo_s, hi_s, c = df["low"].to_numpy(float), df["high"].to_numpy(float), df["close"].to_numpy(float)
    n = len(df)
    for j in range(t + 1, min(n, t + 1 + hold)):
        if lo_s[j] <= plan["stop"]:
            return (plan["stop"] / plan["entry"] - 1) * 100, j - t, j
        if hi_s[j] >= plan["target"]:
            return (plan["target"] / plan["entry"] - 1) * 100, j - t, j
    if t + hold < n:
        return (c[t + hold] / plan["entry"] - 1) * 100, hold, t + hold
    return None


# ------------------------------------------------------------------ data
def deep_universe(cfg, limit: int = 9000) -> list[str]:
    """Every active, tradable US-listed stock on Alpaca (minus leveraged/inverse products)."""
    try:
        from alpaca.trading.client import TradingClient
        from alpaca.trading.enums import AssetClass, AssetStatus
        from alpaca.trading.requests import GetAssetsRequest
        tc = TradingClient(cfg.api_key, cfg.secret_key, paper=True)
        assets = tc.get_all_assets(GetAssetsRequest(status=AssetStatus.ACTIVE, asset_class=AssetClass.US_EQUITY))
        ok_ex = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS"}
        syms = [a.symbol for a in assets
                if getattr(a, "tradable", False) and str(getattr(a, "exchange", "")).split(".")[-1] in ok_ex
                and a.symbol.isalpha() and len(a.symbol) <= 5 and not _LEV.search(getattr(a, "name", "") or "")]
        return sorted(set(syms))[:limit]
    except Exception as e:  # noqa: BLE001
        print(f"[swing] asset list unavailable ({type(e).__name__}) — falling back to the built-in universe")
        import scanner
        return list(dict.fromkeys(scanner.CORE_WATCHLIST + scanner.WIDE_POOL + scanner.GROWTH_POOL))


def fetch_daily(symbols: list[str], cfg, days: int = 800) -> dict[str, pd.DataFrame]:
    """Batch-fetch daily bars (IEX feed, split-adjusted) for many symbols at once."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from data import sanitize_bars
    client = StockHistoricalDataClient(cfg.api_key, cfg.secret_key)
    start = (pd.Timestamp.utcnow() - pd.Timedelta(days=days)).to_pydatetime()
    end = (pd.Timestamp.utcnow() - pd.Timedelta(minutes=16)).to_pydatetime()
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), 200):
        chunk = symbols[i:i + 200]
        req = StockBarsRequest(symbol_or_symbols=chunk, timeframe=TimeFrame.Day, start=start, end=end,
                               feed=DataFeed.IEX, adjustment=Adjustment.SPLIT)
        df = None
        for _ in range(2):
            try:
                df = client.get_stock_bars(req).df
                break
            except Exception:  # noqa: BLE001
                import time
                time.sleep(1.5)
        if df is None or df.empty:
            continue
        for sym, g in df.groupby(level="symbol"):
            g = g.droplevel("symbol")[["open", "high", "low", "close", "volume"]]
            if getattr(g.index, "tz", None) is not None:
                g.index = g.index.tz_localize(None)
            try:
                g, _ = sanitize_bars(g)
            except Exception:  # noqa: BLE001
                pass
            out[sym] = g
    return out


def liquid(frames: dict, min_bars: int = 260, min_price: float = 8.0, min_iex_dollar_vol: float = 1.5e6) -> dict:
    """Keep names with enough history, a sensible price and real liquidity. (IEX volume is only a
    few % of the consolidated tape, so $1.5M/day on IEX ≈ tens of $M/day overall.)"""
    keep = {}
    for s, df in frames.items():
        if df is None or len(df) < min_bars:
            continue
        tail = df.tail(60)
        if float(tail["close"].iloc[-1]) < min_price:
            continue
        if float((tail["close"] * tail["volume"]).median()) < min_iex_dollar_vol:
            continue
        keep[s] = df
    return keep


# ------------------------------------------------------------------ study
def _stats(rs):
    if not rs:
        return {"n": 0}
    r = [x["ret"] for x in rs]
    w = [x for x in r if x > 0]
    l = [x for x in r if x <= 0]
    return {"n": len(r), "win_rate": round(100 * len(w) / len(r), 1), "expectancy": round(st.mean(r), 2),
            "avg_win": round(st.mean(w), 2) if w else 0.0, "avg_loss": round(st.mean(l), 2) if l else 0.0,
            "avg_days": round(st.mean(x["days"] for x in rs), 1)}


def study(frames: dict, spy: pd.DataFrame | None = None) -> dict:
    """Walk forward through every stock: when the range-buy rule fires at bar t, score the stock on
    the PRIOR 120 bars only, then grade the trade on the bars after t. One position per stock at a
    time. Compare proven swingers (score >= TOP_SCORE, fixed in advance) with everything else."""
    spy_up = None
    if spy is not None and len(spy) > 60:
        su = spy["close"] > spy["close"].rolling(50).mean()
        spy_up = dict(zip(su.index.normalize(), su.to_numpy()))
    trades = []
    for sym, df in frames.items():
        atr = _atr(df).to_numpy(float)
        n, t, busy_until = len(df), WINDOW + RANGE_BARS, -1
        while t < n - 2:
            if t <= busy_until:
                t += 1
                continue
            plan = range_signal(df, t, atr)
            if plan:
                m = swing_metrics(df.iloc[t - WINDOW + 1: t + 1])
                res = _simulate(df, t, plan)
                if m and res:
                    ret, days, j = res
                    d = df.index[t]
                    mkt = spy_up.get(pd.Timestamp(d).normalize()) if spy_up else None
                    trades.append({"symbol": sym, "date": str(d.date()), "score": m["score"], "ret": ret,
                                   "days": days, "rr": plan["rr"],
                                   "market": (None if mkt is None else ("up" if bool(mkt) else "weak"))})
                    busy_until = j
            t += 1
    trades.sort(key=lambda x: x["date"])
    cohorts = {"proven swingers (score >= %d)" % TOP_SCORE: [x for x in trades if x["score"] >= TOP_SCORE],
               "decent (55-70)": [x for x in trades if 55 <= x["score"] < TOP_SCORE],
               "weak swingers (40-55)": [x for x in trades if 40 <= x["score"] < 55],
               "not swingers (< 40)": [x for x in trades if x["score"] < 40]}
    top = cohorts["proven swingers (score >= %d)" % TOP_SCORE]
    half = len(top) // 2
    out = {
        "n_symbols": len(frames), "n_trades": len(trades),
        "cohorts": {k: _stats(v) for k, v in cohorts.items()},
        "top_by_market": {"up": _stats([x for x in top if x["market"] == "up"]),
                          "weak": _stats([x for x in top if x["market"] == "weak"])},
        "top_by_time": {"first_half": _stats(top[:half]), "second_half": _stats(top[half:])},
        "all": _stats(trades),
    }
    ts, ws = _stats(top), _stats(cohorts["not swingers (< 40)"])
    checks = {
        "enough trades (>= 100)": ts.get("n", 0) >= 100,
        "makes money (> +0.3%/trade)": (ts.get("expectancy") or -9) > 0.3,
        "wins >= 55%": (ts.get("win_rate") or 0) >= 55,
        "profitable in good AND weak markets": all((out["top_by_market"][k].get("expectancy") or -9) > 0
                                                  for k in ("up", "weak")),
        "profitable in both halves of the period": all((out["top_by_time"][k].get("expectancy") or -9) > 0
                                                      for k in ("first_half", "second_half")),
        "beats non-swingers": (ts.get("expectancy") or -9) > (ws.get("expectancy") or -9),
    }
    out["checks"] = {k: bool(v) for k, v in checks.items()}   # numpy bools are not JSON-serialisable
    out["pass"] = bool(all(checks.values()))
    return out


def report(o: dict) -> str:
    L = [f"SWING-RANGE STUDY — walk-forward on real prices · {o['n_symbols']} stocks · {o['n_trades']} trades",
         "=" * 100, f"{'cohort':34} {'n':>6} {'win%':>7} {'exp%':>7} {'avgWin':>7} {'avgLoss':>8} {'days':>5}"]
    for k, s in o["cohorts"].items():
        if s.get("n"):
            L.append(f"{k:34} {s['n']:6} {s['win_rate']:7.1f} {s['expectancy']:+7.2f} {s['avg_win']:+7.2f} "
                     f"{s['avg_loss']:+8.2f} {s['avg_days']:5.1f}")
    for grp in ("top_by_market", "top_by_time"):
        for k, s in o[grp].items():
            if s.get("n"):
                L.append(f"  proven swingers · {k:22} n={s['n']:5} win {s['win_rate']:5.1f}%  exp {s['expectancy']:+.2f}%")
    L += ["", "Checks:"] + [f"  {'PASS' if v else 'fail'}  {k}" for k, v in o["checks"].items()]
    L.append(f"\nVERDICT: {'PASS — switch the swing-range book on' if o['pass'] else 'NOT PROVEN — keep it off'}")
    L.append("Costs/slippage not modelled. Swing score uses only bars BEFORE each trade (no look-ahead).")
    return "\n".join(L)


# ------------------------------------------------------------------ live scan
def scan(frames: dict, max_n: int = 40) -> list[dict]:
    """Today's proven swingers: those firing the range-buy now ("BUY ZONE") or sitting in the lower
    part of their range ("near")."""
    out = []
    for sym, df in frames.items():
        m = swing_metrics(df.tail(WINDOW))
        if not m or m["score"] < TOP_SCORE:
            continue
        t = len(df) - 1
        plan = range_signal(df, t)
        lo = float(df["low"].tail(RANGE_BARS).min())
        hi = float(df["high"].tail(RANGE_BARS).max())
        pos = (float(df["close"].iloc[-1]) - lo) / (hi - lo) if hi > lo else None
        if plan:
            out.append({"symbol": sym, "status": "BUY ZONE", **m, "plan": plan})
        elif pos is not None and pos <= 0.40:
            out.append({"symbol": sym, "status": "near", **m, "position_in_range": round(pos, 2),
                        "range_low": round(lo, 2), "range_high": round(hi, 2),
                        "close": round(float(df["close"].iloc[-1]), 2)})
    out.sort(key=lambda x: (x["status"] != "BUY ZONE", -x["score"]))
    return out[:max_n]


def _jsonable(o):
    """numpy scalars -> plain Python, so a stray numpy value can never truncate a results file again."""
    return o.item() if hasattr(o, "item") else str(o)


def _now():
    return pd.Timestamp.utcnow().strftime("%Y-%m-%d %H:%M GMT")


if __name__ == "__main__":
    from config import CONFIG
    syms = deep_universe(CONFIG)
    print(f"[swing] universe: {len(syms)} symbols — fetching daily bars...")
    frames = liquid(fetch_daily(syms, CONFIG))
    print(f"[swing] {len(frames)} liquid stocks with enough history")
    if "--study" in sys.argv:
        spy = fetch_daily(["SPY"], CONFIG).get("SPY")
        res = study(frames, spy)
        res["generated"] = _now()
        print(report(res))
        json.dump(res, open(STUDY_PATH, "w"), indent=1, default=_jsonable)
    if "--scan" in sys.argv:
        c = scan(frames)
        json.dump({"generated": _now(), "candidates": c}, open(CANDIDATES_PATH, "w"), indent=1, default=_jsonable)
        print(f"[swing] {sum(1 for x in c if x['status'] == 'BUY ZONE')} in the buy zone, "
              f"{sum(1 for x in c if x['status'] == 'near')} near it")
