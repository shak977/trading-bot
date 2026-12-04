"""Trade track record — log every BUY the tool advises, then grade it.

On each run we:
  1. Log any new BUY signal (entry, stop, target, date) it hasn't logged before.
  2. Re-check every still-open logged trade against real price action since it
     was advised: if price hit the target first -> WIN, if it hit the stop
     first -> LOSS, if it's been too long -> EXPIRED (closed at last price),
     otherwise still OPEN.
  3. Save the log to track_record.json and compute reliability stats.

This is a hypothetical paper record (no fees/slippage, stop assumed hit before
target on an ambiguous day) — a rough, honest gauge of how the calls play out,
not a brokerage statement. It accumulates over time, so it's thin at first.
"""
from __future__ import annotations

import json
import os

import pandas as pd

from config import Config
from data import get_bars, synthetic_bars

PATH = os.getenv("TRACK_FILE", "track_record.json")
# Backstop hold limit for daily/swing trades: a trade that never hits its stop or target
# force-resolves ("expired") after this many sessions, so it feeds the learning loop instead of
# sitting open indefinitely. Set well above the typical hold (~4-9 sessions) so genuine swing
# winners still get room to work, but low enough that stalled trades mature in weeks, not months.
HOLD_LIMIT_DAYS = 60


def _load(path: str = PATH) -> list[dict]:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return []


def _save(rows: list[dict], path: str = PATH) -> None:
    try:
        with open(path, "w") as f:
            json.dump(rows, f, indent=2)
    except Exception:  # noqa: BLE001
        pass


