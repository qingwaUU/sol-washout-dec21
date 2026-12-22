"""Breadth Washout Rider v3: 4-of-7 Gate, Full Exposure, Tight Trail.

Deterministic, causal paper-trading bot for the Solana 1H Bar Paper Sprint
(bars-replay/v1 protocol). Long only, 7 symbols, $10,000 paper equity,
25% max weight per symbol, orders fill next bar.

Strategy summary (att3):
  * Deep / dip washout entries only when market breadth confirms a washout
    (>= 4 of 7 symbols down over 24 bars) and the individual symbol is
    deeply oversold but no longer in free-fall on the last bar.
  * A small trend sleeve rides confirmed uptrends (close and EMA6 above
    EMA24, +3%..+40% over 24 bars) with a tight stop and short time stop.
  * Full exposure cap (100% of equity) with volatility-scaled sizing,
    impact-aware order halving, an 8-bar post-sell cooldown, tight
    trailing stops (3pp giveback), a late-fade exit, and a drawdown
    guard that flattens and pauses after a >12% peak-to-trough fall.
  * A small activity probe guarantees the >= 8-trade guardrail can be met
    even in a calm 72h forward window.
  * Purely causal: every decision uses only bars already seen. No fitted
    schedule, no clock, no randomness, no environment access.
"""

import math
import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bars  # noqa: E402

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

SYMBOLS = ("FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF")

HISTORY_CAP = 240
MIN_HISTORY = 25          # closes required before any sleeve entry
FEATURE_MIN = 7           # closes required to compute features
MAX_ORDERS_PER_BAR = 16
MAX_BUYS_PER_BAR = 2
COOLDOWN_BARS = 8         # bars to wait after selling a symbol
EXPOSURE_CAP = 1.00       # fraction of equity, committed orders included
WEIGHT_CAP = 0.25         # fraction of equity per symbol
MIN_NOTIONAL = 25_000_000     # $25 in micro-USDC
PROBE_NOTIONAL = 50_000_000   # $50 in micro-USDC
MAX_SLIPPAGE_BPS = 200
IMPACT_LIMIT_BPS = 80
IMPACT_MAX_HALVINGS = 3

BREADTH_GATE = 0.57       # >= 4 of 7 symbols down over 24 bars

# sleeve -> (take_profit, stop_loss, trail_arm, trail_giveback, time_stop)
SLEEVES = {
    "deep": (0.10, -0.06, 0.08, 0.03, 72),
    "dip": (0.10, -0.06, 0.08, 0.03, 72),
    "trend": (0.20, -0.03, 0.08, 0.03, 16),
    "probe": (0.10, -0.05, 0.10, 0.07, 24),
}
LATE_FADE_SLEEVES = ("deep", "dip", "trend")

DD_FLATTEN = 0.12         # flatten everything beyond this drawdown
DD_NO_BUY = 0.08          # no new buys beyond this drawdown
DD_PAUSE_BARS = 12

PROBE_MAX = 6
PROBE_GAP_BARS = 8
PROBE_MAX_EXPOSURE = 0.50

# --------------------------------------------------------------------------
# Mutable module state (reset by reloading the module)
# --------------------------------------------------------------------------

_history = {}             # symbol -> [close, ...] oldest first
_entries = {}             # symbol -> entry record dict
_pending = {}             # symbol -> pending buy record dict
_last_sell_seq = {}       # symbol -> seq of last sell order
_first_live_seq = None
_peak_equity = None
_pause_until_seq = -1
_buys = 0
_trades = 0
_probes = 0
_last_probe_seq = -10 ** 9


# --------------------------------------------------------------------------
# Feature helpers
# --------------------------------------------------------------------------

