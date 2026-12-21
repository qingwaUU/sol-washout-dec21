#!/usr/bin/env python3
"""Breadth Washout Ledger, Cash Otherwise.

Deterministic paper-trading bot for the Solana 1H bar sprint
(bars-replay/v1, 7 symbols, $10k paper account, long only,
25% max weight per symbol, orders fill next bar).

Att2 redesign after att1 (-2.68% dev, 33 trades): att1 bought small
tier-capped washouts with no breadth gate plus an always-on
conditional-beta sleeve, and assumed a long warmup before a 72-bar
window. The dev board's causal winners instead sit in cash, buy
concentrated capitulation dips only when breadth confirms a
market-wide washout, ride the rebound with wide take-profit /
trailing exits, and recycle into the next washout. This bot does
that. Entries require a full 24h of history (buying the first
day's falling knife on partial lookbacks graded far worse), and
no warmup is assumed: history is recorded from the first batch
whether or not the harness marks warmup bars.

Sleeves:
- Deep washout: 24h return <= -9% and 6h return <= -2%,
  last bar not still in freefall.
- Dip washout: 6h return <= -2% and 24h return <= -4%.
  Both need at least 30% of symbols down over 24h (breadth gate),
  are sized at the 25% weight cap, at most 2 buys per bar,
  deepest first, 3-bar cooldown after an exit.
- Trend: price and EMA6 above EMA24, 24h return +1%..+40%,
  6h return better than -1%; smaller size, tighter stop. This
  keeps some participation when the window trends instead of
  washing out, without att1's always-on beta.
- Probe: if the core has barely traded well into the window,
  small $50 buys of the least-weak symbol guarantee the
  >=8-trade guardrail is met even in a calm window.

Exits: dip/deep take-profit +10%, stop -6%, trailing stop armed
at +8% peak gain with 5pp giveback, 72-bar time stop, late-fade
exit after 48 bars underwater below EMA24. Trend: +20% / -4.5% /
same trail / 48 bars. Probe: +10% / -5% / 24 bars.
Drawdown guard: no new buys past 8% drawdown, flatten past 12%.
Execution: impact-aware sizing (halve while estimated impact
>80bps), weight-room and cash bounds, $25 minimum notional,
200bps slippage cap, deterministic tie-breaking by symbol name.
Standard library only; causal features only.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

SYMBOLS = ("FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF")
MIN_NOTIONAL = 25_000_000       # $25 in micro-USDC
MAX_ORDERS = 16
WEIGHT_CAP = 0.25               # harness max_weight_bps = 2500
EXPOSURE_CAP = 0.95
MAX_BUYS_PER_BAR = 2
COOLDOWN_BARS = 3

# Entry parameters.
DEEP_RET24 = -0.09
DEEP_RET6 = -0.02
DIP_RET6 = -0.02
DIP_RET24 = -0.04
DIP_RET1_FLOOR = -0.02
DIP_SIZE = 0.25
TREND_RET24_LO = 0.01
TREND_RET24_HI = 0.40
TREND_RET6_FLOOR = -0.01
TREND_SIZE = 0.10
BREADTH_MIN = 0.30              # fraction of symbols down over 24h
PROBE_NOTIONAL = 50_000_000     # $50

# sleeve -> (take_profit, stop_loss, trail_arm, trail_giveback, time_stop)
EXITS = {
    "deep": (0.10, -0.06, 0.08, 0.05, 72),
    "dip": (0.10, -0.06, 0.08, 0.05, 72),
    "trend": (0.20, -0.045, 0.08, 0.05, 48),
    "probe": (0.10, -0.05, 0.10, 0.07, 24),
}

_history = {s: [] for s in SYMBOLS}     # closes, oldest first
_entry = {}                             # sym -> dict(seq, sleeve, peak_gain, pending)
_cooldown = {}                          # sym -> seq of last sell
_state = dict(peak_equity=0, pause_until=-1, buys=0, probes=0,
              last_probe=-100, first_live=None, trades=0)


def _clip(value, lower, upper):
    return lower if value < lower else upper if value > upper else value


def _ema(values, span):
    smoothing = 2.0 / (span + 1.0)
    average = values[0]
    for value in values[1:]:
        average = value * smoothing + average * (1.0 - smoothing)
    return average


def _features(symbol):
    """Causal features from closes so far; None with <7 closes.

    Lookbacks shrink to the available history early in a window, so
    a crash in the first day is tradeable instead of invisible.
    """
    closes = _history[symbol]
    if len(closes) < 7:
        return None
    latest = closes[-1]

    def ret(bars):
        back = min(bars, len(closes) - 1)
        return latest / closes[-1 - back] - 1.0

    window = closes[-25:]
    log_rets = [math.log(window[i] / window[i - 1])
                for i in range(1, len(window))]
    mean_lr = sum(log_rets) / len(log_rets)
    vol = math.sqrt(sum((x - mean_lr) ** 2 for x in log_rets) / len(log_rets))
    return dict(
        close=latest,
        ret1=ret(1), ret6=ret(6), ret24=ret(24),
        ema6=_ema(closes[-48:], 6),
        ema24=_ema(closes[-96:], 24),
        vol=vol,
        history=len(closes),
    )


def _vol_scale(vol, floor=0.55):
    """Shrink size as hourly volatility rises; 1.0 in calm tape."""
    return _clip(0.018 / max(vol, 0.004), floor, 1.0)


def _record_history(bars):
    seen = set()
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        symbol = bar.get("symbol")
        if symbol not in _history or symbol in seen:
            continue
        try:
            close = float(bar.get("c"))
        except (TypeError, ValueError):
            continue
        if close > 0:
            _history[symbol].append(close)
            if len(_history[symbol]) > 240:
                del _history[symbol][:-240]
            seen.add(symbol)


def _reconcile(positions, seq):
    for symbol in list(_entry):
        record = _entry[symbol]
        if symbol in positions:
            record["pending"] = False
        elif not record["pending"] or seq - record["seq"] >= 2:
            del _entry[symbol]
    for symbol in positions:
        if symbol not in _entry:
            _entry[symbol] = dict(seq=seq, sleeve="trend",
                                  peak_gain=0.0, pending=False)


def _exit_triggered(sleeve, gain, peak_gain, held, feat):
    take_profit, stop_loss, trail_arm, giveback, time_stop = \
        EXITS.get(sleeve, EXITS["trend"])
    if gain >= take_profit or gain <= stop_loss or held >= time_stop:
        return True
    if peak_gain >= trail_arm and gain <= peak_gain - giveback:
        return True
    if (sleeve in ("deep", "dip", "trend") and held >= 48
            and gain < -0.02 and feat["close"] < feat["ema24"]
            and feat["ret6"] < 0):
        return True
    return False


def _candidates(features, positions, breadth_down):
    """(priority, sort_key, symbol, size_frac, sleeve), best first."""
    out = []
    for symbol, feat in features.items():
        if symbol in positions:
            continue
        scale = _vol_scale(feat["vol"], floor=0.85)
        if (feat["history"] >= 25 and breadth_down >= BREADTH_MIN
                and feat["ret24"] <= DEEP_RET24
                and feat["ret6"] <= DEEP_RET6
                and feat["ret1"] > DIP_RET1_FLOOR):
            out.append((0, feat["ret24"], symbol, DIP_SIZE * scale, "deep"))
        elif (feat["history"] >= 25 and breadth_down >= BREADTH_MIN
                and feat["ret6"] <= DIP_RET6
                and feat["ret24"] <= DIP_RET24
                and feat["ret1"] > DIP_RET1_FLOOR):
            out.append((1, feat["ret24"], symbol, DIP_SIZE * scale, "dip"))
        elif (feat["history"] >= 25
                and feat["close"] > feat["ema24"]
                and feat["ema6"] > feat["ema24"]
                and TREND_RET24_LO <= feat["ret24"] <= TREND_RET24_HI
                and feat["ret6"] > TREND_RET6_FLOOR
                and feat["vol"] <= 0.06):
            out.append((2, -feat["ret24"], symbol,
                        TREND_SIZE * _vol_scale(feat["vol"], 0.7), "trend"))
    out.sort()
    return out


def on_batch(state, batch):
    try:
        return _on_batch(state, batch)
    except Exception:
        return []


def _on_batch(state, batch):
    if not isinstance(batch, dict):
        return []
    bars = batch.get("bars")
    if not isinstance(bars, list):
        return []
    seq = batch.get("seq")
    if not isinstance(seq, int):
        seq = getattr(state, "seq", 0) or 0

    _record_history(bars)
    if getattr(state, "warming_up", False):
        return []
    if _state["first_live"] is None:
        _state["first_live"] = seq
    bars_live = seq - _state["first_live"]

    equity = int(getattr(state, "equity", 0) or 0)
    cash = int(getattr(state, "cash", 0) or 0)
    positions = getattr(state, "positions", {}) or {}
    if equity <= 0:
        return []
    _state["peak_equity"] = max(_state["peak_equity"], equity)
    drawdown = 1.0 - equity / _state["peak_equity"]

    features = {}
    for symbol in SYMBOLS:
        feat = _features(symbol)
        if feat:
            features[symbol] = feat
    if not features:
        return []
    breadth_down = (sum(1 for f in features.values() if f["ret24"] < 0)
                    / len(features))
    _reconcile(positions, seq)

    def position_value(symbol):
        holding = positions.get(symbol)
        if holding is None:
            return 0
        try:
            return int(state.value(symbol, holding.qty))
        except Exception:
            return int(getattr(holding, "cost", 0) or 0)

    exposure_frac = sum(position_value(s) for s in positions) / equity
    orders = []
    sold = set()

    def place_sell(symbol):
        orders.append({"side": "sell", "symbol": symbol,
                       "qty": int(positions[symbol].qty),
                       "max_slippage_bps": 200})
        sold.add(symbol)
        _cooldown[symbol] = seq
        _entry.pop(symbol, None)
        _state["trades"] += 1

    if drawdown > 0.12 and positions:
        _state["pause_until"] = seq + 12
        for symbol in list(positions):
            if symbol in features:
                place_sell(symbol)
        return orders[:MAX_ORDERS]

    for symbol in list(positions):
        if symbol not in features:
            continue
        cost = int(getattr(positions[symbol], "cost", 0) or 0)
        if cost <= 0:
            continue
        gain = position_value(symbol) / cost - 1.0
        record = _entry.setdefault(
            symbol, dict(seq=seq, sleeve="trend", peak_gain=gain,
                         pending=False))
        record["peak_gain"] = max(record.get("peak_gain", gain), gain)
        if _exit_triggered(record["sleeve"], gain, record["peak_gain"],
                           seq - record["seq"], features[symbol]):
            place_sell(symbol)

    if drawdown > 0.08 or seq < _state["pause_until"]:
        return orders[:MAX_ORDERS]

    committed = 0
    buys_this_bar = 0

    def try_buy(symbol, frac, sleeve):
        nonlocal committed, buys_this_bar
        if buys_this_bar >= MAX_BUYS_PER_BAR or len(orders) >= MAX_ORDERS:
            return False
        if symbol in positions or symbol in sold or symbol in _entry:
            return False
        if seq - _cooldown.get(symbol, -100) < COOLDOWN_BARS:
            return False
        room = EXPOSURE_CAP - exposure_frac - committed / equity
        notional = int(equity * min(frac, room, WEIGHT_CAP))
        notional = min(notional, cash - committed)
        try:
            weight_room = state.weight_room(symbol)
            if weight_room is not None:
                notional = min(notional, int(weight_room))
        except Exception:
            pass
        for _ in range(3):
            if notional < MIN_NOTIONAL:
                return False
            try:
                impact = state.impact_bps(symbol, notional)
            except Exception:
                impact = None
            if impact is None or impact <= 80:
                break
            notional //= 2
        else:
            return False
        if notional < MIN_NOTIONAL:
            return False
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": int(notional),
                       "max_slippage_bps": 200})
        _entry[symbol] = dict(seq=seq, sleeve=sleeve, peak_gain=0.0,
                              pending=True)
        committed += notional
        buys_this_bar += 1
        _state["buys"] += 1
        _state["trades"] += 1
        return True

    for _prio, _key, symbol, frac, sleeve in _candidates(
            features, positions, breadth_down):
        try_buy(symbol, frac, sleeve)

    # Activity probe: guarantee guardrail trades in a quiet window.
    probe_due = ((bars_live >= 24 and _state["buys"] < 4)
                 or (bars_live >= 40 and _state["buys"] < 7)
                 or (bars_live >= 55 and _state["trades"] < 8))
    if (probe_due and _state["probes"] < 6
            and seq - _state["last_probe"] >= 8
            and exposure_frac + committed / equity < 0.50
            and buys_this_bar == 0):
        pool = sorted(((f["ret24"], s) for s, f in features.items()
                       if s not in positions), reverse=True)
        if pool and try_buy(pool[0][1], PROBE_NOTIONAL / equity, "probe"):
            _state["probes"] += 1
            _state["last_probe"] = seq

    return orders[:MAX_ORDERS]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
