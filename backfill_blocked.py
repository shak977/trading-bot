"""BACKFILL THE BLIND SPOT — what happened to the stocks the engine blocked, Sep–Dec 2026.

From 3 Sep to 4 Dec 2026 the market-timing gate held every BUY, and because only taken trades were
logged, the engine learnt nothing for three months. It did, however, save its watch list every run
(prev_state.json). blocked_candidates.json is that list rebuilt from git history: every name that
sat on WATCH LONG, one entry per streak (a name counts again only after 10 days off the list).

This script prices each one forward from the day after it was blocked and answers the question the
three months were supposed to answer: **would buying them have made money, or did the gate save us?**

Two honest caveats, printed with the result:
  · The watch list mixes names blocked by the MARKET gate with names held back for their own reasons
    (stretched, too volatile, low model score). It is "what the engine was looking at", not exactly
    "what it would have bought".
  · Outcomes use a simple bracket (stop 2×ATR, target 2×ATR, 20-day limit) plus raw forward returns —
    close to the engine's typical August trade (R:R ≈ 1), but not its exact plan.

Needs live market data (Alpaca keys) — runs in the nightly GitHub workflow. Never places an order.

    python3 backfill_blocked.py            # print the result
    python3 backfill_blocked.py --json     # also write blocked_backfill.json
"""
from __future__ import annotations

import json
import statistics as st
import sys

CANDIDATES = "blocked_candidates.json"
OUT = "blocked_backfill.json"


def _atr(df, n=14):
    import pandas as pd
    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def grade(df, date: str, horizon: int = 20) -> dict | None:
    """Enter at the NEXT session's open after `date`; return forward returns + a bracket outcome."""
    import pandas as pd
    if df is None or len(df) < 30:
        return None
    df = df.copy()
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)
    after = df[df.index > pd.Timestamp(date)]
    before = df[df.index <= pd.Timestamp(date)]
    if len(after) < 2 or len(before) < 15:
        return None
    entry = float(after["open"].iloc[0])
    atr = float(_atr(before).iloc[-1])
    if not entry or not atr or atr != atr:
        return None
    stop, target = entry - 2 * atr, entry + 2 * atr
    out = {"entry_date": str(after.index[0].date()), "entry": round(entry, 2)}
    for k in (10, 20):
        if len(after) > k:
            out[f"ret{k}"] = round((float(after["close"].iloc[k - 1]) / entry - 1) * 100, 2)
    res, exit_px = None, None
    for i in range(min(horizon, len(after))):
        lo, hi = float(after["low"].iloc[i]), float(after["high"].iloc[i])
        if lo <= stop:
            res, exit_px = "loss", stop
            break
        if hi >= target:
            res, exit_px = "win", target
            break
    if res is None:
        if len(after) < horizon:
            return out | {"bracket": "open"}
        exit_px = float(after["close"].iloc[horizon - 1])
        res = "win" if exit_px > entry else "loss"
    out["bracket"] = res
    out["bracket_ret"] = round((exit_px / entry - 1) * 100, 2)
    return out


def run(get_bars, write: bool = False) -> dict:
    cands = (json.load(open(CANDIDATES)) or {}).get("candidates") or []
    cache, rows = {}, []
    spy = get_bars("SPY")
    for c in cands:
        sym = c["symbol"]
        if sym not in cache:
            try:
                cache[sym] = get_bars(sym)
            except Exception:  # noqa: BLE001
                cache[sym] = None
        g = grade(cache[sym], c["date"])
        if not g:
            continue
        s = grade(spy, c["date"]) or {}
        rows.append(c | g | {"spy_ret10": s.get("ret10"), "spy_ret20": s.get("ret20")})

    def summ(rs):
        done = [r for r in rs if r.get("bracket") in ("win", "loss")]
        r10 = [r["ret10"] for r in rs if "ret10" in r]
        r20 = [r["ret20"] for r in rs if "ret20" in r]
        s10 = [r["spy_ret10"] for r in rs if r.get("spy_ret10") is not None]
        return {
            "n": len(rs), "n_closed": len(done),
            "win_rate": round(100 * sum(1 for r in done if r["bracket"] == "win") / len(done), 1) if done else None,
            "avg_bracket_ret": round(st.mean(r["bracket_ret"] for r in done), 2) if done else None,
            "avg_ret10": round(st.mean(r10), 2) if r10 else None,
            "avg_ret20": round(st.mean(r20), 2) if r20 else None,
            "spy_avg_ret10": round(st.mean(s10), 2) if s10 else None,
        }

    by_month = {}
    for r in rows:
        by_month.setdefault(r["date"][:7], []).append(r)
    hi = [r for r in rows if (r.get("score") or 0) >= 80]
    out = {"overall": summ(rows), "score_80_plus": summ(hi),
           "by_month": {m: summ(v) for m, v in sorted(by_month.items())},
           "n_candidates": len(cands), "n_priced": len(rows), "rows": rows}
    if write:
        json.dump(out, open(OUT, "w"), indent=1)
    return out


def report(out: dict) -> str:
    o = out["overall"]
    L = ["BLOCKED-NAMES BACKFILL — what the engine's watch list did while every BUY was blocked (Sep–Dec 2026)",
         "=" * 100,
         f"{out['n_priced']} of {out['n_candidates']} candidates priced."]

    def line(name, s):
        return (f"{name:16} n={s['n']:4}  bracket win {s['win_rate'] if s['win_rate'] is not None else '—':>5}%  "
                f"avg {s['avg_bracket_ret'] if s['avg_bracket_ret'] is not None else '—':>6}%  |  "
                f"10d {s['avg_ret10'] if s['avg_ret10'] is not None else '—':>6}% (SPY {s['spy_avg_ret10'] if s['spy_avg_ret10'] is not None else '—'}%)  "
                f"20d {s['avg_ret20'] if s['avg_ret20'] is not None else '—':>6}%")
    L.append(line("ALL", o))
    L.append(line("score ≥ 80", out["score_80_plus"]))
    for m, s in out["by_month"].items():
        L.append(line(m, s))
    if o.get("avg_bracket_ret") is not None:
        verdict = ("the gate COST money — these names would have paid; consider loosening it"
                   if o["avg_bracket_ret"] > 0.3 else
                   "the gate SAVED money — these names would have lost; it was right to sit out"
                   if o["avg_bracket_ret"] < -0.3 else
                   "roughly break-even — the gate neither saved nor cost much")
        L += ["", f"VERDICT: {verdict}."]
    L += ["", "Caveats: watch list mixes market-gated and individually-held-back names; bracket is",
          "stop 2×ATR / target 2×ATR / 20 days — near the engine's typical trade, not its exact plan."]
    return "\n".join(L)


if __name__ == "__main__":
    from config import CONFIG
    import data

    def _gb(sym):
        return data.get_bars(sym, CONFIG)

    res = run(_gb, write="--json" in sys.argv)
    print(report(res))
