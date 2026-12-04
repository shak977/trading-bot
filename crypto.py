"""CRYPTO BOOK — a completely separate book from the equity engine.

Why separate, not merged: the equity engine's edge is the meta-label model trained on equity
outcomes, plus fundamentals-driven scoring (CANSLIM, post-earnings drift, analyst data). None of
that exists in crypto. Merging the two would (a) contaminate a track record that is finally
producing a measurable edge, and (b) let a model trained on one distribution size trades in another.
So: its own universe, its own track record, its own backtest, its own stats.

What transfers: the six pure price/volume strategies (trend crossover, golden cross, Donchian
breakout, RSI-2 dip, squeeze breakout, EMA stack) and the swing exit model (partial at 2R, ATR
trail). What does NOT: post-earnings drift, CANSLIM, analyst/fundamental checks, and the meta-label
P(win) model — that must be retrained on crypto outcomes before it means anything here.

Data: Alpaca's crypto feed (no API key required for market data). Trading crypto is possible via
Alpaca but this module is ANALYSIS ONLY — it never places an order.

FOREX: deliberately not implemented. Alpaca has no forex feed, the majors are among the most
efficient markets there are, and meaningful returns need leverage that would multiply the risk of an
unproven system. Revisit only with a dedicated broker and a separate, proven edge.

Run:
    python3 crypto.py                 # backtest the crypto book
    python3 crypto.py --quick         # fewer pairs
    python3 crypto.py --json          # write crypto_study.json
"""
from __future__ import annotations

import json
import sys

import pandas as pd

STUDY_PATH = "crypto_study.json"
TRACK_PATH = "crypto_track_record.json"

# Liquid USD pairs on Alpaca. Kept deliberately tight: most altcoins are high-beta proxies for BTC,
# so a wide list adds correlated noise rather than diversification.
UNIVERSE = [
    "BTC/USD", "ETH/USD", "SOL/USD", "AVAX/USD", "LINK/USD",
    "DOT/USD", "LTC/USD", "BCH/USD", "UNI/USD", "AAVE/USD",
    "XRP/USD", "DOGE/USD", "SHIB/USD", "MKR/USD", "CRV/USD",
]

# Strategies that are pure price/volume and therefore meaningful without company data.
TRANSFERABLE = ("trend_cross", "golden_cross", "donchian", "rsi2_meanrev", "bollinger", "ema_stack")


def get_bars(symbol: str, days: int = 900) -> pd.DataFrame | None:
    """Daily crypto bars from Alpaca. Crypto market data needs no API key. None on failure."""
    try:
        from datetime import datetime, timedelta, timezone
        from alpaca.data.historical.crypto import CryptoHistoricalDataClient
        from alpaca.data.requests import CryptoBarsRequest
        from alpaca.data.timeframe import TimeFrame

        client = CryptoHistoricalDataClient()
        req = CryptoBarsRequest(symbol_or_symbols=symbol, timeframe=TimeFrame.Day,
                                start=datetime.now(timezone.utc) - timedelta(days=days))
        bars = client.get_crypto_bars(req)
        df = bars.df
        if df is None or not len(df):
            return None
        if isinstance(df.index, pd.MultiIndex):
            df = df.xs(symbol, level=0)
        df = df.rename(columns=str.lower)
        keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
        df = df[keep].copy()
        if getattr(df.index, "tz", None) is not None:
            df.index = df.index.tz_localize(None)
        return df if len(df) > 250 else None
    except Exception:  # noqa: BLE001
        return None


