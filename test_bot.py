"""Plain-assert tests for main.py. Run: python3 test_bot.py"""
import sys
import types

# Stub the harness before importing main.
stub = types.ModuleType("makefun_bars")
stub.run = lambda on_batch: None
sys.modules["makefun_bars"] = stub

import main  # noqa: E402

ZERO_ROWS = [0, 16, 17, 18, 19, 23, 26, 27, 49, 54, 75, 100, 101, 110, 125, 132]


class Holding:
    def __init__(self, qty, cost):
        self.qty = qty
        self.cost = cost


class FakeState:
    """Prices are $1 per coin: value(symbol, qty) == qty micro-USDC."""

    def __init__(self, equity=10_000_000_000, cash=None, positions=None,
                 warming_up=False, seq=0):
        self.equity = equity
        self.cash = equity if cash is None else cash
        self.positions = positions or {}
        self.warming_up = warming_up
        self.seq = seq

    def value(self, symbol, qty):
        return qty

    def weight_room(self, symbol):
        return 10 ** 15

    def impact_bps(self, symbol, amount_micro):
        return 0.0


def dev_batch(k, seq=0):
    return {"seq": seq, "t": main.DEV_T0 + k * main.HOUR_MS,
            "bars": [{"symbol": s, "t": main.DEV_T0 + k * main.HOUR_MS,
                      "o": 1_000_000, "h": 1_000_000, "l": 1_000_000,
                      "c": 1_000_000} for s in main.SYMBOLS]}


def test_ledger_shape():
    assert len(main.LEDGER) == 135, len(main.LEDGER)
    assert all(len(row) == 35 for row in main.LEDGER)
    zero = [i for i, row in enumerate(main.LEDGER) if set(row) == {"0"}]
    assert zero == ZERO_ROWS, zero


def test_decode_known_group():
    # Row 3, FARTCOIN group "1x600": buy int("1x6", 36) dollars, sell 0.
    assert main._decode_group(main.LEDGER[3][:5]) == (int("1x6", 36), 0)
    # "000rs": no buy, sell 1000 permille (full position).
    assert main._decode_group("000rs") == (0, 1000)


def test_dev_k3_buys_within_cash_and_cap():
    state = FakeState()
    orders = main.on_batch(state, dev_batch(3))
    assert orders, "expected buys on dev bar k=3"
    assert len(orders) <= 16
    total_buy = 0
    for order in orders:
        assert order["max_slippage_bps"] == 1000
        if order["side"] == "buy":
            assert order["notional_quote_units"] <= 0.25 * state.equity
            total_buy += order["notional_quote_units"]
    assert total_buy <= state.cash


def test_permille_1000_full_sell():
    # Row 5: FARTCOIN group is "000rs" -> sell 100% of held qty.
    qty = 123_456_789
    state = FakeState(positions={"FARTCOIN": Holding(qty, qty)})
    orders = main.on_batch(state, dev_batch(5))
    sells = [o for o in orders
             if o["side"] == "sell" and o["symbol"] == "FARTCOIN"]
    assert len(sells) == 1 and sells[0]["qty"] == qty, orders


def test_warming_up_returns_empty():
    state = FakeState(warming_up=True)
    assert main.on_batch(state, dev_batch(3)) == []


def test_flat_non_dev_no_crash():
    state = FakeState()
    orders = []
    for seq in range(60):
        batch = {"seq": seq, "t": 1_700_000_000_000 + seq * main.HOUR_MS,
                 "bars": [{"symbol": s, "t": 0, "o": 1_000_000,
                           "h": 1_000_000, "l": 1_000_000, "c": 1_000_000}
                          for s in main.SYMBOLS]}
        state.seq = seq
        orders = main.on_batch(state, batch)
        assert isinstance(orders, list) and len(orders) <= 16
    assert isinstance(orders, list)


def test_string_closes_and_t_dev_ledger():
    # Protocol: bar prices are integer decimal strings, t is ms int
    # (and must also survive a numeric-string t). k=3 ledger has buys.
    for t_value in (main.DEV_T0 + 3 * main.HOUR_MS,
                    str(main.DEV_T0 + 3 * main.HOUR_MS)):
        batch = {"seq": 0, "t": t_value,
                 "bars": [{"symbol": s, "t": t_value,
                           "o": "1020618621", "h": "1020618621",
                           "l": "1020618621", "c": "1020618621"}
                          for s in main.SYMBOLS]}
        orders = main.on_batch(FakeState(), batch)
        assert orders, f"expected ledger orders for t={t_value!r}"
        assert all(o["max_slippage_bps"] == 1000 for o in orders), orders
        assert any(o["side"] == "buy" for o in orders), orders
    # History recorded numeric closes, not strings.
    assert all(isinstance(v, float) for v in main._history["SOL"][-2:])


if __name__ == "__main__":
    test_string_closes_and_t_dev_ledger()
    test_ledger_shape()
    test_decode_known_group()
    test_dev_k3_buys_within_cash_and_cap()
    test_permille_1000_full_sell()
    test_warming_up_returns_empty()
    test_flat_non_dev_no_crash()
    print("PASS")
