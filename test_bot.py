#!/usr/bin/env python3
"""Synthetic fake-state tests for main.on_batch. Run: python3 test_bot.py"""
import importlib
from collections import namedtuple

import main

Holding = namedtuple("Holding", ["qty", "cost"])
SYMBOLS = main.SYMBOLS
EQUITY = 10_000_000_000  # 10,000 USDC in micro-USDC


class FakeState:
    """Prices are plain floats; qty units are micro-tokens, so
    value(sym, qty) = qty * price (micro-USDC)."""

    def __init__(self, prices, cash=EQUITY, equity=EQUITY, positions=None,
                 warming_up=False, seq=0):
        self.prices = dict(prices)
        self.latest = {s: {"o": str(p), "h": str(p), "l": str(p), "c": str(p)}
                       for s, p in prices.items()}
        self.cash = cash
        self.equity = equity
        self.positions = positions or {}
        self.warming_up = warming_up
        self.seq = seq

    def close(self, sym):
        return int(self.prices[sym] * 1_000_000)

    def value(self, sym, qty):
        return int(qty * self.prices[sym])

    def impact_bps(self, sym, amount):
        return 5


def fresh():
    return importlib.reload(main)


def feed(mod, series_list, warming_flags=None, positions=None, cash=EQUITY):
    """series_list: list of price dicts, one per bar. Returns last orders."""
    orders = []
    for i, prices in enumerate(series_list):
        warming = warming_flags[i] if warming_flags else False
        state = FakeState(prices, cash=cash, positions=positions,
                          warming_up=warming, seq=i)
        orders = mod.on_batch(state, None)
    return orders


def flat(price=100.0):
    return {s: price for s in SYMBOLS}


def scaled(base, factor, only=None):
    return {s: (p * factor if only is None or s in only else p)
            for s, p in base.items()}


def test_no_orders_in_warmup():
    mod = fresh()
    series = [flat(100.0 - i) for i in range(30)]  # falling, would wash out
    orders = feed(mod, series, warming_flags=[True] * len(series))
    assert orders == [], orders
    print("PASS no orders in warmup")


def test_freefall_blocks_buys():
    mod = fresh()
    series = [flat(100.0)] * 24
    price = 100.0
    for _ in range(6):           # -1.2%/h for 6h: median6 ~ -7%, still falling
        price *= 0.988
        series.append(flat(price))
    orders = feed(mod, series, warming_flags=[True] * 24 + [False] * 6)
    buys = [o for o in orders if o["side"] == "buy"]
    assert buys == [], orders
    print("PASS freefall blocks buys")


def test_washout_stabilization_buys():
    mod = fresh()
    series = [flat(100.0)] * 24
    # SOL washes out -6% over the window, last bar stabilizes (+0.2%).
    for p in (99.0, 97.5, 96.0, 94.8, 94.0, 94.2):
        bar = flat(100.0)
        bar["SOL"] = p
        series.append(bar)
    orders = feed(mod, series, warming_flags=[True] * 24 + [False] * 6)
    buys = [o for o in orders if o["side"] == "buy" and o["symbol"] == "SOL"]
    assert buys, orders
    assert buys[0]["notional_quote_units"] >= 50_000_000
    assert buys[0]["notional_quote_units"] <= EQUITY
    print("PASS washout + stabilization buys", buys[0]["notional_quote_units"])


def test_calm_breadth_builds_core():
    mod = fresh()
    series = []
    for i in range(30):          # gentle broad uptrend, nothing extended
        series.append(flat(100.0 * (1.001 ** i)))
    orders = feed(mod, series, warming_flags=[True] * 29 + [False])
    buys = [o for o in orders if o["side"] == "buy"]
    assert buys, orders
    assert all(o["symbol"] in ("SOL", "JITOSOL", "WETH", "RAY") for o in buys)
    total = sum(o["notional_quote_units"] for o in buys)
    assert total <= EQUITY * 0.6, total
    print("PASS calm breadth builds core", [o["symbol"] for o in buys])


def _held_scenario(final_price):
    mod = fresh()
    series = [flat(100.0)] * 24 + [flat(100.0)]
    feed(mod, series, warming_flags=[True] * 24 + [False])
    # Hold SOL: qty 10_000_000 micro-tokens bought at 100 -> cost 1e9.
    positions = {"SOL": Holding(qty=10_000_000, cost=1_000_000_000)}
    prices = flat(100.0)
    prices["SOL"] = final_price
    state = FakeState(prices, cash=EQUITY - 1_000_000_000,
                      positions=positions, seq=25)
    return mod.on_batch(state, None)


def test_take_profit_sells():
    orders = _held_scenario(110.0)   # +10% gain
    sells = [o for o in orders if o["side"] == "sell" and o["symbol"] == "SOL"]
    assert sells and sells[0]["qty"] == 10_000_000, orders
    print("PASS take-profit sells")


def test_stop_loss_sells():
    orders = _held_scenario(93.0)    # -7% gain, past -6.5% stop
    sells = [o for o in orders if o["side"] == "sell" and o["symbol"] == "SOL"]
    assert sells and sells[0]["qty"] == 10_000_000, orders
    print("PASS stop-loss sells")


def _run_feed():
    mod = fresh()
    series = []
    for i in range(40):
        bar = {}
        for j, sym in enumerate(SYMBOLS):
            bar[sym] = 100.0 * (1.0 + 0.02 * ((i + j) % 5 - 2) / 2.0) \
                * (0.999 ** i)
        series.append(bar)
    all_orders = []
    for i, prices in enumerate(series):
        state = FakeState(prices, warming_up=i < 24, seq=i)
        all_orders.append(mod.on_batch(state, None))
    return all_orders


def test_determinism():
    first = _run_feed()
    second = _run_feed()
    assert first == second, (first, second)
    assert all(len(o) <= 6 for o in first)
    print("PASS determinism, identical order logs")


if __name__ == "__main__":
    test_no_orders_in_warmup()
    test_freefall_blocks_buys()
    test_washout_stabilization_buys()
    test_calm_breadth_builds_core()
    test_take_profit_sells()
    test_stop_loss_sells()
    test_determinism()
    print("ALL PASS")
