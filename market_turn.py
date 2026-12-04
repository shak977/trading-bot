"""MARKET-TURN WARNING — step aside when the market starts rolling over, BEFORE the losses pile up.

Why: the engine's best setups (calm + building momentum + close target) won 77-78% in Jun/Jul 2026
and 35% in August, when the market turned. Its defences were late: the results brake needs trades to
CLOSE first (~10 days), and the O'Neil timing gate needs a run of distribution days. By the time the
timing gate fired (3 Sep) the August entries were already lost.

This reads the market itself, every scan, from five warning signs. The thresholds were FIXED BEFORE
TESTING (not tuned to the results), so the test below is an honest one:

  1. breadth collapse   — share of a 60-stock basket above its 20-day average fell >= 20 points in
                          5 days, or is below 35%
  2. index downtrend    — SPY closes below its 10-day EMA, and that EMA is lower than 5 days ago
  3. index pullback     — SPY is >= 3% below its 20-day high
  4. volatility jump    — SPY's 5-day volatility is >= 1.6x its 60-day volatility
  5. new-lows surge     — >= 15% of the basket closed at a 20-day low

  0-1 signs = CLEAR · 2 = CAUTION (fewer new buys) · 3+ = DANGER (no new buys)

Live, it runs on every scan (every ~10 minutes in market hours) using today's still-forming bar, so it
reacts within the day. Whether it is allowed to hold back buys is decided by the real-price study.

    python3 market_turn.py --study    # test on real history -> market_turn_study.json
    python3 market_turn.py            # today's reading
"""
from __future__ import annotations

import json
import statistics as st
import sys

import numpy as np
import pandas as pd

STUDY_PATH = "market_turn_study.json"
SIGNS = ("breadth collapse", "index downtrend", "index pullback", "volatility jump", "new-lows surge")


def basket(n: int = 60) -> list[str]:
    import scanner
    return [s for s in scanner.CORE_WATCHLIST if s not in ("SPY", "QQQ", "DIA", "IWM")][:n]


