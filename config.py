"""Central configuration. Loads secrets from environment / .env file.

Defaults to PAPER trading. Never hard-code keys here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv optional; env vars still work
    pass


def _as_bool(val: str | None, default: bool = True) -> bool:
    if val is None or not val.strip():   # unset OR empty (an unset GitHub var passes "") -> default
        return default
    return val.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass
class Config:
    # --- Credentials (read from env) ---
    api_key: str = field(default_factory=lambda: os.getenv("ALPACA_API_KEY", ""))
    secret_key: str = field(default_factory=lambda: os.getenv("ALPACA_SECRET_KEY", ""))
    paper: bool = field(default_factory=lambda: _as_bool(os.getenv("ALPACA_PAPER"), True))

    # --- Universe & data ---
    # symbols is the FALLBACK / synthetic watchlist. In live mode the scanner
    # builds the universe dynamically (set scan_market=False to force this list).
    symbols: tuple[str, ...] = ("AAPL", "MSFT", "SPY")
    timeframe: str = "1Day"          # 1Min, 5Min, 15Min, 1Hour, 1Day
    lookback_days: int = 400         # history pulled for indicators/backtest

    # --- Dynamic market scan ---
    scan_market: bool = True         # live: pull movers + most-active automatically
    scan_top: int = 30               # how many names to pull from each screener
    max_candidates: int = 210        # cap symbols analysed per run (fits core + wide pool + movers)
    buy_window: int = 5              # a crossover within this many days still counts as a fresh BUY/SELL
    min_price: float = 5.0           # ignore sub-$5 names
    max_atr_pct: float = 18.0        # skip hyper-volatile names (ATR > this % of price/day = penny chaos)
    max_day_move_pct: float = 25.0   # skip names that already moved more than this today (chasing/junk)
    max_momentum_pct: float = 200.0  # drop momentum-leaderboard names whose 12-1 score exceeds this — a
                                     # 12-month return >200% on a scanned large/mid-cap almost always means
                                     # a corrupt historical bar (bad IEX print) inflated the base, not real edge
    bad_bar_jump_pct: float = 50.0   # a single-day move > this that immediately reverses = bad print → drop the name
    rel_volume_window: int = 20      # days for the relative-volume (flow proxy) average
    news_per_symbol: int = 4         # headlines pulled per flagged symbol
    show_top: int = 40               # cards shown on the dashboard
    wide_universe: bool = field(default_factory=lambda: _as_bool(os.getenv("WIDE_UNIVERSE"), True))  # expanded liquid pool — more names = more signals + learning volume

    # --- Relative strength (vs benchmark) ---
    benchmark: str = "SPY"                            # name ranked against; fetched once per scan
    rs_lookbacks: tuple[int, ...] = (21, 63, 126)     # trading-day windows for blended RS
    rs_weights: tuple[float, ...] = (0.2, 0.3, 0.5)   # weight per lookback (sums to 1.0)
    rs_conviction_weight: float = 1.0                 # weight of the RS check in conviction (1.0 = one vote; raise once the attribution loop proves RS predicts wins)
    rs_pass_pct: int = 70                             # RS percentile >= this = pass (long); <= 100-this = pass (short)
    rs_fail_pct: int = 40                             # RS percentile <= this = fail (long); >= 100-this = fail (short)

    # --- Strategy params (MA crossover + RSI filter) ---
    fast_ma: int = 20
    slow_ma: int = 50
    rsi_period: int = 14

    # --- Intraday signal layer: runs the SAME engine on intraday bars over the scanned names,
    # shown in its own tab (and later nudges daily conviction). Fully gated + graceful: if the
    # intraday fetch fails/rate-limits, the daily build is untouched. ---
    intraday_enabled: bool = field(default_factory=lambda: os.getenv("INTRADAY_ENABLED", "true").lower() == "true")
    intraday_timeframe: str = "5Min"        # 1Min / 5Min / 15Min / 1Hour
    intraday_lookback_days: int = 15        # calendar days of intraday history to pull
    intraday_fast_ma: int = 9               # MA periods are in BARS at the intraday timeframe
    intraday_slow_ma: int = 20
    intraday_show_top: int = 60             # cap intraday cards shown

    # --- Opening Range Breakout (ORB) + VWAP day-trading strategy (its own learning bucket) ---
    # Built to the "stocks-in-play ORB + VWAP" brief: long-only v1, a standalone 0-100 signal score
    # with a hard threshold, a morning trade window, and hard day-trading risk caps. Kept SEPARATE
    # from the swing/intraday conviction stack — its own scoring, tracker and learning.
    orb_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("ORB_ENABLED"), True))
    orb_long_only: bool = True              # v1 is long-only (shorts deferred: borrow/locate realism)
    orb_primary_window: int = 15            # OR window (mins) used for the live signal
    orb_windows: tuple = (5, 15, 30)        # windows the backtest compares ("test several")
    orb_target_r: tuple = (1.0, 2.0)        # profit targets as R multiples (final = min reward:risk)
    orb_min_rr: float = 2.0                 # hard reward:risk floor (reject below)
    orb_score_threshold: float = 75.0       # 0-100 signal score needed to be tradable (brief default)
    orb_alert_threshold: float = 65.0       # 65-75 = alert-only band; <65 reject/watch
    orb_window_start: str = "09:45"         # primary trade window opens (ET) — after OR forms
    orb_window_end: str = "10:30"           # primary trade window closes (ET)
    orb_orw_atr_min: float = 0.3            # OR-width / ATR floor (too narrow = noise)
    orb_orw_atr_max: float = 3.0            # OR-width / ATR cap (too wide = stop too far, RR collapses)
    orb_max_spread_pct: float = 0.25        # reject if live bid/ask spread exceeds this % (IEX quote)
    orb_half_spread_bps: float = 2.0        # backtest transaction-cost model: half-spread (bps)
    orb_slippage_bps: float = 3.0           # backtest transaction-cost model: slippage per side (bps)
    # hard day-trading risk caps (brief): final authority, model confidence can't override
    orb_max_trades_per_day: int = 4         # total ORB trades/day across the book
    orb_max_concurrent: int = 3             # max simultaneous ORB positions
    orb_consec_loss_halt: int = 2           # halt the bucket after N consecutive full-stop losses
    orb_risk_pct: float = 0.005             # risk per ORB trade (fraction of equity to the stop)
    orb_show_top: int = 40                  # cap ORB cards shown
    orb_inplay_top: int = 40                # how many stocks-in-play to fetch+scan for ORB
    orb_signal_lookback_days: int = 6       # SHALLOW 5-min history pulled EVERY build (live signal+gap)
    #   The deep backtest history is fetched separately, once/day when the market is closed, so the
    #   10-min market-hours build stays fast regardless of how many names we scan.
    orb_lookback_days: int = 45             # DEEP 5-min history for the once-daily cached backtest

    # Multi-agent LLM trade committee (advisory second opinion on the top actionable signals)
    committee_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("COMMITTEE_ENABLED"), True))
    committee_max_names: int = 6            # cap names sent to the committee (one batched call)
    committee_conviction_enabled: bool = True   # the AI committee's vote counts toward conviction (and is graded by attribution)
    committee_conviction_weight: float = 1.0    # base weight of the committee check (the learned loop re-weights it from outcomes)
    # Real multi-model swarm: ask several DIFFERENT models (via OpenRouter) to each vote, then tally
    # agreement — instead of one model playing all four roles. Opt-in (needs a key + a little cost);
    # falls back to the single-model committee when off / no key.
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    committee_swarm_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("COMMITTEE_SWARM"), False))
    committee_models: tuple = ("anthropic/claude-3.5-sonnet", "deepseek/deepseek-chat",
                               "qwen/qwen-2.5-72b-instruct", "x-ai/grok-4.1-fast")

    # --- xAI / Grok: the one model with LIVE X (Twitter) + real-time web access (xai.py) ---
    # Direct xAI API (OpenAI-compatible) — needed for the server-side x_search tool that OpenRouter
    # doesn't expose. All opt-in + fail-silent; nothing runs without a key.
    xai_api_key: str = field(default_factory=lambda: os.getenv("XAI_API_KEY", ""))
    xai_model: str = field(default_factory=lambda: os.getenv("XAI_MODEL", "grok-4.3"))  # current, real-time search
    xai_daily_call_cap: int = 40            # hard per-run cap on Grok calls (bounds cost)
    xai_max_names: int = 6                  # live-sentiment only the top N actionable names per build
    # (1) live X/web social read as a self-grading conviction check
    xai_live_sentiment_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("XAI_LIVE_SENTIMENT"), True))
    xai_sentiment_conviction_weight: float = 1.0   # base weight; the learned loop re-weights it from outcomes
    # (2) pre-market catalyst sweep -> seeds the next scan via news_candidates.json
    xai_premarket_scan_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("XAI_PREMARKET_SCAN"), False))
    # (3) live BUZZ scan -> 'where's the buzz': the most talked-about US stocks on X right now. One call
    # per build, powers the Grok pulse as a discovery feed (independent of what the scanner surfaced).
    xai_buzz_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("XAI_BUZZ"), True))
    xai_buzz_max: int = 10                   # how many buzzy names to surface in the pulse
    # (4) StockTwits trending discovery (ported from fintwit-bot) — the most-discussed retail names
    # right now, free + no key. An independent crowd source that seeds candidates for the next scan.
    stocktwits_trending_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("STOCKTWITS_TRENDING"), True))
    stocktwits_trending_max: int = 12

    # --- Premium-selling advisory (Theta Harvest-style) — scores WHERE selling options premium is
    # favorable, 0-100, with hard gates. ADVISORY ONLY (never executes). Needs live Alpaca options
    # data for implied vol; fail-soft without it. ---
    premium_selling_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("PREMIUM_SELLING"), True))
    premium_selling_max: int = 12            # curated optionable names scored per build (bounds cost)

    # --- Journal → Engine bridge: your Obsidian ticker notes (via journal_sync.py → journal_overrides.json)
    # seed your watchlist into the scan and suppress your avoid-list. Your judgment feeding the bot. ---
    journal_overrides_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("JOURNAL_OVERRIDES"), True))

    # --- Universe tier: add the mid/small-cap GROWTH pool. The engine's methods (VCP, CANSLIM,
    # momentum burst, PEAD) were all designed for emerging growth names, but it has only ever traded
    # mega-caps — the most efficiently priced stocks there are. Suspected cause of the thin 1.08
    # payoff ratio. OFF until strategy_backtest proves the growth tier is better. ---
    growth_universe: bool = field(default_factory=lambda: _as_bool(os.getenv("GROWTH_UNIVERSE"), False))

    # --- Shadow tracking (Dec 2026). The market-timing gate blocked every BUY from 3 Sep to 4 Dec
    # and, because only taken trades were logged, the engine learnt NOTHING for three months. Now
    # every would-be BUY that a market-level brake stops is still graded, in a separate file that
    # never touches the live stats — so we can measure whether the brake is helping, and so a
    # results-based brake can lift itself when the blocked setups start winning again. ---
    shadow_track_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("SHADOW_TRACK"), True))
    shadow_max_per_day: int = 6

    # --- Recent-results brake (Dec 2026). In August the engine kept buying while its trades went
    # 48% -> 35% -> 15% win week by week. Tested on the full record (1,019 longs): blocking a day's
    # entries when the last 30 CLOSED trades won < 40% left the taken trades at +0.11%/trade vs
    # -0.53% for the blocked ones; the blocked group was worse in 11 of 12 settings tried. Modest,
    # in-sample, one downturn — but the right direction. Uses live + shadow results, so it can't
    # freeze itself the way the timing gate did. ---
    perf_brake_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("PERF_BRAKE"), True))
    perf_brake_n: int = 30
    perf_brake_winrate: float = 40.0
    # Only count trades that closed recently — results from two months ago shouldn't stop today's
    # trading after a gap (the window would otherwise stay frozen on the Aug–Sep losses).
    perf_brake_max_age_days: int = 45

    # --- QUICK-TRADE STYLE (Dec 2026) — the default. Evidence:
    #   · Live record (1,019 longs): target distance drove win rate — R:R < 1.2 won 56% (+0.18%/trade)
    #     vs 25% (-0.04%) for R:R >= 2.2. Close targets won MORE often AND paid at least as well.
    #   · Sep–Nov backfill on real prices (366 blocked names): a 1:1 bracket, 20-day limit, won 57.7%
    #     (+0.72%/trade) while simply holding 20 days LOST 2.8% — in a weak market, take profits fast.
    # But the real-price exit study (1,153 trades) showed quick trades make ~4x LESS per trade than
    # swing (+0.27% vs +0.97%). So the default is "auto": each night the exit study picks the style
    # that wins >= 50% AND makes the most per trade (incl. a HYBRID: half off at 1R, trail the rest).
    # Force with TRADE_STYLE=quick | swing | hybrid. ---
    trade_style: str = field(default_factory=lambda: os.getenv("TRADE_STYLE", "auto"))
    quick_target_r: float = 1.0
    quick_max_hold_days: int = 14            # calendar days ≈ 10 trading days (used when forced to 'quick')

    # --- Momentum gate (Dec 2026): "Momentum building?" passing longs won 48.4% vs 36.6% (n=1,004,
    # significant). Within calm + close-target setups the combo won 77-78% in Jun/Jul. Raises win rate;
    # expectancy roughly unchanged on its own. ---
    momentum_gate_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("MOMENTUM_GATE"), True))

    # --- Timing gate mode (Dec 2026). "block" = the old behaviour (no buys in a correction — held
    # every BUY for 3 months). "reduce" = in a correction keep only the top-N BUYs by model P(win),
    # quick-style; the backfill showed blocked names traded quick still won ~58%. ---
    timing_gate_mode: str = field(default_factory=lambda: os.getenv("TIMING_GATE_MODE", "reduce"))
    timing_reduce_max: int = 3

    # --- Swing-range book (Dec 2026): stocks that genuinely bounce up and down in a range, bought near
    # the bottom, sold near the top (swing_scanner.py). Its trades are ALWAYS recorded in their own
    # book (track_record_range.json) so evidence builds from day one; "auto" shows them as actionable
    # BUYs only once the real-price walk-forward study (range_study.json) passes every check.
    # Force with RANGE_BOOK=on | off. ---
    range_book: str = field(default_factory=lambda: os.getenv("RANGE_BOOK", "auto"))

    # --- Market-turn warning (Dec 2026, market_turn.py): 5 fixed warning signs read every scan.
    # CAUTION keeps only the top N buys, DANGER stops new buys — but only once the real-price study
    # passes ("auto"); until then it is a gauge. Force with MARKET_TURN=on | off. ---
    market_turn_mode: str = field(default_factory=lambda: os.getenv("MARKET_TURN", "auto"))
    market_turn_caution_max: int = 2

    # --- Real-time ORB executor (always-on runner; PAPER only by default, DISABLED by default) ---
    live_executor_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("LIVE_EXECUTOR_ENABLED"), False))
    executor_allow_real: bool = field(default_factory=lambda: _as_bool(os.getenv("LIVE_EXECUTOR_ALLOW_REAL"), False))
    executor_poll_secs: int = 45            # how often the runner re-checks the watchlist for breakouts
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0

    # --- News / market-development weighting in conviction (heavier = more news-driven). Tunable. ---
    news_conviction_weight: float = 1.6    # weight of the news-tone + news-idea checks
    catalyst_boost_weight: float = 2.0     # weight when a FRESH, aligned, HIGH-confidence catalyst is present
    sector_conviction_weight: float = 1.0  # weight of the sector-momentum check
    news_idea_candidates: bool = True      # pin LLM news-idea names into the next scan for a technical read

    # --- Refinements (tune / A-B test with backtest_compare.py) ---
    adx_min: float = 20.0           # require ADX >= this for a NEW long (trend-strength gate; 0 = off)
    trail_atr_mult: float = 0.0     # >0 enables a trailing ATR stop in the backtest (e.g. 3.0; 0 = fixed stop)
    regime_block_buys: bool = True  # demote fresh BUYs to HOLD when the market regime is Risk-off
    # Regime-weighted confluence (adapted from Scientia's REGIME_WEIGHTS): instead of counting
    # agreeing strategies flat, weight each by how well its KIND fits the tape — breakouts earn
    # full credit in a trending Risk-on tape but little in a chop/Neutral tape where they whipsaw;
    # mean-reversion is the mirror. Config-driven so the weights can be re-fit on our own results.
    regime_confluence_enabled: bool = True
    regime_kind_weights: dict = field(default_factory=lambda: {
        "Risk-on": {"trend": 1.0, "breakout": 1.0, "breakdown": 1.0, "momentum": 1.0, "mean-reversion": 0.4, "event": 0.8},
        "Neutral": {"trend": 0.6, "breakout": 0.5, "breakdown": 0.5, "momentum": 0.6, "mean-reversion": 1.0, "event": 0.8},
        "Risk-off": {"trend": 0.5, "breakout": 0.3, "breakdown": 0.3, "momentum": 0.5, "mean-reversion": 0.8, "event": 0.7},
    })

    # --- Post-earnings drift (PEAD) setup ---
    pead_enabled: bool = True       # include the post-earnings-drift strategy in confluence/backtests
    pead_window: int = 5            # bars after the reaction during which a drift entry may trigger
    pead_gap_min: float = 0.04      # reaction = close-to-close move >= this (4%) ...
    pead_vol_mult: float = 1.5      # ... AND volume >= this multiple of the median (earnings-like surge)
    pead_vol_window: int = 20       # median-volume lookback for the surge test

    # --- Position sizing by conviction & volatility (live paper path) ---
    size_by_conviction: bool = True   # scale risk by conviction tier
    conv_mult_high: float = 1.0       # High-conviction risk multiplier (of paper_risk_pct)
    conv_mult_medium: float = 0.6     # Medium
    conv_mult_low: float = 0.3        # Low
    vol_target_atr_pct: float = 4.0   # ATR% at which the vol multiplier == 1.0; higher ATR% -> smaller
    min_size_mult: float = 0.25       # floor on the combined multiplier (never size below this x base)
    # Momentum/conviction sizing tilt: size UP with the conviction SCORE so strong-momentum,
    # high-conviction names carry the most weight; a vol guardrail only throttles names that are
    # clearly hyper-volatile (ATR% above vol_guard_mult x vol_target_atr_pct).
    tilt_min: float = 0.40            # size mult at a just-actionable (~50%) conviction score
    tilt_max: float = 1.60            # size mult at a top (~100%) conviction score
    max_size_mult: float = 1.60       # hard cap on the combined size multiplier
    vol_guard_mult: float = 1.5       # only throttle when ATR% exceeds this x vol_target_atr_pct
    kelly_sizing_enabled: bool = True # scale sizing by the book's own half-Kelly fraction (clamped 0.5-1.5x)
    kelly_min_n: int = 30             # resolved trades required before Kelly influences sizing

    # --- Exit management ---
    partial_take_r: float = 1.0       # scale out half the position at this R multiple (0 = off)
    max_hold_days: int = 0            # time-stop: close after this many bars if < 1R reached (0 = off)
    manage_exits: bool = False        # LIVE only: actively amend stops / take partials (default OFF)

    # --- Optional auto paper-trading (build a REAL fills-based track record) ---
    # OFF by default. Set PAPER_TRADE=true (repo var/secret) to let the runner submit bracket
    # orders to your PAPER account for fresh High-conviction signals. Refuses on a live account.
    paper_trade: bool = field(default_factory=lambda: _as_bool(os.getenv("PAPER_TRADE"), False))
    paper_max_new_per_run: int = 10  # cap new positions opened in a single run
    paper_max_open: int = 30         # cap total simultaneous open paper positions
    #   NB: the per-order sizer also caps qty at ~90% of available BUYING POWER, so the book
    #   self-limits — it stops opening when buying power runs low, even below these caps.
    paper_risk_pct: float = 0.005    # risk per position (fraction of equity to the stop) — small so many fit
    paper_allow_shorts: bool = False  # shorts off in the current risk-on tape (−4.47% over 133 trades); re-enable in a bear regime
    # Shorts are OFF at the source (not just in the paper book). Diagnostic Jul 2026: 140 shorts won
    # 7.1% at −4.0% expectancy vs longs 56% / +0.88% — they single-handedly dragged the book to
    # breakeven. The scanner surfaces strong-downtrend names as AVOID instead of tradeable shorts.
    # Flip to True (or set ALLOW_SHORTS=true) to re-enable, ideally only in a validated bear regime.
    allow_shorts: bool = field(default_factory=lambda: _as_bool(os.getenv("ALLOW_SHORTS"), False))
    # --- Meta-label P(win): the nightly walk-forward model (meta_model.json) drives live filtering +
    # sizing. OOS validation (466 longs): keeping P(win) >= floor lifts longs 56%->70% win and
    # +0.82%->+1.21% expectancy; the dropped cohort wins only 27%. Sizing by P(win) adds ~+0.2%. ---
    meta_pwin_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("META_PWIN"), True))
    meta_pwin_floor: float = 0.52    # demote fresh BUYs below this P(win) to Watch (balanced ~70% target)
    meta_buy_cap: int = 6            # keep only the top-N fresh BUYs by P(win) per build; rest → Watch

    # --- Partial-profit exits: book part of the position at a near target (T1), then move the stop to
    # breakeven. Diagnostic: far targets get noise-stopped ~60% of the time in the R:R 3-4 dead zone, so
    # taking something off at 1R turns many would-be round-trips into small BOOKED wins. Raises win rate
    # and cuts give-back; costs a little on the runners (half the position rides to the full target). ---
    partial_exit_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("PARTIAL_EXIT"), True))
    partial_exit_r: float = 2.0      # T1 at 2R — de-risks without capping the runners (1R was too early)
    partial_exit_frac: float = 0.5   # fraction of the position booked at T1
    partial_move_stop_be: bool = True  # after T1 fills, move the stop to breakeven on the remainder

    # --- Swing trailing stop: the primary exit for the remainder. Once a trade is up ~1R the stop
    # follows the highest price reached (never loosening), so winners can run 20-40% instead of being
    # cut at a fixed target. Hitting the base target no longer exits — it tightens the trail instead. ---
    swing_trail_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("SWING_TRAIL"), True))
    swing_trail_atr: float = 3.0        # trail distance = N x ATR below the high-water mark
    swing_trail_tight_atr: float = 1.8  # tighter trail once the base target has been exceeded
    swing_trail_activate_r: float = 1.0  # only start trailing after the trade is up this many R
    meta_size_k: float = 2.0         # size tilt slope: mult = 1 + (p_win - 0.5)*k, then clamped
    meta_size_min: float = 0.6       # floor on the P(win) size multiplier
    meta_size_max: float = 1.5       # cap on the P(win) size multiplier
    # Realized-record cutoff: after a manual cleanup/reset, set PAPER_RESET_DATE=YYYY-MM-DD so the
    # realized stats only count round-trips closed on/after that date (keeps manual closes + stale
    # history out of the strategy's record). Empty = count everything (default).
    paper_reset_date: str = field(default_factory=lambda: os.getenv("PAPER_RESET_DATE", "").strip())

    # --- Portfolio risk engine + kill switch (book-level safety overlay) ---
    # The "non-negotiable overlay": per-trade stops protect a single position; THIS protects the
    # whole book. Evaluated every run before any new order. All gated by risk_engine_enabled.
    risk_engine_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("RISK_ENGINE_ENABLED"), True))
    daily_loss_limit_pct: float = 3.0   # halt NEW entries once today's P&L <= -this% of equity
    dd_derisk_pct: float = 8.0          # at this peak-to-now drawdown, halve new-position sizing
    dd_halt_pct: float = 10.0           # at this drawdown, stop opening new positions entirely
    dd_recovery_ladder_enabled: bool = True  # after a drawdown, ease size back 25->50->75->100% on clean profitable runs
    max_position_pct: float = 12.0      # no single position worth more than this % of equity
    portfolio_heat_cap_pct: float = 6.0     # flag/throttle when TOTAL open risk-to-stop exceeds this % of equity
    book_var_daily_sigma: float = 0.02      # assumed per-name 1-day volatility for the parametric open-book VaR
    book_var_diversification: float = 0.8   # correlation haircut on undiversified book VaR (1.0 = no benefit)
    corr_cluster_threshold: float = 0.75    # held names whose returns correlate above this = one bet, not many
    kill_switch_trips: int = 3          # consecutive failed/errored runs before the kill switch flips
    kill_switch_cooldown_runs: int = 3  # clean runs needed to auto-reset the kill switch
    # Losing-trade cooldown (ported from drawdown-circuit-breaker): after a run of consecutive
    # losing closed theses, throttle new risk — the book is clearly out of sync with the tape.
    # Stateless: recomputed from the track record each run, so it self-clears on the next win.
    loss_streak_derisk: int = 3         # consecutive losing trades -> halve new-position sizing
    loss_streak_halt: int = 4           # consecutive losing trades -> stop opening new positions

    # --- Pairs / mean-reversion diversifier (stat-arb on cointegrated spreads) ---
    # Trades the SPREAD between two economically-related liquid names, not direction. Best when
    # the broad tape is trendless. Gated by pairs_enabled; powers the Pairs tab. Fail-silent.
    pairs_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("PAIRS_ENABLED"), True))
    pairs_lookback: int = 90       # bars used for hedge ratio + spread z-score
    pairs_entry_z: float = 2.0     # |z| at/above which the spread is tradable
    pairs_exit_z: float = 0.5      # |z| at/below which to take the pair off (reverted)
    pairs_stop_z: float = 3.0      # |z| beyond which the relationship is treated as broken (stop)
    pairs_min_corr: float = 0.5    # min return correlation for the legs to count as related
    pairs_min_halflife: float = 2.0   # reject pairs that revert faster than this (noise)
    pairs_max_halflife: float = 40.0  # reject pairs that revert slower than this (too slow / drifting)

    # --- Walk-forward / out-of-sample validation (overfitting controls) ---
    # Optimizes the MA pair on each in-sample window, tests on the next unseen window, and reports
    # OOS-vs-IS so the backtest's headline edge can be trusted (or not). Gated; read-only.
    walkforward_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("WALKFORWARD_ENABLED"), True))
    walkforward_folds: int = 4

    # --- Macro regime → exposure (macro CONTROLS exposure; it never directly buys/sells) ---
    # A composite of VIX, yield curve, credit spreads, USD and equity breadth → risk-on/neutral/
    # risk-off, mapped to an exposure multiplier that scales position sizing. Gated; fail-silent.
    macro_regime_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("MACRO_REGIME_ENABLED"), True))
    macro_exposure_min: float = 0.50    # most defensive sizing scalar (deep risk-off)
    macro_exposure_max: float = 1.20    # most aggressive sizing scalar (strong risk-on)
    macro_exposure_base: float = 0.95   # scalar at a neutral composite (score 0)
    macro_exposure_slope: float = 0.30  # how hard the scalar swings with the composite score

    # --- Execution / liquidity gate (microstructure controls EXECUTION) ---
    # Vets whether a trade is practical: enough dollar volume to fill without moving the price.
    # Used as a soft conviction flag + a hard cap on paper sizing vs ADV. Gated; fail-silent.
    liquidity_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("LIQUIDITY_ENABLED"), True))
    min_dollar_volume: float = 5_000_000.0  # skip paper entries below ~$5M/day average turnover
    max_pct_of_adv: float = 0.02            # a single position may be at most ~2% of avg daily $ volume

    # --- Adaptive asset ranking (allocate capital to the best setups, not every signal) ---
    rank_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("RANK_ENABLED"), True))

    # --- Regime-specific weighting (raise the entry bar when the backdrop is hostile) ---
    regime_weighting_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("REGIME_WEIGHTING_ENABLED"), True))

    # --- Meta-signal model (second-opinion accept/reduce/delay/reject on every candidate) ---
    meta_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("META_ENABLED"), True))

    # --- Structured signal output + uncertainty scoring ---
    structured_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("STRUCTURED_ENABLED"), True))

    # --- Adaptive learning: reweight conviction checks by their realised win/loss edge ---
    adaptive_weights_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("ADAPTIVE_WEIGHTS_ENABLED"), True))
    adaptive_min_n: int = 12            # min decided trades per side before a check's weight adapts
    adaptive_retire_edge: float = -15.0  # a check whose pass-vs-fail edge is <= this (pp) and is well-sampled
                                         # is RETIRED (weight->0): it has proven anti-predictive, so it should
                                         # stop inflating conviction. Set to a large negative to disable retirement.

    # --- Adaptive learning: gate a whole DIRECTION the book has proven it can't trade ---
    # If, say, the short book's realised win rate is provably poor, stop surfacing NEW shorts as
    # actionable (demote to Watch) until they earn their way back. Strictly gated + kill-switch.
    adaptive_direction_gate_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("ADAPTIVE_DIRECTION_GATE"), True))
    adaptive_direction_min_n: int = 25       # min decided trades in a direction before it can be gated
    adaptive_direction_winrate: float = 35.0  # realised win% at/below which that direction is suppressed

    # --- No-trade intelligence layer (sit on your hands when conditions are poor) ---
    notrade_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("NOTRADE_ENABLED"), True))
    notrade_vix_block: float = 36.0     # VIX above this halts NEW entries (panic tape)
    notrade_perf_min_n: int = 25        # min resolved trades before model-performance can veto
    notrade_perf_winrate: float = 35.0  # below this recent win% -> stand down (deteriorating edge)
    timing_gate_enabled: bool = True    # O'Neil timing: a confirmed correction blocks new longs (FTD needed to re-arm)
    dir_gate_probation_new_setups: bool = True  # let a validated new setup (parabolic short) trade despite the blanket dir gate

    # --- Backtest realism (applied to every backtest so edges are net of costs) ---
    slippage_bps: float = 5.0          # modeled slippage per fill (5 bps = 0.05%); ~0.1% round trip
    commission_per_trade: float = 0.0  # per-fill commission (Alpaca = $0; set for other brokers)

    # --- Risk management ---
    starting_cash: float = 100_000.0
    risk_per_trade: float = 0.02     # fraction of equity risked per position
    # Evidence-based (diagnostic Jul 2026): momentum longs win 67% when NOT extended vs 40% when
    # chasing — demote extended fresh BUYs to Watch (buy bases/pullbacks, not rips).
    extension_gate_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("EXTENSION_GATE"), True))
    # "Calm enough?" longs win 60% vs 15% when too jumpy — demote fresh BUYs on too-volatile names.
    volatility_gate_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("VOLATILITY_GATE"), True))
    # A tight stop paired with a far (3-4R) target gets shaken out by noise before the target is
    # reached (our data: 19% hit / 70% stopped). When R:R exceeds the cap, WIDEN the stop to give
    # room (bounded by ATR) and hold $-risk constant by trimming size — rather than cutting targets.
    rr_stop_widen_enabled: bool = field(default_factory=lambda: _as_bool(os.getenv("RR_STOP_WIDEN"), True))
    rr_stop_widen_cap: float = 3.0        # widen the stop so R:R lands at ~this when it would exceed it
    rr_stop_widen_max_atr: float = 3.5    # never widen the stop beyond this * ATR
    stop_loss_pct: float = 0.05      # 5% below entry
    # SWING REBUILD (Aug 2026): the old 15% ceiling guillotined every winner — the top 10 wins were ALL
    # exactly 15.0% and none exceeded 20%, leaving a payoff ratio of just 1.08 (avg win +5.11% vs avg
    # loss -4.74%). Raised so winners can actually pay for the losers; the trailing stop (below) is now
    # the real exit, with the target acting as a "start trailing tighter" trigger rather than a hard cap.
    take_profit_pct: float = 0.30    # absolute CEILING on the base target (never target more than this)
    target_swing_lookback: int = 60  # bars used to find the nearest structural resistance/support
    target_atr_reach: float = 12.0   # volatility cap: a base target should be within ~Nx ATR (swing move)
    max_positions: int = 5
    atr_period: int = 14             # ATR lookback for volatility-based stop
    atr_stop_mult: float = 2.0       # ATR-based stop = entry - mult * ATR

    # --- Optional AI analyst (Anthropic). Leave key blank to disable. ---
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "claude-haiku-4-5-20251001"))

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    # --- Optional IBKR data (Client Portal Web API via an IBeam gateway). OFF by default. ---
    # Read-only data enrichment; never logs in / trades. See docs/IBKR_INTEGRATION.md.
    ibkr_enabled: bool = field(default_factory=lambda: os.getenv("IBKR_ENABLED", "").lower() == "true")
    ibkr_gateway_url: str = field(default_factory=lambda: os.getenv("IBKR_GATEWAY_URL", "").rstrip("/"))
    ibkr_account_id: str = field(default_factory=lambda: os.getenv("IBKR_ACCOUNT_ID", ""))
    ibkr_timeout: int = field(default_factory=lambda: int(os.getenv("IBKR_TIMEOUT", "12")))

    # --- Optional live-quote proxy (Cloudflare Worker URL). Blank = disabled. ---
    live_quotes_url: str = field(default_factory=lambda: os.getenv("LIVE_QUOTES_URL", "").rstrip("/"))

    # --- Optional research feeds (free keys). Blank = that section is skipped. ---
    finnhub_api_key: str = field(default_factory=lambda: os.getenv("FINNHUB_API_KEY", "").strip())
    fred_api_key: str = field(default_factory=lambda: os.getenv("FRED_API_KEY", "").strip())
    research_top: int = 25   # fetch analyst/fundamentals for the top N shown (rate-limit budget)

    def validate_for_live(self) -> None:
        if not self.api_key or not self.secret_key:
            raise RuntimeError(
                "ALPACA_API_KEY / ALPACA_SECRET_KEY not set. "
                "Copy .env.example to .env and fill in your PAPER keys."
            )


CONFIG = Config()