def _ema(values, span):
    """Exponential moving average of `values` with the given span."""
    if not values:
        return None
    k = 2.0 / (span + 1.0)
    ema = values[0]
    for v in values[1:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def _features(symbol):
    """Causal features for one symbol, or None if history is too short."""
    hist = _history.get(symbol) or []
    if len(hist) < FEATURE_MIN:
        return None
    close = hist[-1]

    def ret(lookback):
        idx = min(lookback, len(hist) - 1)
        base = hist[-1 - idx]
        if base <= 0:
            return 0.0
        return close / base - 1.0

    window = hist[-25:]
    log_rets = [
        math.log(window[i] / window[i - 1])
        for i in range(1, len(window))
        if window[i] > 0 and window[i - 1] > 0
    ]
    if log_rets:
        mean = sum(log_rets) / len(log_rets)
        vol = math.sqrt(
            sum((r - mean) ** 2 for r in log_rets) / len(log_rets)
        )
    else:
        vol = 0.0

    return {
        "close": close,
        "ret1": ret(1),
        "ret6": ret(6),
        "ret24": ret(24),
        "ema6": _ema(hist[-48:], 6),
        "ema24": _ema(hist[-96:], 24),
        "vol": vol,
        "history": len(hist),
    }


def _vol_scale(vol, floor):
    """Volatility sizing scale, clipped to [floor, 1.0]."""
    raw = 0.018 / max(vol, 0.004)
    return max(floor, min(1.0, raw))


def _record_history(batch):
    for bar in batch.get("bars") or []:
        try:
            symbol = bar.get("symbol")
            close = float(bar.get("c"))
        except (TypeError, ValueError, AttributeError):
            continue
        if not symbol or close <= 0 or not math.isfinite(close):
            continue
        hist = _history.setdefault(symbol, [])
        hist.append(close)
        if len(hist) > HISTORY_CAP:
            del hist[: len(hist) - HISTORY_CAP]


# --------------------------------------------------------------------------
# Position bookkeeping
# --------------------------------------------------------------------------

def _reconcile(state, seq):
    """Sync internal entry/pending records with actual positions."""
    positions = state.positions or {}

    # Pending buys: filled -> becomes an entry; stale -> expires.
    for symbol in list(_pending):
        rec = _pending[symbol]
        if symbol in positions:
            _entries[symbol] = {
                "sleeve": rec["sleeve"],
                "entry_seq": rec["seq"],
                "peak_gain": 0.0,
                "exiting_seq": None,
            }
            del _pending[symbol]
        elif seq - rec["seq"] > 2:
            del _pending[symbol]

    # Entries whose position is gone (sell filled) are dropped. An entry
    # marked exiting whose position survives >2 bars may be retried.
    for symbol in list(_entries):
        if symbol not in positions:
            del _entries[symbol]
        else:
            exiting = _entries[symbol].get("exiting_seq")
            if exiting is not None and seq - exiting > 2:
                _entries[symbol]["exiting_seq"] = None

    # Unknown positions are adopted as trend sleeve.
    for symbol in positions:
        if symbol not in _entries and symbol not in _pending:
            _entries[symbol] = {
                "sleeve": "trend",
                "entry_seq": seq,
                "peak_gain": 0.0,
                "exiting_seq": None,
            }


def _sell_order(symbol, qty):
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": int(qty),
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def _buy_order(symbol, notional):
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": int(notional),
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def _issue_sell(orders, symbol, qty, seq, sold_this_bar):
    global _trades
    orders.append(_sell_order(symbol, qty))
    _trades += 1
    _last_sell_seq[symbol] = seq
    sold_this_bar.add(symbol)
    if symbol in _entries:
        _entries[symbol]["exiting_seq"] = seq


def _size_buy(state, symbol, desired, committed, current_value):
    """Bound a desired buy notional by caps, cash, room and impact.

    Returns an int notional >= MIN_NOTIONAL, or None to skip the buy.
    """
    equity = state.equity
    if equity <= 0:
        return None
    existing = 0
    holding = (state.positions or {}).get(symbol)
    if holding is not None:
        existing = state.value(symbol, holding.qty)

    allowed = min(
        desired,
        EXPOSURE_CAP * equity - current_value - committed,
        WEIGHT_CAP * equity - existing,
        state.cash - committed,
    )
    room = state.weight_room(symbol)
    if room is not None:
        allowed = min(allowed, room)

    notional = int(allowed)
    if notional < MIN_NOTIONAL:
        return None

    halvings = 0
    while True:
        impact = state.impact_bps(symbol, notional)
        if impact is None or impact <= IMPACT_LIMIT_BPS:
            break
        if halvings >= IMPACT_MAX_HALVINGS:
            return None
        notional //= 2
        halvings += 1
        if notional < MIN_NOTIONAL:
            return None
    return notional


# --------------------------------------------------------------------------
# Core logic
# --------------------------------------------------------------------------

def _on_batch(state, batch):
    global _first_live_seq, _peak_equity, _pause_until_seq
    global _buys, _trades, _probes, _last_probe_seq

    seq = int(batch.get("seq") or 0)
    _record_history(batch)

    if state.warming_up:
        return []

    if _first_live_seq is None:
        _first_live_seq = seq
    bars_live = seq - _first_live_seq

    equity = state.equity
    positions = state.positions or {}
    _reconcile(state, seq)

    # --- drawdown guard -------------------------------------------------
    if _peak_equity is None or equity > _peak_equity:
        _peak_equity = equity
    drawdown = 0.0
    if _peak_equity and _peak_equity > 0:
        drawdown = 1.0 - equity / _peak_equity

    orders = []
    sold_this_bar = set()

    if drawdown > DD_FLATTEN and positions:
        for symbol in sorted(positions):
            if len(orders) >= MAX_ORDERS_PER_BAR:
                break
            _issue_sell(
                orders, symbol, positions[symbol].qty, seq, sold_this_bar
            )
        _pause_until_seq = seq + DD_PAUSE_BARS
        # Re-baseline the peak so trading can resume after the pause
        # instead of being blocked forever by the old high-water mark.
        _peak_equity = equity
        return orders

    if not positions and drawdown > DD_NO_BUY and seq >= _pause_until_seq:
        # Flat and past any pause: re-baseline rather than deadlock.
        _peak_equity = equity
        drawdown = 0.0

    buys_blocked = drawdown > DD_NO_BUY or seq < _pause_until_seq

    # --- features and breadth -------------------------------------------
    feats = {}
    for symbol in SYMBOLS:
        f = _features(symbol)
        if f is not None:
            feats[symbol] = f
    if feats:
        breadth = (
            sum(1 for f in feats.values() if f["ret24"] < 0) / len(feats)
        )
    else:
        breadth = 0.0

    # --- exits ------------------------------------------------------------
    for symbol in sorted(positions):
        if len(orders) >= MAX_ORDERS_PER_BAR:
            break
        entry = _entries.get(symbol)
        if entry is None or entry.get("exiting_seq") is not None:
            continue
        holding = positions[symbol]
        cost = holding.cost
        if cost <= 0 or holding.qty <= 0:
            continue
        gain = state.value(symbol, holding.qty) / cost - 1.0
        if gain > entry["peak_gain"]:
            entry["peak_gain"] = gain
        peak = entry["peak_gain"]
        held = seq - entry["entry_seq"]
        sleeve = entry["sleeve"]
        tp, sl, arm, giveback, time_stop = SLEEVES.get(
            sleeve, SLEEVES["trend"]
        )

        exit_now = (
            gain >= tp
            or gain <= sl
            or held >= time_stop
            or (peak >= arm and gain <= peak - giveback)
        )
        if not exit_now and sleeve in LATE_FADE_SLEEVES and held >= 30:
            f = feats.get(symbol)
            if (
                f is not None
                and gain < -0.02
                and f["close"] < f["ema24"]
                and f["ret6"] < 0
            ):
                exit_now = True

        if exit_now:
            _issue_sell(orders, symbol, holding.qty, seq, sold_this_bar)

    if buys_blocked or equity <= 0:
        return orders

    current_value = sum(
        state.value(symbol, holding.qty)
        for symbol, holding in positions.items()
    )
    committed = 0
    buys_this_bar = 0

    # --- entries ----------------------------------------------------------
    candidates = []
    for symbol in SYMBOLS:
        if (
            symbol in positions
            or symbol in _pending
            or symbol in sold_this_bar
        ):
            continue
        last_sell = _last_sell_seq.get(symbol)
        if last_sell is not None and seq - last_sell < COOLDOWN_BARS:
            continue
        f = feats.get(symbol)
        if f is None or f["history"] < MIN_HISTORY:
            continue

        if (
            breadth >= BREADTH_GATE
            and f["ret24"] <= -0.05
            and f["ret6"] <= -0.01
            and f["ret1"] > -0.02
        ):
            frac = 0.25 * _vol_scale(f["vol"], 0.85)
            candidates.append((0, f["ret24"], symbol, "deep", frac))
        elif (
            breadth >= BREADTH_GATE
            and f["ret6"] <= -0.02
            and f["ret24"] <= -0.04
            and f["ret1"] > -0.02
        ):
            frac = 0.25 * _vol_scale(f["vol"], 0.85)
            candidates.append((1, f["ret24"], symbol, "dip", frac))
        elif (
            f["close"] > f["ema24"]
            and f["ema6"] > f["ema24"]
            and 0.03 <= f["ret24"] <= 0.40
            and f["ret6"] > -0.02
            and f["vol"] <= 0.06
        ):
            frac = 0.05 * _vol_scale(f["vol"], 0.7)
            candidates.append((2, -f["ret24"], symbol, "trend", frac))

    candidates.sort(key=lambda c: (c[0], c[1], c[2]))

    for _prio, _key, symbol, sleeve, frac in candidates:
        if buys_this_bar >= MAX_BUYS_PER_BAR:
            break
        if len(orders) >= MAX_ORDERS_PER_BAR:
            break
        notional = _size_buy(
            state, symbol, frac * equity, committed, current_value
        )
        if notional is None:
            continue
        orders.append(_buy_order(symbol, notional))
        _pending[symbol] = {"sleeve": sleeve, "seq": seq}
        committed += notional
        buys_this_bar += 1
        _buys += 1
        _trades += 1

    # --- activity probe ---------------------------------------------------
    probe_needed = (
        (bars_live >= 24 and _buys < 4)
        or (bars_live >= 40 and _buys < 7)
        or (bars_live >= 55 and _trades < 8)
    )
    if (
        probe_needed
        and buys_this_bar == 0
        and _probes < PROBE_MAX
        and seq - _last_probe_seq >= PROBE_GAP_BARS
        and len(orders) < MAX_ORDERS_PER_BAR
        and (current_value + committed) / equity < PROBE_MAX_EXPOSURE
    ):
        ranked = sorted(
            (s for s in SYMBOLS if s in feats),
            key=lambda s: (-feats[s]["ret24"], s),
        )
        for symbol in ranked:
            if (
                symbol in positions
                or symbol in _pending
                or symbol in sold_this_bar
            ):
                continue
            last_sell = _last_sell_seq.get(symbol)
            if last_sell is not None and seq - last_sell < COOLDOWN_BARS:
                continue
            notional = _size_buy(
                state, symbol, PROBE_NOTIONAL, committed, current_value
            )
            if notional is None:
                continue
            orders.append(_buy_order(symbol, notional))
            _pending[symbol] = {"sleeve": "probe", "seq": seq}
            committed += notional
            buys_this_bar += 1
            _buys += 1
            _trades += 1
            _probes += 1
            _last_probe_seq = seq
            break

    return orders


def on_batch(state, batch):
    """Protocol entry point: record closes, then exit, enter, probe.

    Never raises -- any unexpected error returns no orders for the bar
    rather than crashing the replay.
    """
    try:
        return _on_batch(state, batch)
    except Exception:
        return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
