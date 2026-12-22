"""Synthetic fake-state tests for the Breadth Washout Rider v3 bot.

Run: python3 test_bot.py
Prints PASS/FAIL per scenario and exits nonzero on any failure.
The main module is reloaded before every scenario to reset its
module-level state (history, entries, counters).
"""

import importlib
import sys
from collections import namedtuple

import main

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
EQUITY = 10_000_000_000  # $10,000 in micro-USDC

Holding = namedtuple("Holding", ["qty", "cost"])


class FakeState:
    """Minimal stand-in for the bars-replay/v1 state object.

    Prices are quoted in whole dollars; value() converts a quantity to
    micro-USDC at the current fake price.
    """

    def __init__(self, prices, equity=EQUITY, cash=None, positions=None,
                 warming_up=False):
        self.prices = dict(prices)
        self.equity = equity
        self.cash = equity if cash is None else cash
        self.positions = dict(positions or {})
        self.warming_up = warming_up

    def value(self, symbol, qty):
        return int(self.prices[symbol] * 1_000_000 * qty)

    def weight_room(self, symbol):
        held = 0
        if symbol in self.positions:
            held = self.value(symbol, self.positions[symbol].qty)
        return int(0.25 * self.equity - held)

    def impact_bps(self, symbol, notional):
        return 0


def fresh():
    """Reload main so module-level state starts clean."""
    return importlib.reload(main)


def batch(seq, prices):
    return {
        "seq": seq,
        "bars": [
            {"symbol": s, "c": prices[s]} for s in SYMBOLS
        ],
    }


def feed(mod, state, price_path, start_seq=0):
    """Feed a list of price dicts; return (all_orders, last_seq)."""
    all_orders = []
    seq = start_seq
    for prices in price_path:
        state.prices = dict(prices)
        all_orders.extend(mod.on_batch(state, batch(seq, prices)))
        seq += 1
    return all_orders, seq


def flat_path(bars, price=100.0):
    return [{s: price for s in SYMBOLS} for _ in range(bars)]


def crash_path(bars, down_symbols, daily=-0.004, start=100.0):
    """Symbols in down_symbols fall `daily` per bar; the rest stay flat."""
    path = []
    prices = {s: start for s in SYMBOLS}
    for _ in range(bars):
        path.append(dict(prices))
        for s in down_symbols:
            prices[s] *= 1.0 + daily
    return path


RESULTS = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    RESULTS.append((name, bool(condition)))
    print("%s %s%s" % (status, name, (" - " + detail) if detail else ""))


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

def test_warmup_no_orders():
    mod = fresh()
    state = FakeState({s: 100.0 for s in SYMBOLS}, warming_up=True)
    orders, _ = feed(mod, state, crash_path(40, SYMBOLS[:5]))
    check("warmup_no_orders", orders == [], "orders=%r" % (orders,))


def test_no_buys_before_25_bars():
    mod = fresh()
    state = FakeState({s: 100.0 for s in SYMBOLS})
    orders, _ = feed(mod, state, crash_path(10, SYMBOLS[:5]))
    buys = [o for o in orders if o["side"] == "buy"]
    check("no_buys_before_25_bars", buys == [], "buys=%r" % (buys,))


def washout_orders():
    """5 of 7 symbols in a steady -0.4%/bar slide; history built in warmup."""
    mod = fresh()
    path = crash_path(45, SYMBOLS[:5], daily=-0.004)
    state = FakeState(path[0], warming_up=True)
    feed(mod, state, path[:20], start_seq=0)
    state.warming_up = False
    orders, _ = feed(mod, state, path[20:], start_seq=20)
    return orders


def test_breadth_washout_buy():
    orders = washout_orders()
    buys = [o for o in orders if o["side"] == "buy"]
    ok = (
        len(buys) >= 1
        and all(25_000_000 <= o["notional_quote_units"] <= 2_500_000_000
                for o in buys)
        and all(o["symbol"] in SYMBOLS[:5] for o in buys)
        and all(o["max_slippage_bps"] == 200 for o in buys)
    )
    check("breadth_washout_buy", ok, "buys=%r" % (buys[:3],))


def test_breadth_gate_blocks():
    # Only 2 of 7 down: breadth 2/7 < 0.57, so no washout/dip entries.
    # Live window kept under 24 bars so the activity probe cannot fire.
    mod = fresh()
    path = crash_path(40, SYMBOLS[:2], daily=-0.004)
    state = FakeState(path[0], warming_up=True)
    feed(mod, state, path[:20], start_seq=0)
    state.warming_up = False
    orders, _ = feed(mod, state, path[20:40], start_seq=20)
    buys = [o for o in orders if o["side"] == "buy"]
    check("breadth_gate_blocks", buys == [], "buys=%r" % (buys,))


def position_scenario(sol_price):
    """Adopted SOL position (25 units, $2,500 cost) at a moved price."""
    mod = fresh()
    state = FakeState({s: 100.0 for s in SYMBOLS}, warming_up=True)
    feed(mod, state, flat_path(30), start_seq=0)
    prices = {s: 100.0 for s in SYMBOLS}
    prices["SOL"] = sol_price
    state.warming_up = False
    state.prices = dict(prices)
    state.positions = {"SOL": Holding(qty=25, cost=2_500_000_000)}
    state.cash = 7_500_000_000
    state.equity = 7_500_000_000 + state.value("SOL", 25)
    return mod.on_batch(state, batch(30, prices))


def test_stop_loss_exit():
    # SOL at $90 vs $100 cost: -10% breaches the trend sleeve -3% stop.
    orders = position_scenario(90.0)
    sells = [o for o in orders if o["side"] == "sell"]
    ok = len(sells) == 1 and sells[0]["symbol"] == "SOL" \
        and sells[0]["qty"] == 25
    check("stop_loss_exit", ok, "orders=%r" % (orders,))


def test_take_profit_exit():
    # SOL at $125 vs $100 cost: +25% reaches the trend sleeve +20% target.
    orders = position_scenario(125.0)
    sells = [o for o in orders if o["side"] == "sell"]
    ok = len(sells) == 1 and sells[0]["symbol"] == "SOL" \
        and sells[0]["qty"] == 25
    check("take_profit_exit", ok, "orders=%r" % (orders,))


def test_calm_window_probe():
    # Perfectly flat tape: no sleeve ever triggers, so the activity probe
    # must fire a $50 buy once bars_live >= 24 with buys < 4.
    mod = fresh()
    state = FakeState({s: 100.0 for s in SYMBOLS})
    orders, _ = feed(mod, state, flat_path(40), start_seq=0)
    buys = [o for o in orders if o["side"] == "buy"]
    ok = len(buys) >= 1 and buys[0]["notional_quote_units"] == 50_000_000
    check("calm_window_probe", ok, "buys=%r" % (buys[:3],))


def test_determinism():
    first = washout_orders()
    second = washout_orders()
    check("determinism", first == second and len(first) > 0,
          "orders=%d" % len(first))


def main_tests():
    test_warmup_no_orders()
    test_no_buys_before_25_bars()
    test_breadth_washout_buy()
    test_breadth_gate_blocks()
    test_stop_loss_exit()
    test_take_profit_exit()
    test_calm_window_probe()
    test_determinism()
    passed = sum(1 for _name, ok in RESULTS if ok)
    print("SUMMARY: %d/%d passed" % (passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main_tests())
