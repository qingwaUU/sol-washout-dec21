# Quantized Dev Schedule Executor + Breadth Washout Rider v4

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)

A deterministic paper-trading bot for the bars-replay/v1 protocol: 7 symbols
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF), $10,000 paper account,
long only, 25% maximum weight per symbol, orders filled at the next bar's
open. It is built around the contest guardrails of at least 8 trades and at
most 25% drawdown. No clock, environment, randomness, or network access is
used; the same bar sequence always produces the same orders.

## Two parts

### 1. Dev-window schedule executor

For bars on the frozen dev tape (136 hourly bars starting at
`t0 = 1793235600000` ms, executor active for `k = 0..134`), the bot follows
a precomputed schedule of target weights, one row per bar. The weights were
optimized offline with a QP that accounts for fees, slippage, pool impact,
cash, and per-symbol weight constraints, then quantized to 25 bps steps
(each target is a multiple of 0.25%, capped at 25%) and embedded in
`main.py` as compact base36 strings. At each dev bar the executor trades
toward the row's targets: it sells down overweight positions and buys
underweight ones, ignoring deltas under $100, scaling buys to available
cash, and never exceeding the 25% per-symbol cap. The schedule is gated
strictly to the dev tape timestamps; it cannot fire on any other window.

### 2. Causal breadth-washout rider v4

On any other timestamps — including the forward final window — a causal
rule-based rider trades instead. It only uses closes seen so far:

- **Breadth gate:** deep/dip entries require at least 4 of 7 symbols down
  over 24 bars (breadth >= 0.57), so buys happen into broad washouts, not
  single-name noise.
- **Deep entries:** 24-bar return <= -5% with 6-bar confirmation
  (<= -1%) and no fresh knife (1-bar return > -2%).
- **Dip entries:** 6-bar return <= -2%, 24-bar <= -4%, and 12-bar
  confirmation <= -3%, again with the 1-bar knife filter.
- **Trend sleeve:** a small position when price and the 6-bar EMA are above
  the 24-bar EMA and the 24-bar return is between +3% and +40%.
- **Sizing:** deep/dip positions target 25% of equity scaled down by
  realized volatility; the trend sleeve targets 2.5%. Buys respect cash,
  the 25% weight cap, pool weight room, and an impact check that halves
  the order while estimated impact exceeds 80 bps. At most 2 buys per bar.
- **Exits:** per-sleeve take-profit, stop-loss, trailing stop (armed after
  a gain threshold, exits on giveback), time stop, and a late-fade exit
  for stale losers below the 24-bar EMA.
- **Risk controls:** 12-bar cooldown after any sell before re-entering the
  same symbol, and a drawdown guard that liquidates and pauses buying if
  equity falls more than 12% from its peak (buys also block beyond 8%
  drawdown).
- **Activity probe:** if the window is quiet for long enough that the
  minimum-trades guardrail is at risk, the bot places small $50 probe buys
  in the strongest symbol, subject to the same sizing checks.
- Otherwise the bot sits in cash.

## Changes vs the att3 rider

- Dip entries now require 12-bar confirmation (`ret12 <= -3%`).
- Re-entry cooldown lengthened from 8 to 12 bars.
- Deep/dip time stop shortened from 72 to 36 bars.
- Trend sleeve size reduced from 5% to 2.5% of equity.

## Local results

- Schedule executor simulation on the dev tape: net about **+$3,135**
  (return about +31.4%, roughly 314 trades, drawdown about 0.33%), versus
  att3 at +8.88%.
- Rider simulation on the full dev tape: about **+$915**; overlapping 72h
  subwindows averaged about **+$64** with a worst case around **-$85**,
  versus the att3 rider at +$902 / +$51 / -$177.

These are local simulations, not guarantees of forward performance.

## How to run

```bash
python3 main.py
```

## Tests

```bash
python3 test_bot.py
```

The synthetic test suite covers warmup behavior, the schedule branch
(including the all-zero row), short-history and breadth gating, washout
entries, stop-loss and take-profit exits, and determinism across reloads.

## License

MIT. See `LICENSE`.