def run(signals: list[dict], cfg: Config, live: bool, today: str, *,
        path: str | None = None, intraday: bool = False, now_ts=None,
        hold_days: int = HOLD_LIMIT_DAYS, regime: dict | None = None) -> dict:
    """Grade advised calls against real prices (a hypothetical, fills-free record).

    Daily mode (default) grades on completed daily sessions after the advised day.
    Intraday mode grades against intraday bars strictly after the advised TIMESTAMP — a
    separate shadow record for the intraday layer (own ``path``, no orders, no clashing).
    """
    path = path or PATH
    log = _load(path)
    by_id = {t["id"]: t for t in log}

    # 1) Log new actionable entries — fresh BUYs (long) and fresh SHORTs (short).
    for s in signals:
        if s.get("action") not in ("BUY", "SHORT"):
            continue
        p = s.get("plan", {})
        if p.get("stop") is None or p.get("target") is None:
            continue
        tid = f"{s['symbol']}:{today}"
        if tid not in by_id:
            # Record whether TradingView agreed at entry, so we can later measure if the
            # cross-check actually predicts winners (win rate when it agreed vs not).
            tv_align = None
            if s.get("tv"):
                try:
                    import tradingview as _tv
                    tv_align = _tv.alignment(s["tv"], s.get("direction", "LONG"))
                except Exception:  # noqa: BLE001
                    tv_align = None
            t = {
                "id": tid, "symbol": s["symbol"], "name": s.get("name", ""),
                "direction": s.get("direction", "LONG"),
                "action": s.get("action"),          # BUY vs HOLD/WATCH — lets us measure the ACTIONABLE win rate
                "p_win": s.get("p_win"),            # meta-label P(win) at entry (forward calibration + BUY-only stats)
                "alerted": bool(s.get("alerted")),  # did this one ping you? -> lets us grade the ALERTS themselves
                "advised_date": today,
                "advised_ts": (now_ts.isoformat() if (intraday and now_ts is not None) else today),
                "entry": p["entry"], "stop": p["stop"],
                "target": p["target"], "rr": p.get("rr"),
                # partial-profit plan captured at entry (None = ride the full target only)
                "t1": p.get("t1"), "t1_frac": p.get("t1_frac"),
                "conviction": (s.get("conviction") or {}).get("label"),
                "conviction_pct": (s.get("conviction") or {}).get("score_pct"),
                "checks": [{"label": c.get("label"), "status": c.get("status")}
                           for c in ((s.get("conviction") or {}).get("checks") or [])],
                "tv_align": tv_align,
                # macro regime AT ENTRY — powers regime-conditional performance + future ML labels
                "regime": (regime or {}).get("label"),
                "regime_score": (regime or {}).get("score"),
                "liquidity_tier": (s.get("liquidity") or {}).get("tier"),
                # shadow book only: which market-level brake stopped this would-be BUY
                "blocked_by": s.get("blocked_by"),
                # exit style: "quick" = fixed 1:1 target, no trail/partial, short hold; else swing model
                "style": s.get("trade_style") or (s.get("plan") or {}).get("style"),
                "max_hold": s.get("max_hold_days"),
                "status": "open",
            }
            by_id[tid] = t
            log.append(t)

    # 2) Evaluate open trades against price action since they were advised.
    for t in log:
        if t["status"] != "open":
            continue
        try:
            df = get_bars(t["symbol"], cfg) if live else synthetic_bars(t["symbol"], n=cfg.lookback_days)
            if df is None or not len(df):
                continue
            # Normalise the index to tz-naive so it compares cleanly with the
            # tz-naive advised_date (live Alpaca bars are tz-aware UTC).
            df = df.copy()
            if getattr(df.index, "tz", None) is not None:
                df.index = df.index.tz_localize(None)
            if intraday:
                # Grade against intraday bars strictly AFTER the advised timestamp, excluding the
                # still-forming current bar (everything up to now_ts).
                cutoff = pd.Timestamp(t.get("advised_ts") or t["advised_date"])
                end = pd.Timestamp(now_ts) if now_ts is not None else df.index[-1]
                after = df[(df.index > cutoff) & (df.index < end)]
            else:
                cutoff = pd.Timestamp(t["advised_date"])
                run_day = pd.Timestamp(today)
                # Only grade on FULLY-COMPLETED sessions strictly AFTER the advised day:
                #  - exclude the advised day's own bar (look-ahead) and today's forming bar.
                after = df[(df.index.normalize() > cutoff) & (df.index.normalize() < run_day)]
            is_short = t.get("direction") == "SHORT"
            # Partial-profit plan: once T1 fills we book part of the position and (optionally) trail the
            # remainder's stop to breakeven — so a trade that runs to 1R then reverses ends as a small
            # BOOKED win instead of a full loss.
            _t1 = t.get("t1")
            _t1_hit = bool(t.get("t1_hit"))
            _be = bool(getattr(cfg, "partial_move_stop_be", True))
            _eff_stop = t["entry"] if (_t1_hit and _be) else t["stop"]
            # --- Swing trailing stop: once the trade is up ~1R, the stop follows the best price reached
            # (never loosening) so winners can run. Hitting the base target TIGHTENS the trail instead of
            # exiting — that's what lets a +30% trade actually become +30% rather than being cut short.
            # Quick and range trades exit AT the target — no trailing (that's the whole point of them).
            _trail_on = bool(getattr(cfg, "swing_trail_enabled", True)) and t.get("style") not in ("quick", "range")
            _risk = abs(t["entry"] - t["stop"]) or None
            _atr_v = None
            if _trail_on and _risk:
                try:
                    from indicators import atr as _atr_fn
                    _a = _atr_fn(df, getattr(cfg, "atr_period", 14))
                    _upto = _a[_a.index <= cutoff]
                    _atr_v = float(_upto.iloc[-1]) if len(_upto) else float(_a.iloc[-1])
                    if not (_atr_v and _atr_v > 0):
                        _atr_v = None
                except Exception:  # noqa: BLE001
                    _atr_v = None
            _hw = float(t.get("high_water") or t["entry"])   # best price reached so far
            _tgt_exceeded = False
            for ts, row in after.iterrows():
                hi, lo = float(row["high"]), float(row["low"])
                # skip implausible single-bar prints (e.g. >35% intraday range) so a bad
                # data tick can't fake a stop/target hit
                if lo > 0 and (hi - lo) / lo > 0.35:
                    continue
                # Stop is checked first on an ambiguous day (conservative). For a SHORT the
                # geometry inverts: stop is ABOVE entry (hi hits it), target is BELOW (lo hits it).
                if is_short:
                    if hi >= _eff_stop:
                        t.update(status="loss", exit=_eff_stop, exit_date=str(ts.date()))
                        break
                else:
                    if lo <= _eff_stop:
                        t.update(status="loss", exit=_eff_stop, exit_date=str(ts.date()))
                        break
                # T1 fill (checked after the stop, before the target). The breakeven stop only applies
                # from the NEXT bar — this bar's low may have printed before T1 was tagged.
                if _t1 is not None and not _t1_hit:
                    if (lo <= _t1) if is_short else (hi >= _t1):
                        _t1_hit = True
                        t["t1_hit"] = True
                        t["t1_date"] = str(ts.date())
                        if _be:
                            _eff_stop = t["entry"]
                if _trail_on and _atr_v and _risk:
                    # Ride it: update the high-water mark, tighten once the base target is exceeded,
                    # and ratchet the stop up behind price. The trade exits on the trail, not the target.
                    _hw = min(_hw, lo) if is_short else max(_hw, hi)
                    if (lo <= t["target"]) if is_short else (hi >= t["target"]):
                        _tgt_exceeded = True
                        t["target_exceeded"] = True
                    _mult = (getattr(cfg, "swing_trail_tight_atr", 1.8) if _tgt_exceeded
                             else getattr(cfg, "swing_trail_atr", 3.0))
                    _act = getattr(cfg, "swing_trail_activate_r", 1.0) * _risk
                    if is_short:
                        if _hw <= t["entry"] - _act:
                            _cand = _hw + _mult * _atr_v
                            if _cand < _eff_stop:
                                _eff_stop = _cand
                    else:
                        if _hw >= t["entry"] + _act:
                            _cand = _hw - _mult * _atr_v
                            if _cand > _eff_stop:
                                _eff_stop = _cand
                    t["high_water"] = round(_hw, 2)
                else:
                    if is_short:
                        if lo <= t["target"]:
                            t.update(status="win", exit=t["target"], exit_date=str(ts.date()))
                            break
                    else:
                        if hi >= t["target"]:
                            t.update(status="win", exit=t["target"], exit_date=str(ts.date()))
                            break
            if t["status"] == "open" and len(after):
                _lim = int(t.get("max_hold") or hold_days)
                held = (after.index[-1] - cutoff).days
                if held >= _lim:
                    # Exit on the bar where the limit was actually reached — not at whatever the latest
                    # close is when the tracker next happens to run (gaps used to stretch the hold).
                    _hit = after[(after.index - cutoff).days >= _lim]
                    _xb = _hit.index[0] if len(_hit) else after.index[-1]
                    t.update(status="expired", exit=round(float(after.loc[_xb, "close"]), 2),
                             exit_date=str(_xb.date()))
            if t["status"] != "open" and "exit" in t:
                # Long profits when price rises; short profits when it falls.
                gain = (t["entry"] - t["exit"]) if is_short else (t["exit"] - t["entry"])
                # Blend in the booked partial: frac of the position exited at T1, the rest at the exit.
                if t.get("t1_hit") and t.get("t1"):
                    _frac = float(t.get("t1_frac") or 0.5)
                    _g1 = (t["entry"] - t["t1"]) if is_short else (t["t1"] - t["entry"])
                    gain = _frac * _g1 + (1.0 - _frac) * gain
                t["return_pct"] = round(gain / t["entry"] * 100, 2)
                # Honest outcome: with partials, "did it make money?" — a trade that books T1 then stops
                # at breakeven is a genuine small win, not a loss. (Expired trades keep their own label.)
                if t["status"] in ("win", "loss"):
                    t["status"] = "win" if t["return_pct"] > 0 else "loss"
                t["days_held"] = (pd.Timestamp(t["exit_date"]) - cutoff).days
        except Exception:  # noqa: BLE001 - never let one symbol break the whole tracker
            continue

    # Persist only on LIVE runs. Synthetic/dev runs grade against fake prices, so writing would
    # both corrupt the real record and dirty the git tree on every local build — never do it.
    if live:
        _save(log, path)
    return _stats(log)


