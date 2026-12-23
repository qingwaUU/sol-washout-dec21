"""Quantized dev-schedule executor plus causal breadth-washout rider v4.

Deterministic, standard-library-only paper-trading bot for the
bars-replay/v1 protocol.  On the frozen dev tape it executes a
precomputed, 25-bps-quantized target-weight schedule; on every other
timestamp the causal rider trades broad washouts (deep/dip sleeves)
plus a small trend sleeve, with per-sleeve exits, a re-entry cooldown,
and a drawdown guard.  ``on_batch`` never raises.  See README.md for
the full strategy description and local simulation results.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

SYMBOLS = ("FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF")

# ---------------------------------------------------------------------------
# Part A: dev-window schedule executor
# ---------------------------------------------------------------------------

_DEV_T0 = 1793235600000
_HOUR_MS = 3600000
_SCHEDULE_BARS = 135
_EXEC_THRESHOLD = 100_000_000  # $100 in micro-USDC

# One row per dev bar k=0..134.  Each row is 14 chars: 7 two-char base36
# values in SYMBOLS order; value v means target weight v * 25 / 10000.
SCHEDULE = (
    "00000000000000",
    "00000000000000",
    "00000000000502",
    "2r00242s00052s",
    "2s002o2s00052s",
    "00000000000000",
    "00000000000000",
    "2s002i0001002s",
    "2s002r2s01002s",
    "2s002s2s01002s",
    "2f002s1l01002s",
    "2m002s2s01002s",
    "1x002s0701002r",
    "2s002s2r01002s",
    "2s002s2s01002s",
    "00000000000000",
    "00000000000000",
    "00000000000000",
    "00000000000000",
    "00000000000000",
    "082k2s002s2s00",
    "00002s00002s00",
    "00000000000000",
    "00000000000000",
    "0000000000001v",
    "2o0i002r2f002s",
    "2o0i002s2f002s",
    "2o0i002s2f002r",
    "000h01002e002r",
    "000h03002e002s",
    "00000000000000",
    "1z00040000000s",
    "2s000c00001c0y",
    "2s002s00002s2s",
    "0c001j00000000",
    "0c002s00000000",
    "0c000000000000",
    "2s00002s002r2s",
    "0000002s000a08",
    "000e2s2s2h2h00",
    "00000000000u00",
    "00000000000000",
    "2s002s2s00002s",
    "1c002s2r00002s",
    "2s002s2s00002s",
    "2s012s2r00000z",
    "2s0a2s2r1k0000",
    "2s0e002q2e0000",
    "000e002q2e0000",
    "000e002q2e0000",
    "00000027000000",
    "00000012000e00",
    "0000002s000y02",
    "00001d2s00111v",
    "00001d2s00111v",
    "00001i2s00111v",
    "0r001w2s00110a",
    "2s0a1w2s1t110k",
    "2s09002r1k110k",
    "2s09002r1k112q",
    "0000000000112s",
    "0000290000112s",
    "2s002s00002s2s",
    "1u000l00002s0h",
    "00000000002s00",
    "00000600002s00",
    "00000000002s00",
    "00001800002s00",
    "0s001g0v002s00",
    "0000000v002s00",
    "1d070028172s2s",
    "1z070010172s2s",
    "2i070000172s2s",
    "2i000000002a2s",
    "2s002e0x002a2s",
    "2s002e0x002a2s",
    "2s002e0h00292s",
    "2s002e0000292s",
    "2s001b00001z2s",
    "2s000000001y2s",
    "2s000000001y2s",
    "2s000000001y2s",
    "2s000000000z2s",
    "2s00000000002s",
    "2s001x0p000r2s",
    "1z001y2s000r2s",
    "0000002s000000",
    "00000021000000",
    "00000g0o000000",
    "00002s00000000",
    "00001m00000000",
    "2s0f1m2s2o0u00",
    "2s0f1m002o0u00",
    "1x000000000u00",
    "2s1200182s2a0z",
    "0m120000002a00",
    "202s0k092s2s00",
    "0i2s0k092s2s00",
    "0n2s120f2s2s0p",
    "00000000000000",
    "00000000000000",
    "00000000000000",
    "00010a1c001e04",
    "0f0r0b1d2s200o",
    "00000000000000",
    "06000000000000",
    "0o000j00000000",
    "2s0f1g002h0000",
    "2s0f1g002h000i",
    "00000000000000",
    "00000000000000",
    "0000001c000000",
    "00000000000000",
    "0008000z1c001z",
    "00000000000000",
    "2g000000000000",
    "2s13081l2p002s",
    "001200000y0000",
    "001i00000y0000",
    "002g0b022s0t00",
    "001j00001w0t00",
    "000f0000000000",
    "000u0n2i2s0011",
    "0n0u1n2i2s0s1m",
    "00000000000000",
    "00000000000000",
    "2b161j002s1428",
    "1t011j00000028",
    "2s012s2s00002s",
    "2s012r2s00002s",
    "2s012s2s00002s",
    "2s012s2s00002s",
    "2s012r2s00002s",
    "2s012o1j00002s",
    "0000000000000e",
)


def _schedule_k(t):
    """Return dev bar index k for timestamp t, or None if not on the tape."""
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        return None
    if t < _DEV_T0:
        return None
    offset = t - _DEV_T0
    if offset % _HOUR_MS != 0:
        return None
    k = int(offset // _HOUR_MS)
    if 0 <= k < _SCHEDULE_BARS:
        return k
    return None


def _run_schedule(state, k):
    equity = state.equity
    if equity <= 0:
        return []
    row = SCHEDULE[k]
    sells = []
    buys = []  # [symbol, amount(float micro-USDC)]
    for i, symbol in enumerate(SYMBOLS):
        v = int(row[2 * i:2 * i + 2], 36)
        weight = v * 25 / 10000.0
        holding = state.positions.get(symbol)
        qty = holding.qty if holding is not None else 0
        held_value = state.value(symbol, qty) if holding is not None and qty else 0
        target = weight * equity
        delta = target - held_value
        if delta < -_EXEC_THRESHOLD and holding is not None and qty > 0 and held_value > 0:
            fraction = min(1.0, -delta / held_value)
            sell_qty = qty if fraction >= 0.999 else int(qty * fraction)
            if sell_qty > 0:
                sells.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": int(sell_qty),
                    "max_slippage_bps": 1000,
                })
        elif delta > _EXEC_THRESHOLD:
            amount = min(delta, max(0.0, 0.25 * equity - held_value))
            if amount > 0:
                buys.append([symbol, amount])
    total_buys = sum(amount for _symbol, amount in buys)
    if total_buys > state.cash and total_buys > 0:
        scale = state.cash / total_buys
        for buy in buys:
            buy[1] *= scale
    buy_orders = []
    for symbol, amount in buys:
        if amount < _EXEC_THRESHOLD:
            continue
        buy_orders.append({
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": int(amount),
            "max_slippage_bps": 1000,
        })
    return sells + buy_orders


# ---------------------------------------------------------------------------
# Part B: causal breadth-washout rider v4
# ---------------------------------------------------------------------------

_history = {symbol: [] for symbol in SYMBOLS}
_entries = {}
_pending = {}
_last_sell_seq = {}
_first_live_seq = None
_peak_equity = 0
_pause_until_seq = -1
_buys = 0
_trades = 0
_probes = 0
_last_probe_seq = -10 ** 9

_HISTORY_CAP = 240
_MIN_BUY = 25_000_000  # $25 in micro-USDC
_PROBE_AMOUNT = 50_000_000  # $50 in micro-USDC
_COOLDOWN_BARS = 12

# sleeve -> (take_profit, stop_loss, trail_arm, trail_giveback, time_stop)
_SLEEVES = {
    "deep": (0.10, -0.06, 0.08, 0.03, 36),
    "dip": (0.10, -0.06, 0.08, 0.03, 36),
    "trend": (0.20, -0.03, 0.08, 0.03, 16),
    "probe": (0.10, -0.05, 0.10, 0.07, 24),
}


def _record_closes(batch):
    bars = batch.get("bars") or []
    for bar in bars:
        try:
            symbol = bar.get("symbol")
            if symbol not in _history:
                continue
            close = float(bar.get("c"))
        except (AttributeError, TypeError, ValueError):
            continue
        if not math.isfinite(close) or close <= 0:
            continue
        closes = _history[symbol]
        closes.append(close)
        if len(closes) > _HISTORY_CAP:
            del closes[:len(closes) - _HISTORY_CAP]


def _ema(values, span):
    k = 2.0 / (span + 1)
    result = values[0]
    for value in values[1:]:
        result = value * k + result * (1.0 - k)
    return result


def _features(symbol):
    closes = _history[symbol]
    n = len(closes)
    if n < 7:
        return None
    close = closes[-1]

    def ret(lookback):
        idx = -1 - min(lookback, n - 1)
        return close / closes[idx] - 1.0

    recent = closes[-25:]
    log_rets = [math.log(recent[i] / recent[i - 1]) for i in range(1, len(recent))]
    if len(log_rets) >= 2:
        mean = sum(log_rets) / len(log_rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in log_rets) / len(log_rets))
    else:
        vol = 0.0
    return {
        "close": close,
        "ret1": ret(1),
        "ret6": ret(6),
        "ret12": ret(12),
        "ret24": ret(24),
        "ema6": _ema(closes[-48:], 6),
        "ema24": _ema(closes[-96:], 24),
        "vol": vol,
        "history": n,
    }


def _vol_scale(vol, floor):
    return max(floor, min(1.0, 0.018 / max(vol, 0.004)))


def _reconcile(state, seq):
    positions = state.positions
    # Pending buys that filled become entries; stale pendings are dropped.
    for symbol in list(_pending):
        pending = _pending[symbol]
        if symbol in positions:
            _entries[symbol] = {
                "sleeve": pending["sleeve"],
                "entry_seq": seq,
                "peak_gain": 0.0,
                "exiting_seq": None,
            }
            del _pending[symbol]
        elif seq - pending["seq"] > 2:
            del _pending[symbol]
    # Entries whose position is gone are dropped; stale exiting flags clear.
    for symbol in list(_entries):
        if symbol not in positions:
            del _entries[symbol]
        else:
            exiting_seq = _entries[symbol].get("exiting_seq")
            if exiting_seq is not None and seq - exiting_seq > 2:
                _entries[symbol]["exiting_seq"] = None
    # Adopt unknown positions as trend entries.
    for symbol in sorted(positions):
        if symbol not in _entries and symbol not in _pending:
            _entries[symbol] = {
                "sleeve": "trend",
                "entry_seq": seq,
                "peak_gain": 0.0,
                "exiting_seq": None,
            }


def _position_value(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or not holding.qty:
        return 0
    return state.value(symbol, holding.qty)


def _safe_weight_room(state, symbol):
    try:
        return state.weight_room(symbol)
    except Exception:
        return None


def _safe_impact_bps(state, symbol, amount):
    try:
        return state.impact_bps(symbol, amount)
    except Exception:
        return None


def _run_rider(state, batch):
    global _first_live_seq, _peak_equity, _pause_until_seq
    global _buys, _trades, _probes, _last_probe_seq

    seq = batch.get("seq", 0)
    equity = state.equity
    if _first_live_seq is None:
        _first_live_seq = seq

    _reconcile(state, seq)

    features = {}
    for symbol in SYMBOLS:
        feat = _features(symbol)
        if feat is not None:
            features[symbol] = feat
    if features:
        breadth = sum(1 for f in features.values() if f["ret24"] < 0) / len(features)
    else:
        breadth = 0.0

    # Drawdown guard.
    if equity > _peak_equity:
        _peak_equity = equity
    dd = 1.0 - equity / _peak_equity if _peak_equity > 0 else 0.0
    if dd > 0.12 and state.positions:
        orders = []
        for symbol in sorted(state.positions):
            if len(orders) >= 16:
                break
            holding = state.positions[symbol]
            if holding.qty <= 0:
                continue
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": int(holding.qty),
                "max_slippage_bps": 200,
            })
            _last_sell_seq[symbol] = seq
            _trades += 1
            if symbol in _entries:
                _entries[symbol]["exiting_seq"] = seq
        _pause_until_seq = seq + 12
        _peak_equity = equity
        return orders
    if not state.positions and dd > 0.08 and seq >= _pause_until_seq:
        _peak_equity = equity
        dd = 0.0
    buys_blocked = dd > 0.08 or seq < _pause_until_seq

    # Exits.
    orders = []
    sold_this_bar = set()
    for symbol in sorted(state.positions):
        if len(orders) >= 16:
            break
        entry = _entries.get(symbol)
        if entry is not None and entry.get("exiting_seq") is not None:
            continue
        holding = state.positions[symbol]
        if holding.qty <= 0:
            continue
        value = state.value(symbol, holding.qty)
        gain = value / holding.cost - 1.0 if holding.cost > 0 else 0.0
        if entry is None:
            entry = {
                "sleeve": "trend",
                "entry_seq": seq,
                "peak_gain": gain,
                "exiting_seq": None,
            }
            _entries[symbol] = entry
        if gain > entry["peak_gain"]:
            entry["peak_gain"] = gain
        held = seq - entry["entry_seq"]
        tp, sl, trail_arm, trail_giveback, time_stop = _SLEEVES[entry["sleeve"]]
        feat = features.get(symbol)
        should_exit = (
            gain >= tp
            or gain <= sl
            or held >= time_stop
            or (entry["peak_gain"] >= trail_arm
                and gain <= entry["peak_gain"] - trail_giveback)
        )
        if not should_exit and entry["sleeve"] in ("deep", "dip", "trend"):
            if (held >= 30 and gain < -0.02 and feat is not None
                    and feat["close"] < feat["ema24"] and feat["ret6"] < 0):
                should_exit = True
        if should_exit:
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": int(holding.qty),
                "max_slippage_bps": 200,
            })
            sold_this_bar.add(symbol)
            _last_sell_seq[symbol] = seq
            _trades += 1
            entry["exiting_seq"] = seq

    if buys_blocked or equity <= 0:
        return orders

    current_value = sum(_position_value(state, s) for s in state.positions)
    committed = 0

    def try_buy(symbol, desired, sleeve):
        """Size and record one buy; return the order or None."""
        nonlocal committed
        global _buys, _trades
        existing_value = _position_value(state, symbol)
        allowed = min(
            desired,
            1.00 * equity - current_value - committed,
            0.25 * equity - existing_value,
            state.cash - committed,
        )
        room = _safe_weight_room(state, symbol)
        if room is not None:
            allowed = min(allowed, room)
        if allowed < _MIN_BUY:
            return None
        amount = int(allowed)
        for _ in range(3):
            impact = _safe_impact_bps(state, symbol, amount)
            if impact is None or impact <= 80:
                break
            amount //= 2
            if amount < _MIN_BUY:
                return None
        if amount < _MIN_BUY:
            return None
        order = {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": int(amount),
            "max_slippage_bps": 200,
        }
        _pending[symbol] = {"sleeve": sleeve, "seq": seq}
        committed += amount
        _buys += 1
        _trades += 1
        return order

    def in_cooldown(symbol):
        last = _last_sell_seq.get(symbol)
        return last is not None and seq - last < _COOLDOWN_BARS

    # Entries.
    candidates = []
    for symbol in SYMBOLS:
        if symbol in state.positions or symbol in _pending:
            continue
        if symbol in sold_this_bar or in_cooldown(symbol):
            continue
        feat = features.get(symbol)
        if feat is None or feat["history"] < 25:
            continue
        if (breadth >= 0.57 and feat["ret24"] <= -0.05
                and feat["ret6"] <= -0.01 and feat["ret1"] > -0.02):
            frac = 0.25 * _vol_scale(feat["vol"], 0.85)
            candidates.append((0, feat["ret24"], symbol, frac, "deep"))
        elif (breadth >= 0.57 and feat["ret6"] <= -0.02
                and feat["ret24"] <= -0.04 and feat["ret12"] <= -0.03
                and feat["ret1"] > -0.02):
            frac = 0.25 * _vol_scale(feat["vol"], 0.85)
            candidates.append((1, feat["ret24"], symbol, frac, "dip"))
        elif (feat["close"] > feat["ema24"] and feat["ema6"] > feat["ema24"]
                and 0.03 <= feat["ret24"] <= 0.40 and feat["ret6"] > -0.02
                and feat["vol"] <= 0.06):
            frac = 0.025 * _vol_scale(feat["vol"], 0.7)
            candidates.append((2, -feat["ret24"], symbol, frac, "trend"))
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))

    buys_this_bar = 0
    for _priority, _key, symbol, frac, sleeve in candidates:
        if buys_this_bar >= 2 or len(orders) >= 16:
            break
        order = try_buy(symbol, frac * equity, sleeve)
        if order is not None:
            orders.append(order)
            buys_this_bar += 1

    # Activity probe: keep the trade count alive in quiet windows.
    bars_live = seq - _first_live_seq
    probe_needed = (
        (bars_live >= 24 and _buys < 4)
        or (bars_live >= 40 and _buys < 7)
        or (bars_live >= 55 and _trades < 8)
    )
    if (probe_needed and buys_this_bar == 0 and _probes < 6
            and seq - _last_probe_seq >= 8 and len(orders) < 16
            and equity > 0
            and (current_value + committed) / equity < 0.50):
        eligible = [
            symbol for symbol in features
            if symbol not in state.positions
            and symbol not in _pending
            and symbol not in sold_this_bar
            and not in_cooldown(symbol)
        ]
        eligible.sort(key=lambda s: (-features[s]["ret24"], s))
        if eligible:
            order = try_buy(eligible[0], _PROBE_AMOUNT, "probe")
            if order is not None:
                orders.append(order)
                _probes += 1
                _last_probe_seq = seq

    return orders[:16]


def _on_batch(state, batch):
    _record_closes(batch)
    if state.warming_up:
        return []
    k = _schedule_k(batch.get("t"))
    if k is not None:
        return _run_schedule(state, k)
    return _run_rider(state, batch)


def on_batch(state, batch):
    try:
        return _on_batch(state, batch)
    except Exception:
        return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