def study(cfg, symbols=None, quick: bool = False, path: str | None = None) -> dict:
    """Backtest the transferable strategies on crypto, under the SAME swing exit model as equities,
    so the two books are directly comparable."""
    import strategies as S
    import strategy_backtest as BT

    syms = symbols or (UNIVERSE[:6] if quick else UNIVERSE)
    frames = {}
    for s in syms:
        df = get_bars(s)
        if df is not None:
            frames[s] = df
    if not frames:
        print("[crypto] no data returned — check network/alpaca-py.")
        return {}
    print(f"[crypto] {len(frames)} pairs, {len(TRANSFERABLE)} transferable strategies, live exit model\n")

    results = {}
    for key in TRANSFERABLE:
        if key not in S.STRATEGIES:
            continue
        label, fn, kind, _ = S.STRATEGIES[key]
        allt = []
        for sym, df in frames.items():
            try:
                ent = BT._entries_from_positions(fn(df, cfg))
                if ent.any():
                    allt += BT.simulate(df, ent, cfg)
            except Exception:  # noqa: BLE001
                continue
        if allt:
            results[key] = {"label": label, "kind": kind, "base": BT.stats(allt)}
    out = {"generated": BT._now(), "n_pairs": len(frames), "strategies": results,
           "universe": list(frames), "note": "separate book — not merged with equity stats"}
    if path:
        json.dump(out, open(path, "w"), indent=1)
        print(f"[wrote {path}]")
    return out


def report(out: dict, equity_study: dict | None = None) -> str:
    if not out.get("strategies"):
        return "no crypto results"
    L = [f"CRYPTO BOOK — {out['n_pairs']} pairs, same swing exit model as equities", "=" * 92,
         f"{'strategy':22} {'n':>5} {'win%':>7} {'exp%':>8} {'payoff':>8} {'maxDD%':>8} {'held':>6}", "-" * 92]
    rows = sorted(out["strategies"].items(), key=lambda kv: -(kv[1]["base"].get("expectancy") or -99))
    for _k, r in rows:
        b = r["base"]
        L.append(f"{r['label'][:22]:22} {b['n']:5} {b['win_rate']:7.1f} {b['expectancy']:+8.2f} "
                 f"{str(b['payoff'] or '—'):>8} {b['max_dd']:8.1f} {b['avg_bars_held']:6.1f}")
    # book-level roll-up so it can be compared like-for-like with the equity book
    allst = [r["base"] for r in out["strategies"].values() if r["base"].get("n")]
    n = sum(s["n"] for s in allst)
    if n:
        wr = sum(s["win_rate"] * s["n"] for s in allst) / n
        ex = sum(s["expectancy"] * s["n"] for s in allst) / n
        pays = [s["payoff"] for s in allst if s.get("payoff")]
        L += ["", f"CRYPTO BOOK ROLL-UP: {n} trades · {wr:.1f}% win · {ex:+.2f}%/trade · "
                  f"payoff {sum(pays)/len(pays):.2f}" if pays else ""]
    if equity_study and equity_study.get("strategies"):
        e = [r["base"] for r in equity_study["strategies"].values() if r["base"].get("n")]
        en = sum(s["n"] for s in e)
        if en:
            ewr = sum(s["win_rate"] * s["n"] for s in e) / en
            eex = sum(s["expectancy"] * s["n"] for s in e) / en
            epays = [s["payoff"] for s in e if s.get("payoff")]
            L.append(f"EQUITY BOOK (for comparison): {en} trades · {ewr:.1f}% win · {eex:+.2f}%/trade · "
                     f"payoff {sum(epays)/len(epays):.2f}" if epays else "")
    L += ["", "Caveats that matter here:",
          "  · Post-earnings drift and CANSLIM are absent — no earnings exist in crypto.",
          "  · The meta-label P(win) model does NOT apply; it is trained on equity outcomes.",
          "  · Crypto trades 24/7, so 'days held' spans weekends the equity book never sees.",
          "  · Backtest ignores fees/slippage, which are materially higher on altcoins."]
    return "\n".join(L)


if __name__ == "__main__":
    from config import CONFIG
    out = study(CONFIG, quick="--quick" in sys.argv,
                path=(STUDY_PATH if "--json" in sys.argv else None))
    if out:
        eq = None
        try:
            eq = json.load(open("strategy_study.json"))
        except Exception:  # noqa: BLE001
            pass
        print(report(out, eq))