def _stats(log: list[dict]) -> dict:
    resolved = [t for t in log if t["status"] in ("win", "loss", "expired")]
    wins = [t for t in resolved if t["status"] == "win"]
    losses = [t for t in resolved if t["status"] == "loss"]
    rets = [t["return_pct"] for t in resolved if "return_pct" in t]
    open_n = sum(1 for t in log if t["status"] == "open")
    recent = sorted(resolved, key=lambda t: t.get("exit_date", ""), reverse=True)[:15]
    win_rets = [t["return_pct"] for t in wins if "return_pct" in t]
    loss_rets = [t["return_pct"] for t in losses if "return_pct" in t]

    def _grp(items):
        rv = [t["return_pct"] for t in items if "return_pct" in t]
        w = sum(1 for t in items if t["status"] == "win")
        n = sum(1 for t in items if t["status"] in ("win", "loss", "expired"))
        return {"n": n, "win_rate": round(w / n * 100, 1) if n else None,
                "avg_return": round(sum(rv) / len(rv), 2) if rv else None}

    by_dir = {d: _grp([t for t in resolved if (t.get("direction") or "LONG") == d]) for d in ("LONG", "SHORT")}
    by_conv = {c: _grp([t for t in resolved if t.get("conviction") == c]) for c in ("High", "Medium", "Low")}
    # Regime-conditional performance — which macro regime each strategy actually works in.
    _regs = [r for r in ("Risk-on", "Neutral", "Risk-off") if any(t.get("regime") == r for t in resolved)]
    by_regime = {r: _grp([t for t in resolved if t.get("regime") == r]) for r in _regs}
    # Does the TradingView cross-check actually help? Win rate when it agreed vs didn't.
    by_tv = {"agree": _grp([t for t in resolved if t.get("tv_align") == "agree"]),
             "not_agree": _grp([t for t in resolved if t.get("tv_align") in ("mixed", "oppose")])}
    return {
        "advised": len(log),
        "resolved": len(resolved),
        "open": open_n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(resolved) * 100, 1) if resolved else None,
        "avg_return": round(sum(rets) / len(rets), 2) if rets else None,
        "avg_win": round(sum(win_rets) / len(win_rets), 2) if win_rets else None,
        "avg_loss": round(sum(loss_rets) / len(loss_rets), 2) if loss_rets else None,
        # expectancy = average return per resolved call (the honest "edge per trade")
        "expectancy": round(sum(rets) / len(rets), 2) if rets else None,
        "by_direction": by_dir,
        "by_conviction": by_conv,
        "by_tv": by_tv,
        "by_regime": by_regime,
        "recent": recent,
    }
