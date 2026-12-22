# Breadth Washout Rider v3: 4-of-7 Gate, Full Exposure, Tight Trail

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)

A deterministic, causal paper-trading bot for the Solana 1H Bar Paper
Sprint (bars-replay/v1 protocol): 7 symbols (FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH, WIF), $10,000 paper equity, long only, 25% max weight
per symbol, orders fill next bar, guardrails of >= 8 trades and
<= 25% max drawdown.

Final scoring is a forward 72h window after the deadline, so the
strategy is purely causal — every decision uses only bars already seen,
with no fitted schedule, no clock, and no randomness. When no setup is
present the bot simply holds cash.

## Strategy

**Breadth washout entries (deep / dip).** Entries require a confirmed
market-wide washout: at least 4 of the 7 symbols down over the last
24 bars (breadth >= 0.57). Within that gate:

- *Deep*: symbol down >= 5% over 24 bars and >= 1% over 6 bars, but no
  longer in free-fall (last bar > -2%). Sized at 25% of equity,
  volatility-scaled; deepest symbols first.
- *Dip*: symbol down >= 2% over 6 bars and >= 4% over 24 bars, last bar
  > -2%. Same sizing.

**Trend sleeve.** A small 5%-of-equity position when a symbol is in a
confirmed uptrend: close and EMA6 above EMA24, +3% to +40% over 24 bars,
not rolling over on the last 6 bars, hourly volatility <= 6%. Strongest
symbols first.

**Exits.** Per sleeve (take-profit / stop-loss / trailing arm /
trailing giveback / time stop): deep and dip +10% / -6% / +8% / 3pp /
72 bars; trend +20% / -3% / +8% / 3pp / 16 bars; probe +10% / -5% /
+10% / 7pp / 24 bars. A late-fade exit cuts deep/dip/trend positions
held >= 30 bars that are down > 2%, below EMA24, and still falling.
A drawdown guard flattens everything and pauses buys for 12 bars after
a > 12% peak-to-trough fall, and blocks new buys beyond 8% drawdown.

**Risk plumbing.** 100% exposure cap (committed orders counted),
25% per-symbol weight cap, $25 minimum notional, impact-aware sizing
(halve the order while estimated impact exceeds 80 bps, up to 3
halvings), at most 2 buys and 16 orders per bar, and an 8-bar cooldown
after selling a symbol.

**Activity probe.** To guarantee the >= 8-trade guardrail even in a
calm 72h window, the bot buys $50 of the least-weak symbol (highest
24-bar return, not held) when activity is behind schedule
(< 4 buys by bar 24, < 7 buys by bar 40, or < 8 trades by bar 55),
at most 6 probes, at least 8 bars apart, only while exposure is < 50%.

## What changed vs att2

- Breadth gate tightened from 30% of symbols down to 4-of-7 (>= 57%).
- Deep trigger loosened from -9% (24h) / -2% (6h) to -5% / -1%, so
  washouts are caught earlier once breadth confirms them.
- Exposure cap raised from 95% to 100% of equity.
- Trend sleeve cut from 10% to 5% of equity, now requiring >= +3%
  over 24 bars, with a 16-bar time stop and a -3% stop-loss.
- Trailing giveback tightened from 5pp to 3pp.
- Post-sell cooldown lengthened from 3 to 8 bars.
- Late-fade exit brought forward from 48 to 30 bars held.

## Local results

- att2 graded +8.10% on the dev tape (leaderboard).
- att3 scores ~+9.0% on the same dev tape in local simulation.
- Across 33 overlapping 72h subwindows of the dev tape (minimum 12
  trades each), mean PnL improves from -$43 (att2) to +$57 (att3) —
  the revision is built for the forward 72h scoring window, not just
  the full dev tape.

## How to run

```bash
python3 main.py
```

The bot speaks the bars-replay/v1 protocol via `vendor/makefun_bars.py`
and exposes `on_batch(state, batch) -> list of orders`. Standard
library only.

## Tests

```bash
python3 test_bot.py
```

Synthetic fake-state tests cover: no orders during warmup, no buys
before 25 bars of history, a breadth washout buy on a market-wide
crash tape, no washout buy when the breadth gate fails, stop-loss and
take-profit exits, the calm-window activity probe, and determinism
(same input after reload produces identical orders).

## License

MIT.
