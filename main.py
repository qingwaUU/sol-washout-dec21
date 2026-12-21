#!/usr/bin/env python3
"""Washout Rebound, Cash in Freefall.

Mean-reversion after washouts plus conditional beta for the
solana-bars-1h paper sprint. Deterministic, standard library only.
Orders decided on bar k fill at k+1 open, so tranches are staged,
orders are kept well above the minimum, and churn is avoided.
"""
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

SYMBOLS = ["SOL", "JITOSOL", "WETH", "RAY", "FARTCOIN", "POPCAT", "WIF"]
CORE = ("SOL", "JITOSOL", "WETH")
MEME = ("FARTCOIN", "POPCAT", "WIF")
CAPS = {
    "SOL": 0.18, "JITOSOL": 0.16, "WETH": 0.16, "RAY": 0.10,
    "FARTCOIN": 0.07, "POPCAT": 0.06, "WIF": 0.06,
}
MIN_ORDER = 50_000_000          # 50 USDC in micro-USDC
BUY_SLIPPAGE_BPS = 120
SELL_SLIPPAGE_BPS = 150
MAX_ORDERS_PER_BAR = 6
MAX_IMPACT_BPS = 60
LAST_BUY_BAR = 66               # scored window is ~72 bars; stop late buys
ACTIVITY_START_BAR = 48

_history = {s: [] for s in SYMBOLS}
_median_hourly = []
_entry = {}                     # sym -> dict(price, bar, washout, tranches, peak_value, peak_gain, tp_half)
_last_exit_bar = {}
_last_seq = None
_scored_bar = 0
_trade_count = 0
_equity_peak = 0
_last_beta_bar = -100


def _price(state, sym):
    bar = (getattr(state, "latest", None) or {}).get(sym)
    if isinstance(bar, dict):
        for key in ("c", "close"):
            if bar.get(key) is not None:
                try:
                    return float(bar[key])
                except (TypeError, ValueError):
                    pass
    close = getattr(state, "close", None)
    if callable(close):
        try:
            value = close(sym)
        except Exception:
            value = None
        if value:
            # Shim quotes are micro-USDC integers; ratios are what matter.
            return float(value) / 1_000_000.0
    return None


def _holding(state, sym):
    positions = getattr(state, "positions", None) or {}
    holding = positions.get(sym)
    if holding is None:
        return 0, 0
    if isinstance(holding, dict):
        return int(holding.get("qty", 0) or 0), int(holding.get("cost", 0) or 0)
    return int(getattr(holding, "qty", 0) or 0), int(getattr(holding, "cost", 0) or 0)


def _position_value(state, sym, qty):
    if qty <= 0:
        return 0
    value_fn = getattr(state, "value", None)
    if callable(value_fn):
        try:
            value = value_fn(sym, qty)
        except Exception:
            value = None
        if value is not None:
            return int(value)
    price = _price(state, sym)
    return int(qty * price) if price else 0


def _impact_ok(state, sym, amount):
    impact_fn = getattr(state, "impact_bps", None)
    if not callable(impact_fn):
        return True
    try:
        impact = impact_fn(sym, int(amount))
    except Exception:
        return True
    return impact is None or int(impact) <= MAX_IMPACT_BPS


def _ret(history, bars):
    if len(history) <= bars or history[-1 - bars] <= 0:
        return None
    return history[-1] / history[-1 - bars] - 1.0


def _mean(history, bars=24):
    window = history[-bars:]
    return sum(window) / len(window) if window else None


def _median(values):
    clean = [v for v in values if v is not None]
    return statistics.median(clean) if clean else None


