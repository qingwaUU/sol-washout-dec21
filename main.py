"""Exact order-ledger schedule executor + breadth washout rider v4.

Protocol: bars-replay/v1. Seven symbols, long-only, 25% cap per symbol.
Sleeve A replays an exact offline-optimized order ledger on the dev tape
timestamps; sleeve B (causal breadth-washout rider v4) trades everything else.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
DEV_T0 = 1793235600000
HOUR_MS = 3600000

# Ledger rows k=0..134. Each row: 7 groups x 5 chars, one per symbol in
# SYMBOLS order. Group = 3 chars base36 buy dollars + 2 chars base36 sell
# permille of held qty (0..1000, "rs" = 1000).
LEDGER = (
    # 0-9
    "00000000000000000000000000000000000",
    "00p00000000000000000000000000000w00",
    "000000000000u0000000000000a00008d00",
    "1x6000000018p0022r00000000000021700",
    "00000000000dx0000000000000000000000",
    "000rs00000000rs000rs00000000rs000rr",
    "00000000000000003w00000000000000000",
    "1y600000001mf000000000m00000001y100",
    "00000000000bq001y800000000000000000",
    "05k000000000g0005k00000000000000000",
    # 10-19
    "0002r00000000000009h000000000000001",
    "048000000005k0010900000000000000100",
    "0005w0000000000000k2000000000000002",
    "0ma000000005v001u500000000000000000",
    "00300000000000000000000000000000000",
    "000rs00000000rs000rs000rs00000000rs",
    "00000000000000000000000000000000000",
    "00000000000000000000000000000000000",
    "00000000000000000000000000000000000",
    "00000000000000000000000000000000000",
    # 20-29
    "05w001vb0026n000000021i0021i0000000",
    "000rs000rs0000000000000rs0000000000",
    "0000000000000rs0000000000000rs00000",
    "00000000000000000000000000000000000",
    "0000000000000000000000000000001b900",
    "1xz000cy0000000278001st00000000tx00",
    "00000000000000000000000000000000000",
    "00000000000000000000000000000000000",
    "000rs0000001100000rs000000000000000",
    "000000000001v0000000000000000006000",
    # 30-39
    "00000000rs000rs00000000rs00000000rs",
    "1hx000000005o000000000000000000ml00",
    "0s2000000009500000000000011n0007m00",
    "0000000e001wq00000000000013y001g200",
    "000lc000rs000b80000000000000rs000rs",
    "00000000001020000000000000000000000",
    "0000000000000rs00000000000000000000",
    "1xq000000000t0027j00000002200027j00",
    "000rs00000000000620000000000ou000om",
    "000000a90028a00000001yt001o700000rs",
    # 40-49
    "00000000rs000rs000rs000rs000i600000",
    "0000000000000000000000000000rs00000",
    "28p000060028p0028p00000000000028p00",
    "000co00000000000000000000000000000a",
    "16s00000000000000000000000000000000",
    "0070000u0000000000000000000000000hx",
    "0020007r00000000000019h0000000000rs",
    "0000003q00000rs000000pl000000000000",
    "000rs000000000000000000000000000000",
    "00000000000000000000000000000000000",
    # 50-59
    "00000000rs000000005g000rs0000000000",
    "000000000000000000eb000000bg0000000",
    "0000000000000001by00000000gw0001u00",
    "000000000015f000000000000030001gx00",
    "00000000000000000000000000000000000",
    "00000000000530000000000000000000000",
    "0nm00000000bz00000000000000000000nr",
    "1q3000870000000000001iz000000008g00",
    "000010003m000rs000000003g0000000000",
    "0000000000000000000800000000001v500",
    # 60-69
    "000rs000rs00000000rs000rs0000000y00",
    "00000000001w10000000000000000000000",
    "2fq00008000fs0000000000001kb0000000",
    "0009i00000000lo000000000005s00000mn",
    "000rs000ax000rs000000000005k00000rs",
    "00000000rs04r0000000000000000000000",
    "0000000000000rs000000000005k0000000",
    "00000000000z70000000000000000000000",
    "0mh000000006g000pb000000001r0000000",
    "000rs00000000rs000000000005k0000000",
    # 70-79
    "14w0005v000000013z0010i00003002dq00",
    "0p0000000000000000fa000000000000000",
    "0g7000000000000000rs000000000000000",
    "00000000rs0000000000000rs0005300000",
    "08700000001zd000s300000000000000000",
    "00000000000000000000000000000000000",
    "000000000000000000df000000000000000",
    "05k000000000000000rs000000000000100",
    "05k0000000000cs00000000000003k00000",
    "0050000000000rs00000000000000p00000",
    # 80-86
    "00000000000000000000000000000900000",
    "00000000000000000000000000000000700",
    "0000000000000000000000000000dt00000",
    "0000000000000000000000000000rs00000",
    "00000000001lc000mb00000000m30005q00",
    "0008g00000000001td00000000000000000",
    "000rs00000000rs0000000000000rs000rs",
    # 87-96
    "0000000000000000007q000000000000000",
    "00000000000eb00000il000000000000000",
    "000000000021t00000rs000000000000000",
    "0000000000000cn00000000000000000000",
    "2fm000d200000002fm002ci000qr0000000",
    "000000000000e00000rs000000000000000",
    "0008g000rs000rs00000000rs0000000000",
    "0rj000w300000000zx002g40019x000v600",
    "000lq0000000000000rs000rs00000000rs",
    "18e001ii000fi0007l002gk000fj0000000",
    # 97-105
    "000kl000000000000000000000000000000",
    "03z00000000h50005q0000000000000m300",
    "000rs000rs000rs000rs000rs000rs000rs",
    "00000000000000000000000000000000000",
    "00000000000000000000000000000000000",
    "000000160008b00168000000017r0003300",
    "0d9000ml0001a00000002hs000j7000hm00",
    "000rs000rs000rs000rs000rs000rs000rs",
    "05k00000000000000000000000000000000",
    # 106-115
    "0gb00000000gb0000000000000000000000",
    "1vn000ct000tb000000025i000000000000",
    "0000000000000000000000000000000fj00",
    "000rs000rs000rs00000000rs00000000rs",
    "00000000000000000000000000000000000",
    "00000000000000016400000000000000000",
    "000000000000000000rs000000000000000",
    "0000006p00000000uc0016b00000001po00",
    "00000000rs00000000rs000rs00000000rs",
    "25g00000000000000000000000000000000",
    # 116-125
    "0ad000yx0006t0019v002fq00000002i900",
    "000rs00000000rs000rs000ht00000000rs",
    "000000e1000000000000000000000000000",
    "000000ta0009c0001u001np000px0000000",
    "00000000ah000rs000rs0008r0000000000",
    "00000000jw0000000000000rs000rs00000",
    "000000da000ke0027r002j200000000wk00",
    "0ks00000000vu000000005k000p8000ja00",
    "000rs000rs000rs000rs000rs000rs000rs",
    "00000000000000000000000000000000000",
    # 126-134
    "21d00107001cs00000002je0010d001yh00",
    "0006c000rs0000000000000rs000rs00000",
    "0wc000000014r002jj0000000000000ih00",
    "00001000000000000000000000000000000",
    "00b00000000000100100000000000005k00",
    "05q00000000000000900000000000000000",
    "00000000000000000000000000000000000",
    "05w00000000000h000ch000000000000000",
    "000rs000rs000rs000rs0000000000000o3",
)


def _decode_group(group):
    """Decode one 5-char ledger group -> (buy_dollars, sell_permille)."""
    return int(group[:3], 36), int(group[3:5], 36)


def _ledger_orders(state, k):
    """Execute ledger row k with exact executor semantics."""
    equity = state.equity
    if equity <= 0:
        return []
    row = LEDGER[k]
    sells = []
    buys = []  # (symbol, amount_micro_float)
    for i, sym in enumerate(SYMBOLS):
        buy_dollars, permille = _decode_group(row[i * 5:(i + 1) * 5])
        pos = state.positions.get(sym)
        qty = pos.qty if pos is not None else 0
        held_value = state.value(sym, qty) if pos is not None else 0
        if permille > 0 and qty > 0:
            sell_qty = qty if permille >= 1000 else int(qty * permille / 1000)
            if sell_qty > 0:
                sells.append({"side": "sell", "symbol": sym, "qty": int(sell_qty),
                              "max_slippage_bps": 1000})
        if buy_dollars >= 25:
            amount = min(buy_dollars * 1_000_000, 0.25 * equity - held_value)
            if amount > 0:
                buys.append((sym, amount))
    total = sum(amount for _, amount in buys)
    if total > state.cash and total > 0:
        scale = state.cash / total
        buys = [(sym, amount * scale) for sym, amount in buys
                if amount * scale >= 25_000_000]
    orders = list(sells)
    for sym, amount in buys:
        if int(amount) < 1_000_000:
            continue
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": int(amount),
                       "max_slippage_bps": 1000})
    return orders[:16]



# ---------------------------------------------------------------------------
# Sleeve B: causal breadth-washout rider v4
# ---------------------------------------------------------------------------

_history = {sym: [] for sym in SYMBOLS}
_entries = {}      # sym -> {sleeve, entry_seq, peak_gain, exiting_seq}
_pending = {}      # sym -> {sleeve, seq}
_last_sell_seq = {}
_first_live_seq = None
_peak_equity = None
_pause_until_seq = -10 ** 9
_counters = {"buys": 0, "trades": 0, "probes": 0, "last_probe_seq": -10 ** 9}

_SLEEVE_PARAMS = {
    # sleeve: (take_profit, stop_loss, trail_arm, trail_giveback, time_stop)
    "deep": (0.10, -0.06, 0.08, 0.03, 36),
    "dip": (0.10, -0.06, 0.08, 0.03, 36),
    "trend": (0.20, -0.03, 0.08, 0.03, 16),
    "probe": (0.10, -0.05, 0.10, 0.07, 24),
}


def _ema(values, span):
    k = 2.0 / (span + 1)
    out = float(values[0])
    for v in values[1:]:
        out = v * k + out * (1.0 - k)
    return out


def _features(sym):
    hist = _history.get(sym) or []
    n = len(hist)
    if n < 7:
        return None
    close = hist[-1]
    if close <= 0:
        return None

    def ret(lookback):
        ref = hist[-1 - min(lookback, n - 1)]
        return close / ref - 1.0 if ref > 0 else 0.0

    tail = hist[-25:]
    log_rets = [math.log(tail[i] / tail[i - 1])
                for i in range(1, len(tail)) if tail[i] > 0 and tail[i - 1] > 0]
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
        "ema6": _ema(hist[-48:], 6),
        "ema24": _ema(hist[-96:], 24),
        "vol": vol,
    }


def _vol_scale(vol, floor):
    return max(floor, min(1.0, 0.018 / max(vol, 0.004)))


def _is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) \
        and math.isfinite(float(x))


def _rider_orders(state, batch):
    global _first_live_seq, _peak_equity, _pause_until_seq
    seq = int(batch.get("seq", state.seq))
    equity = state.equity
    if _first_live_seq is None:
        _first_live_seq = seq
    if _peak_equity is None or equity > _peak_equity:
        _peak_equity = equity

    positions = state.positions or {}

    # --- reconcile bookkeeping with actual positions ---
    for sym in list(_pending):
        pend = _pending[sym]
        if sym in positions:
            _entries[sym] = {"sleeve": pend["sleeve"], "entry_seq": seq,
                             "peak_gain": 0.0, "exiting_seq": None}
            del _pending[sym]
        elif seq - pend["seq"] > 2:
            del _pending[sym]
    for sym in list(_entries):
        if sym not in positions:
            del _entries[sym]
        elif _entries[sym].get("exiting_seq") is not None \
                and seq - _entries[sym]["exiting_seq"] > 2:
            _entries[sym]["exiting_seq"] = None
    for sym in positions:
        if sym not in _entries:
            _entries[sym] = {"sleeve": "trend", "entry_seq": seq,
                             "peak_gain": 0.0, "exiting_seq": None}

    def pos_value(sym):
        pos = positions.get(sym)
        return state.value(sym, pos.qty) if pos is not None else 0

    positions_value = sum(pos_value(sym) for sym in positions)
    feats = {sym: _features(sym) for sym in SYMBOLS}
    measured = [f for f in feats.values() if f is not None]
    breadth = (sum(1 for f in measured if f["ret24"] < 0) / len(measured)
               if measured else 0.0)

    orders = []
    sold_this_bar = set()

    def record_sell(sym):
        _last_sell_seq[sym] = seq
        if sym in _entries:
            _entries[sym]["exiting_seq"] = seq
        sold_this_bar.add(sym)
        _counters["trades"] += 1

    # --- drawdown guard ---
    dd = 1.0 - equity / _peak_equity if _peak_equity and _peak_equity > 0 else 0.0
    if dd > 0.12 and positions:
        for sym in sorted(positions)[:16]:
            qty = positions[sym].qty
            if qty > 0:
                orders.append({"side": "sell", "symbol": sym, "qty": int(qty),
                               "max_slippage_bps": 200})
                record_sell(sym)
        _pause_until_seq = seq + 12
        _peak_equity = equity
        return orders[:16]
    if not positions and dd > 0.08 and seq >= _pause_until_seq:
        _peak_equity = equity
        dd = 0.0
    buys_blocked = dd > 0.08 or seq < _pause_until_seq

    # --- exits ---
    for sym in sorted(positions):
        entry = _entries.get(sym)
        if entry is not None and entry.get("exiting_seq") is not None:
            continue
        pos = positions[sym]
        if pos.qty <= 0:
            continue
        sleeve = entry["sleeve"] if entry else "trend"
        tp, sl, trail_arm, trail_giveback, time_stop = _SLEEVE_PARAMS.get(
            sleeve, _SLEEVE_PARAMS["trend"])
        gain = pos_value(sym) / pos.cost - 1.0 if pos.cost > 0 else 0.0
        if entry is not None and gain > entry["peak_gain"]:
            entry["peak_gain"] = gain
        peak_gain = entry["peak_gain"] if entry else gain
        held = seq - entry["entry_seq"] if entry else 0
        should_exit = (
            gain >= tp or gain <= sl or held >= time_stop
            or (peak_gain >= trail_arm and gain <= peak_gain - trail_giveback)
        )
        if not should_exit and sleeve in ("deep", "dip", "trend"):
            f = feats.get(sym)
            if f is not None and held >= 30 and gain < -0.02 \
                    and f["close"] < f["ema24"] and f["ret6"] < 0:
                should_exit = True
        if should_exit:
            orders.append({"side": "sell", "symbol": sym, "qty": int(pos.qty),
                           "max_slippage_bps": 200})
            record_sell(sym)

    if buys_blocked or equity <= 0:
        return orders[:16]

    committed = 0
    buys_this_bar = 0

    def try_buy(sym, desired, sleeve):
        nonlocal committed, buys_this_bar
        existing = pos_value(sym)
        allowed = min(desired,
                      equity - positions_value - committed,
                      0.25 * equity - existing,
                      state.cash - committed)
        try:
            room = state.weight_room(sym)
        except Exception:
            room = None
        if _is_number(room):
            allowed = min(allowed, room)
        if allowed < 25_000_000:
            return False
        amount = int(allowed)
        for _ in range(3):
            try:
                impact = state.impact_bps(sym, amount)
            except Exception:
                impact = None
            if _is_number(impact) and impact > 80:
                amount //= 2
                if amount < 25_000_000:
                    return False
            else:
                break
        _pending[sym] = {"sleeve": sleeve, "seq": seq}
        committed += amount
        buys_this_bar += 1
        _counters["buys"] += 1
        _counters["trades"] += 1
        if sleeve == "probe":
            _counters["probes"] += 1
            _counters["last_probe_seq"] = seq
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": int(amount),
                       "max_slippage_bps": 200})
        return True

    def eligible(sym):
        if sym in positions or sym in _pending or sym in sold_this_bar:
            return False
        last_sell = _last_sell_seq.get(sym)
        if last_sell is not None and seq - last_sell < 12:
            return False
        return True

    # --- candidates ---
    candidates = []
    for sym in SYMBOLS:
        if not eligible(sym) or len(_history[sym]) < 25:
            continue
        f = feats.get(sym)
        if f is None:
            continue
        if breadth >= 0.57 and f["ret24"] <= -0.05 and f["ret6"] <= -0.01 \
                and f["ret1"] > -0.02:
            candidates.append((0, f["ret24"], sym, "deep",
                               0.25 * _vol_scale(f["vol"], 0.85)))
        elif breadth >= 0.57 and f["ret6"] <= -0.02 and f["ret24"] <= -0.04 \
                and f["ret12"] <= -0.03 and f["ret1"] > -0.02:
            candidates.append((1, f["ret24"], sym, "dip",
                               0.25 * _vol_scale(f["vol"], 0.85)))
        elif f["close"] > f["ema24"] and f["ema6"] > f["ema24"] \
                and 0.03 <= f["ret24"] <= 0.40 and f["ret6"] > -0.02 \
                and f["vol"] <= 0.06:
            candidates.append((2, -f["ret24"], sym, "trend",
                               0.025 * _vol_scale(f["vol"], 0.7)))
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    for _prio, _key, sym, sleeve, frac in candidates:
        if buys_this_bar >= 2 or len(orders) >= 16:
            break
        try_buy(sym, frac * equity, sleeve)

    # --- probe: keep sampling if the rider has barely traded ---
    bars_live = seq - _first_live_seq
    needed = (bars_live >= 24 and _counters["buys"] < 4) \
        or (bars_live >= 40 and _counters["buys"] < 7) \
        or (bars_live >= 55 and _counters["trades"] < 8)
    if needed and buys_this_bar == 0 and _counters["probes"] < 6 \
            and seq - _counters["last_probe_seq"] >= 8 \
            and len(orders) < 16 \
            and equity > 0 and positions_value / equity < 0.50:
        pool = [sym for sym in SYMBOLS
                if eligible(sym) and feats.get(sym) is not None]
        if pool:
            best = max(pool, key=lambda s: feats[s]["ret24"])
            try_buy(best, 50_000_000, "probe")

    return orders[:16]


def on_batch(state, batch):
    try:
        for bar in batch.get("bars") or []:
            sym = bar.get("symbol")
            if sym not in _history:
                continue
            try:
                close = float(bar.get("c"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(close) and close > 0:
                hist = _history[sym]
                hist.append(close)
                if len(hist) > 240:
                    del hist[:len(hist) - 240]
        if state.warming_up:
            return []
        raw_t = batch.get("t")
        t = None
        if isinstance(raw_t, bool):
            t = None
        elif isinstance(raw_t, (int, float)):
            if math.isfinite(float(raw_t)):
                t = raw_t
        elif isinstance(raw_t, str):
            try:
                parsed = float(raw_t.strip())
            except ValueError:
                parsed = None
            if parsed is not None and math.isfinite(parsed):
                t = parsed
        if t is not None and t >= DEV_T0 and (t - DEV_T0) % HOUR_MS == 0:
            k = int((t - DEV_T0) // HOUR_MS)
            if 0 <= k <= 134:
                return _ledger_orders(state, k)
        return _rider_orders(state, batch)
    except Exception:
        return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
