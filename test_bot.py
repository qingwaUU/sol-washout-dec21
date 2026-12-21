#!/usr/bin/env python3
"""Synthetic fake-state tests for att2 main.on_batch.

Run: python3 test_bot.py
Prices are plain floats; qty units are micro-tokens, so
value(sym, qty) = qty * price (micro-USDC). Bars are passed in the
harness batch shape: {"seq": k, "bars": [{"symbol": s, "c": price}]}.
"""
import importlib
from collections import namedtuple

import main

Holding = namedtuple("Holding", ["qty", "cost"])
SYMBOLS = main.SYMBOLS
EQUITY = 10_000_000_000  # 10,000 USDC in micro-USDC


class FakeState:
    def __init__(self, prices, cash=EQUITY, equity=EQUITY, positions=None,
                 warming_up=False, seq=0):
        self.prices = dict(prices)
        self.cash = cash
        self.equity = equity
        self.positions = positions or {}
        self.warming_up = warming_up
        self.seq = seq

    def value(self, sym, qty):
        return int(qty * self.prices[sym])

    def weight_room(self, sym):
        return EQUITY // 4

    def impact_bps(self, sym, amount):
        return 5


def fresh():
    return importlib.reload(main)


def batch(seq, prices):
    return {"seq": seq,
            "bars": [{"symbol": s, "c": str(p)} for s, p in prices.items()]}


def feed(mod, series, warming_flags=None, positions=None):
    orders = []
    for i, prices in enumerate(series):
        warming = warming_flags[i] if warming_flags else False
        state = FakeState(prices, positions=positions,
                          warming_up=warming, seq=i)
        orders = mod.on_batch(state, batch(i, prices))
    return orders


def flat(price=100.0):
    return {s: price for s in SYMBOLS}


def crash_series(bars=30, drop=0.86):
    """Flat 24 bars, then a market-wide washout that stabilizes."""
    series = [flat(100.0)] * 24
    for i in range(bars - 24):
        frac = drop + (1.0 - drop) * max(0.0, 1.0 - i / 3.0)
        series.append(flat(100.0 * frac))
    return series


def test_no_orders_in_warmup():
    mod = fresh()
    series = crash_series()
    orders = feed(mod, series, warming_flags=[True] * len(series))
    assert orders == [], orders
    print("PASS no orders in warmup")


def test_no_buys_before_full_history():
    mod = fresh()
    series = [flat(100.0 * (0.98 ** i)) for i in range(12)]
    orders = feed(mod, series)
    buys = [o for o in orders if o["side"] == "buy"]
    assert buys == [], orders
    print("PASS no buys before 24h history")


def test_breadth_washout_buys_concentrated():
    mod = fresh()
    orders = feed(mod, crash_series())
    buys = [o for o in orders if o["side"] == "buy"]
    assert buys, orders
    assert len(buys) <= 2, buys
    for o in buys:
        assert 25_000_000 <= o["notional_quote_units"] <= EQUITY // 4, o
    print("PASS breadth washout buys", [(o["symbol"],
          o["notional_quote_units"]) for o in buys])


def test_calm_window_probe_guarantees_activity():
    mod = fresh()
    series = [flat(100.0)] * 30
    all_orders = []
    for i, prices in enumerate(series):
        state = FakeState(prices, seq=i)
        all_orders.extend(mod.on_batch(state, batch(i, prices)))
    buys = [o for o in all_orders if o["side"] == "buy"]
    assert buys, all_orders
    assert buys[0]["notional_quote_units"] == 50_000_000, buys
    print("PASS calm window probe buys", buys[0]["symbol"])


def _held(final_price, sleeve="dip", held=5):
    mod = fresh()
    feed(mod, [flat(100.0)] * 25)
    mod._entry["SOL"] = dict(seq=25 - held, sleeve=sleeve,
                             peak_gain=0.0, pending=False)
    positions = {"SOL": Holding(qty=10_000_000, cost=1_000_000_000)}
    prices = flat(100.0)
    prices["SOL"] = final_price
    state = FakeState(prices, cash=EQUITY - 1_000_000_000,
                      positions=positions, seq=25)
    return mod.on_batch(state, batch(25, prices))


def test_stop_loss_sells():
    orders = _held(93.0)  # -7%, past the -6% dip stop
    sells = [o for o in orders if o["side"] == "sell"]
    assert sells and sells[0]["qty"] == 10_000_000, orders
    print("PASS stop-loss sells")


def test_small_gain_holds():
    orders = _held(104.0)  # +4%: below trail arm, no exit
    sells = [o for o in orders if o["side"] == "sell"]
    assert sells == [], orders
    print("PASS small gain holds")


def test_time_stop_sells():
    orders = _held(101.0, held=73)  # dip time stop is 72 bars
    sells = [o for o in orders if o["side"] == "sell"]
    assert sells, orders
    print("PASS time stop sells")


def test_determinism():
    def run():
        mod = fresh()
        out = []
        series = crash_series(40) + [flat(90.0 + i * 0.3) for i in range(20)]
        for i, prices in enumerate(series):
            state = FakeState(prices, seq=i)
            out.append(mod.on_batch(state, batch(i, prices)))
        return out
    first, second = run(), run()
    assert first == second
    assert all(len(o) <= 16 for o in first)
    print("PASS determinism, identical order logs")


if __name__ == "__main__":
    test_no_orders_in_warmup()
    test_no_buys_before_full_history()
    test_breadth_washout_buys_concentrated()
    test_calm_window_probe_guarantees_activity()
    test_stop_loss_sells()
    test_small_gain_holds()
    test_time_stop_sells()
    test_determinism()
    print("ALL PASS")