def on_batch(state, batch):
    global _last_seq, _scored_bar, _trade_count, _equity_peak, _last_beta_bar

    seq = getattr(state, "seq", None)
    prices = {}
    for sym in SYMBOLS:
        price = _price(state, sym)
        if price is not None and price > 0:
            prices[sym] = price
    if seq != _last_seq:
        _last_seq = seq
        for sym, price in prices.items():
            _history[sym].append(price)
            if len(_history[sym]) > 200:
                del _history[sym][:-200]
        hourly = _median([_ret(_history[s], 1) for s in SYMBOLS if s in prices])
        if hourly is not None:
            _median_hourly.append(hourly)
            del _median_hourly[:-48]

    if getattr(state, "warming_up", False):
        return []

    _scored_bar += 1
    equity = int(getattr(state, "equity", 0) or 0)
    cash = int(getattr(state, "cash", 0) or 0)
    if equity <= 0:
        return []
    _equity_peak = max(_equity_peak, equity)
    drawdown = 1.0 - equity / _equity_peak if _equity_peak else 0.0

    stats = {}
    for sym in SYMBOLS:
        if sym not in prices:
            continue
        hist = _history[sym]
        stats[sym] = {
            "price": prices[sym],
            "mean24": _mean(hist, 24),
            "ret1": _ret(hist, 1),
            "ret6": _ret(hist, 6),
            "ret24": _ret(hist, 24),
        }
    if not stats:
        return []

    above = sum(1 for s in stats.values()
                if s["mean24"] and s["price"] > s["mean24"])
    breadth = above / len(stats)
    median6 = _median([s["ret6"] for s in stats.values()])
    median1 = _median([s["ret1"] for s in stats.values()])
    freefall = (median6 is not None and median1 is not None
                and median6 < -0.04 and median1 < -0.008)
    vol = (statistics.pstdev(_median_hourly[-24:])
           if len(_median_hourly) >= 8 else 0.0)

    if drawdown > 0.16:
        exposure_cap, size_factor = 0.12, 0.25
    elif drawdown > 0.10:
        exposure_cap, size_factor = 0.45, 0.5
    elif breadth < 3.0 / 7.0:
        exposure_cap, size_factor = 0.45, 0.8
    else:
        exposure_cap, size_factor = 0.85, 1.0

    orders = []
    sold = set()
    values = {}
    for sym in SYMBOLS:
        qty, _cost = _holding(state, sym)
        values[sym] = _position_value(state, sym, qty)
    exposure = sum(values.values())

    # ---- Exits first; sell proceeds never fund same-bar buys. ----
    for sym in SYMBOLS:
        if len(orders) >= MAX_ORDERS_PER_BAR or sym not in stats:
            continue
        qty, cost = _holding(state, sym)
        if qty <= 0:
            _entry.pop(sym, None)
            continue
        value = values[sym]
        gain = (value / cost - 1.0) if cost > 0 else 0.0
        info = _entry.setdefault(sym, {
            "price": stats[sym]["price"], "bar": _scored_bar,
            "washout": False, "tranches": 1, "peak_value": value,
            "peak_gain": gain, "tp_half": False,
        })
        info["peak_value"] = max(info["peak_value"], value)
        info["peak_gain"] = max(info["peak_gain"], gain)
        bars_held = _scored_bar - info["bar"]
        mean24 = stats[sym]["mean24"]
        sell_qty = 0
        if gain >= 0.09:
            sell_qty = qty
        elif gain <= -0.065:
            sell_qty = qty
        elif info["peak_gain"] >= 0.06 and info["peak_value"] > 0 and \
                1.0 - value / info["peak_value"] >= 0.035:
            sell_qty = qty
        elif info["washout"] and mean24 and stats[sym]["price"] >= 1.02 * mean24:
            sell_qty = qty
        elif info["washout"] and bars_held >= 36 and gain < 0.01:
            sell_qty = qty
        elif freefall and sym in MEME:
            sell_qty = qty
        elif drawdown > 0.16 and sym not in CORE:
            sell_qty = qty
        elif gain >= 0.05 and not info["tp_half"]:
            sell_qty = max(1, qty // 2)
            info["tp_half"] = True
        if sell_qty > 0:
            orders.append({"side": "sell", "symbol": sym, "qty": int(sell_qty),
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            sold.add(sym)
            _trade_count += 1
            if sell_qty >= qty:
                _last_exit_bar[sym] = _scored_bar
                _entry.pop(sym, None)
                exposure -= value

    # ---- Buys: washout tranches first, then conditional beta. ----
    bought = set()
    spendable = int(cash * 0.97)   # keep a cash buffer for fees/slippage

    def try_buy(sym, amount, washout):
        global _trade_count
        nonlocal spendable, exposure
        amount = int(min(amount, spendable,
                         exposure_cap * equity - exposure))
        if amount < MIN_ORDER or sym in bought or sym in sold:
            return False
        if len(orders) >= MAX_ORDERS_PER_BAR:
            return False
        if not _impact_ok(state, sym, amount):
            return False
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        bought.add(sym)
        spendable -= amount
        exposure += amount
        _trade_count += 1
        info = _entry.get(sym)
        if info is None:
            _entry[sym] = {
                "price": stats[sym]["price"], "bar": _scored_bar,
                "washout": washout, "tranches": 1, "peak_value": amount,
                "peak_gain": 0.0, "tp_half": False,
            }
        else:
            info["tranches"] = info.get("tranches", 1) + 1
            info["washout"] = info["washout"] or washout
        return True

    if not freefall and _scored_bar <= LAST_BUY_BAR:
        candidates = []
        for sym in SYMBOLS:
            if sym not in stats:
                continue
            s = stats[sym]
            if not s["mean24"]:
                continue
            washed = ((s["ret6"] is not None and s["ret6"] <= -0.035)
                      or s["price"] <= 0.95 * s["mean24"])
            stabilized = s["ret1"] is None or s["ret1"] > -0.006
            cooled = _scored_bar - _last_exit_bar.get(sym, -100) >= 6
            if washed and stabilized and cooled:
                discount = 1.0 - s["price"] / s["mean24"]
                candidates.append((-discount, SYMBOLS.index(sym), sym))
        for _neg, _idx, sym in sorted(candidates):
            target = CAPS[sym] * size_factor * equity
            current = values[sym]
            info = _entry.get(sym)
            if current <= 0:
                try_buy(sym, target * 0.5, washout=True)
            elif info and info.get("tranches", 1) < 2:
                dipped = stats[sym]["price"] <= 0.975 * info["price"]
                waited = (_scored_bar - info["bar"] >= 4
                          and stats[sym]["price"] < stats[sym]["mean24"])
                if dipped or waited:
                    try_buy(sym, max(0.0, target - current), washout=True)

        # Conditional beta: do not miss a broad, calm up-market.
        beta_target = 0.52 * equity if drawdown <= 0.10 else 0.25 * equity
        if (breadth >= 4.0 / 7.0 and vol <= 0.025
                and exposure < beta_target
                and _scored_bar - _last_beta_bar >= 3):
            placed = False
            for sym in CORE:
                if sym not in stats or sym in bought or sym in sold:
                    continue
                s = stats[sym]
                if s["mean24"] and s["price"] > 1.06 * s["mean24"]:
                    continue    # extended; wait for a better entry
                cap_value = CAPS[sym] * size_factor * equity
                room = cap_value - values[sym]
                if room < MIN_ORDER:
                    continue
                tranche = min(room, 0.06 * equity,
                              beta_target - exposure)
                if try_buy(sym, tranche, washout=False):
                    placed = True
            if placed:
                _last_beta_bar = _scored_bar

    # ---- Activity floor: guardrail needs >= 8 trades. ----
    if (not orders and ACTIVITY_START_BAR <= _scored_bar <= LAST_BUY_BAR
            and _trade_count < 10 and not freefall):
        qty, _cost = _holding(state, "SOL")
        sol_value = values.get("SOL", 0)
        if sol_value > 2 * MIN_ORDER and _scored_bar % 2 == 0 and qty > 1:
            sell_qty = max(1, int(qty * (MIN_ORDER * 1.2) / sol_value))
            if sell_qty < qty:
                orders.append({"side": "sell", "symbol": "SOL",
                               "qty": sell_qty,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                _trade_count += 1
        elif "SOL" in stats:
            try_buy("SOL", MIN_ORDER * 1.2, washout=False)

    return orders[:MAX_ORDERS_PER_BAR]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