def compute(spy: pd.DataFrame, frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Warning signs for every day, each using only data up to that day's close."""
    def _norm(df):
        df = df.copy()
        if getattr(df.index, "tz", None) is not None:
            df.index = df.index.tz_localize(None)
        df.index = df.index.normalize()
        return df[~df.index.duplicated(keep="last")]
    spy = _norm(spy)
    idx = spy.index
    closes = pd.DataFrame({s: _norm(df)["close"] for s, df in frames.items() if df is not None and len(df)})
    closes = closes.reindex(idx).ffill(limit=3)
    above = (closes > closes.rolling(20).mean()).where(closes.notna())
    breadth = above.mean(axis=1) * 100
    at_low = (closes <= closes.rolling(20).min()).where(closes.notna())
    new_lows = at_low.mean(axis=1) * 100
    c = spy["close"]
    ema10 = c.ewm(span=10, adjust=False).mean()
    r = c.pct_change()
    vol_ratio = r.rolling(5).std() / r.rolling(60).std()
    s1 = ((breadth.shift(5) - breadth) >= 20) | (breadth < 35)
    s2 = (c < ema10) & (ema10 < ema10.shift(5))
    s3 = (c / c.rolling(20).max() - 1) <= -0.03
    s4 = vol_ratio >= 1.6
    s5 = new_lows >= 15
    out = pd.DataFrame({"breadth": breadth.round(1), "new_lows": new_lows.round(1),
                        "spy_off_high": ((c / c.rolling(20).max() - 1) * 100).round(2),
                        "vol_ratio": vol_ratio.round(2),
                        SIGNS[0]: s1, SIGNS[1]: s2, SIGNS[2]: s3, SIGNS[3]: s4, SIGNS[4]: s5})
    out["level"] = out[list(SIGNS)].sum(axis=1).astype(int)
    out = out.iloc[60:]                       # need the 60-day volatility window
    out["state"] = np.where(out["level"] >= 3, "DANGER", np.where(out["level"] == 2, "CAUTION", "CLEAR"))
    return out


def reading(spy, frames) -> dict | None:
    """Latest reading (today's forming bar during market hours)."""
    try:
        df = compute(spy, frames)
    except Exception:  # noqa: BLE001
        return None
    if df.empty:
        return None
    last = df.iloc[-1]
    return {"date": str(df.index[-1].date()), "state": str(last["state"]), "level": int(last["level"]),
            "signs": {k: bool(last[k]) for k in SIGNS},
            "breadth": float(last["breadth"]), "new_lows": float(last["new_lows"]),
            "spy_off_high": float(last["spy_off_high"]),
            "vol_ratio": (None if pd.isna(last["vol_ratio"]) else float(last["vol_ratio"]))}


def live(cfg) -> dict | None:
    """Fetch SPY + the basket in ONE batch request and read the market now."""
    try:
        import swing_scanner as _sw
        fr = _sw.fetch_daily(["SPY"] + basket(), cfg, days=200)
        spy = fr.pop("SPY", None)
        if spy is None or len(spy) < 80:
            return None
        return reading(spy, fr)
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ study
def _stats(rets):
    if not rets:
        return {"n": 0}
    w = [x for x in rets if x > 0]
    return {"n": len(rets), "win_rate": round(100 * len(w) / len(rets), 1),
            "expectancy": round(float(st.mean(rets)), 2)}


def study(cfg) -> dict:
    """1) Strategy entries on 59 stocks (live HYBRID exits) split by the warning on the entry day.
    2) The engine's real track record split the same way. 3) When did it first fire before the
    Aug–Sep 2026 losses, versus the timing gate (3 Sep)?"""
    import strategies as S
    import strategy_backtest as BT
    import scanner
    import swing_scanner as _sw
    syms = list(dict.fromkeys(scanner.CORE_WATCHLIST + scanner.WIDE_POOL))[:60]
    fr = _sw.fetch_daily(list(dict.fromkeys(["SPY"] + basket() + syms)), cfg, days=900)
    spy = fr.get("SPY")
    if spy is None:
        return {"error": "no SPY data"}
    warn = compute(spy, {s: fr[s] for s in basket() if s in fr})
    lvl = warn["state"].to_dict()

    # 1) strategy entries
    by = {"CLEAR": [], "CAUTION": [], "DANGER": []}
    dated = []
    spec = {"kind": "hybrid", "r": 1.0}
    for s in syms:
        df = fr.get(s)
        if df is None or len(df) < 260:
            continue
        for key, (_l, fn, _k, _b) in S.STRATEGIES.items():
            try:
                ent = BT._entries_from_positions(fn(df, cfg))
            except Exception:  # noqa: BLE001
                continue
            if not ent.any():
                continue
            for t in BT._run_profile(df, ent, cfg, spec):
                d = pd.Timestamp(t["date"]).normalize()
                stt = lvl.get(d)
                if stt:
                    by[stt].append(t["ret"])
                    dated.append((d, stt, t["ret"]))
    dated.sort()
    half = len(dated) // 2
    halves = {}
    for name, part in (("first_half", dated[:half]), ("second_half", dated[half:])):
        halves[name] = {k: _stats([x[2] for x in part if x[1] == k]) for k in by}
    # 2) live track record
    live_by = {"CLEAR": [], "CAUTION": [], "DANGER": []}
    try:
        tr = json.load(open("track_record.json"))
    except Exception:  # noqa: BLE001
        tr = []
    for t in tr:
        if t.get("direction") != "LONG" or t.get("status") not in ("win", "loss"):
            continue
        stt = lvl.get(pd.Timestamp(t["advised_date"]).normalize())
        if stt and isinstance(t.get("return_pct"), (int, float)):
            live_by[stt].append(float(t["return_pct"]))
    # 3) lead time into the Aug–Sep 2026 losses
    aug = warn.loc["2026-08-01":"2026-09-10"]
    first_caution = next((str(d.date()) for d, v in aug["level"].items() if v >= 2), None)
    first_danger = next((str(d.date()) for d, v in aug["level"].items() if v >= 3), None)
    days_on = {k: int((warn["state"] == k).sum()) for k in by}

    out = {"entries": {k: _stats(v) for k, v in by.items()}, "halves": halves,
           "live_record": {k: _stats(v) for k, v in live_by.items()},
           "aug_2026": {"first_caution": first_caution, "first_danger": first_danger,
                        "timing_gate_fired": "2026-09-03"},
           "days_in_state": days_on, "n_days": int(len(warn))}
    e = out["entries"]
    def worse(a, b, h=None):
        A = (h or e).get(a) or {}
        B = (h or e).get(b) or {}
        return (A.get("n", 0) >= 100 and B.get("n", 0) >= 100
                and (A.get("expectancy", 9) <= B.get("expectancy", -9) - 0.3)
                and (A.get("win_rate", 99) < B.get("win_rate", 0)))
    out["checks"] = {
        "trades entered in DANGER do clearly worse than CLEAR (>= 0.3%/trade, lower win rate)": worse("DANGER", "CLEAR"),
        "holds in the first half of the period": worse("DANGER", "CLEAR", halves["first_half"]),
        "holds in the second half of the period": worse("DANGER", "CLEAR", halves["second_half"]),
        "not on all the time (DANGER < 35% of days)": days_on["DANGER"] < 0.35 * max(1, len(warn)),
    }
    out["checks"] = {k: bool(v) for k, v in out["checks"].items()}
    out["pass"] = bool(all(out["checks"].values()))
    return out


def report(o: dict) -> str:
    if o.get("error"):
        return o["error"]
    L = ["MARKET-TURN WARNING — tested on real prices", "=" * 92,
         f"{'state on entry day':20} {'strategy trades (hybrid exits)':34} {'your live record':28}"]
    for k in ("CLEAR", "CAUTION", "DANGER"):
        a, b = o["entries"].get(k, {}), o["live_record"].get(k, {})
        fa = f"n={a.get('n',0):5} win {a.get('win_rate','—')}%  {a.get('expectancy',0):+.2f}%" if a.get("n") else "—"
        fb = f"n={b.get('n',0):4} win {b.get('win_rate','—')}%  {b.get('expectancy',0):+.2f}%" if b.get("n") else "—"
        L.append(f"{k:20} {fa:34} {fb:28}")
    ag = o["aug_2026"]
    L += ["", f"Aug–Sep 2026: first CAUTION {ag['first_caution']} · first DANGER {ag['first_danger']} "
              f"· (timing gate fired {ag['timing_gate_fired']})",
          f"Days in each state: {o['days_in_state']} of {o['n_days']}", "", "Checks:"]
    L += [f"  {'PASS' if v else 'fail'}  {k}" for k, v in o["checks"].items()]
    L.append(f"\nVERDICT: {'PASS — let it hold back new buys' if o['pass'] else 'NOT PROVEN — show the gauge, do not block'}")
    return "\n".join(L)


if __name__ == "__main__":
    from config import CONFIG
    if "--study" in sys.argv:
        res = study(CONFIG)
        print(report(res))
        json.dump(res, open(STUDY_PATH, "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    else:
        print(live(CONFIG))
