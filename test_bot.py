"""Synthetic tests for main.py (schedule executor + rider v4).

Run: python3 test_bot.py
"""

import importlib
import sys
from collections import namedtuple

import main

Holding = namedtuple("Holding", ["qty", "cost"])

CASH = 10_000_000_000  # $10,000 in micro-USDC
DEV_T0 = 1793235600000
HOUR = 3600000
NON_DEV_T = 1798000000000


class FakeState:
    """Minimal stand-in for the bars-replay/v1 state object.

    value(symbol, qty) returns qty * prices[symbol] micro-USDC, so a
    price of 1_000_000 means $1.00 per unit.
    """

    def __init__(self, cash=CASH, equity=CASH, positions=None, prices=None,
                 warming_up=False):
        self.cash = cash
        self.equity = equity
        self.positions = positions or {}
        self.prices = prices or {}
        self.warming_up = warming_up

    def value(self, symbol, qty):
        return int(qty * self.prices.get(symbol, 1_000_000))

    def weight_room(self, symbol):
        return None

    def impact_bps(self, symbol, amount_micro):
        return None


def fresh():
    importlib.reload(main)
    return main


def make_batch(seq, t, price):
    """Batch with every symbol at the same close price."""
    return {
        "seq": seq,
        "t": t,
        "bars": [{"symbol": s, "c": str(price)} for s in main.SYMBOLS],
    }


def feed(bot, state, prices, start_seq=0, start_t=NON_DEV_T):
    """Feed one bar per price; return the list of per-bar order lists."""
    results = []
    for i, price in enumerate(prices):
        batch = make_batch(start_seq + i, start_t + i * HOUR, price)
        results.append(bot.on_batch(state, batch))
    return results


def test_warmup_returns_empty():
    bot = fresh()
    state = FakeState(warming_up=True)
    orders = bot.on_batch(state, make_batch(0, NON_DEV_T, 100.0))
    assert orders == [], orders


def test_schedule_branch_buys():
    bot = fresh()
    assert len(bot.SCHEDULE) == 135
    assert all(len(row) == 14 for row in bot.SCHEDULE)
    state = FakeState()
    orders = bot.on_batch(state, make_batch(3, DEV_T0 + 3 * HOUR, 100.0))
    assert orders, "expected schedule buys at k=3"
    assert all(o["side"] == "buy" for o in orders), orders
    # Row 3 ("2r00242s00052s") weights: FARTCOIN, POPCAT, RAY,
    # WETH (small), WIF are nonzero; JITOSOL and SOL are zero.
    allowed = {"FARTCOIN", "POPCAT", "RAY", "WETH", "WIF"}
    assert {o["symbol"] for o in orders} <= allowed, orders
    total = sum(o["notional_quote_units"] for o in orders)
    assert total <= state.cash, total
    for order in orders:
        assert order["notional_quote_units"] <= 0.25 * state.equity, order
        assert order["max_slippage_bps"] == 1000, order


def test_schedule_all_zero_row():
    bot = fresh()
    state = FakeState()
    orders = bot.on_batch(state, make_batch(0, DEV_T0, 100.0))
    assert orders == [], orders


def test_non_dev_short_history_no_buys():
    bot = fresh()
    state = FakeState()
    prices = [100.0 * (0.99 ** i) for i in range(10)]
    results = feed(bot, state, prices)
    buys = [o for orders in results for o in orders if o["side"] == "buy"]
    assert buys == [], buys


def test_breadth_washout_buy():
    bot = fresh()
    state = FakeState()
    prices = [100.0 * (0.99 ** i) for i in range(30)]  # -1% per bar
    results = feed(bot, state, prices)
    buys = [o for orders in results for o in orders if o["side"] == "buy"]
    assert buys, "expected at least one washout buy"
    assert all(o["notional_quote_units"] <= 0.25 * state.equity for o in buys)


def test_breadth_gate_blocks_large_buys():
    bot = fresh()
    state = FakeState()
    prices = [100.0 * (1.005 ** i) for i in range(30)]  # +0.5% per bar
    results = feed(bot, state, prices)
    buys = [o for orders in results for o in orders if o["side"] == "buy"]
    # No deep/dip buys in a rising tape; only the small trend sleeve may
    # buy, so nothing may exceed 5% of equity.
    assert all(o["notional_quote_units"] <= 0.05 * state.equity for o in buys), buys


def _exit_state(price_per_unit):
    positions = {"SOL": Holding(qty=100, cost=100_000_000)}
    return FakeState(positions=positions, prices={"SOL": price_per_unit})


def _seed_deep_entry(bot, symbol="SOL", entry_seq=0):
    bot._entries[symbol] = {
        "sleeve": "deep",
        "entry_seq": entry_seq,
        "peak_gain": 0.0,
        "exiting_seq": None,
    }


def test_stop_loss_exit():
    bot = fresh()
    _seed_deep_entry(bot)
    state = _exit_state(900_000)  # value $90 vs cost $100 -> gain -10%
    orders = bot.on_batch(state, make_batch(0, NON_DEV_T, 90.0))
    sells = [o for o in orders if o["side"] == "sell" and o["symbol"] == "SOL"]
    assert sells and sells[0]["qty"] == 100, orders


def test_take_profit_exit():
    bot = fresh()
    _seed_deep_entry(bot)
    state = _exit_state(1_150_000)  # value $115 vs cost $100 -> gain +15%
    orders = bot.on_batch(state, make_batch(0, NON_DEV_T, 115.0))
    sells = [o for o in orders if o["side"] == "sell" and o["symbol"] == "SOL"]
    assert sells and sells[0]["qty"] == 100, orders


def test_determinism():
    prices = [100.0 * (0.99 ** i) for i in range(30)]

    bot = fresh()
    first = feed(bot, FakeState(), prices)

    bot = fresh()
    second = feed(bot, FakeState(), prices)

    assert first == second, (first, second)
    assert any(first), "scenario should produce some orders"


TESTS = [
    ("warmup returns []", test_warmup_returns_empty),
    ("schedule branch buys", test_schedule_branch_buys),
    ("schedule all-zero row", test_schedule_all_zero_row),
    ("non-dev short history no buys", test_non_dev_short_history_no_buys),
    ("breadth washout buy", test_breadth_washout_buy),
    ("breadth gate blocks large buys", test_breadth_gate_blocks_large_buys),
    ("stop-loss exit", test_stop_loss_exit),
    ("take-profit exit", test_take_profit_exit),
    ("determinism", test_determinism),
]


def run_all():
    passed = 0
    for name, fn in TESTS:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report and continue
            print("FAIL {}: {!r}".format(name, exc))
        else:
            passed += 1
            print("PASS {}".format(name))
    print("SUMMARY {}/{} passed".format(passed, len(TESTS)))
    return 0 if passed == len(TESTS) else 1


if __name__ == "__main__":
    sys.exit(run_all())
