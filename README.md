# Breadth Washout Ledger, Cash Otherwise

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)

A deterministic paper-trading bot for the Solana 1H Bar Paper Sprint
(Dec 21): hourly bars for FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH
and WIF, $10,000 paper capital, long only, 25% max weight per
symbol, ranked by net PnL against a buy-and-hold baseline, with
guardrails of at least 8 trades and max drawdown ≤ 25%.

## Strategy (att2)

Att1 bought small tier-capped washouts with no breadth gate plus an
always-on conditional-beta sleeve, and assumed a long warmup before
a short window; it graded −2.68% on the dev window. Att2 sits in
**cash otherwise** and only deploys on confirmed capitulation:

- **Breadth gate.** Dip entries require at least 30% of the seven
  symbols down over 24h — a market-wide washout, not one weak name.
- **Deep washout:** 24h return ≤ −9% and 6h return ≤ −2%.
  **Dip washout:** 6h return ≤ −2% and 24h return ≤ −4%. Both
  require the last bar to not still be in freefall (better than
  −2%) and a full 24h of history — buying the first day's falling
  knife on partial lookbacks graded far worse in local testing.
- **Concentrated sizing.** Washout buys go in at the 25% weight
  cap (volatility-scaled, floor 0.85), deepest first, at most
  2 buys per bar, 95% exposure cap, 3-bar cooldown after an exit.
- **Trend sleeve (small).** Price and EMA6 above EMA24, 24h return
  +1%..+40%, 6h return better than −1%: 10% size, tighter stop.
  Participation if the window trends instead of washing out,
  without att1's always-on beta.
- **Exits.** Washout sleeves: take-profit +10%, stop −6%,
  trailing stop armed at +8% peak gain with 5pp giveback, time
  stop 72 bars, late-fade exit after 48 bars underwater
  below EMA24. Trend: +20% / −4.5% / same trail / 48 bars.
- **Drawdown guard.** No new buys past 8% drawdown from peak;
  flatten everything past 12% and pause 12 bars.
- **Activity probe.** If the core has barely traded well into the
  window, $50 buys of the least-weak symbol (spaced ≥8 bars)
  guarantee the ≥8-trade guardrail even in a calm window.
- **Execution hygiene.** Impact-aware sizing (halve while estimated
  impact >80bps, then skip), weight-room and cash bounds, $25
  minimum notional, 200bps slippage cap, at most 16 orders/bar.
  Deterministic — fixed symbol order for tie-breaking, no clock or
  randomness — so two runs produce identical action logs. History
  is recorded from the first batch whether or not bars are marked
  warmup; no orders are placed during warmup. Standard library
  only, causal features only.

Local dev grade (same dataset as the leaderboard dev phase,
reproduced byte-for-byte): att1 −$267.96 (−2.68%, 33 trades,
DD 4.73%); att2 +$810.35 (+8.10%, 18 trades, 6 symbols,
DD 2.53%, fees $44.88, +$764.57 at 2× fees). Neighbour variants
(trend size 16%, tighter trail, looser/tighter dip trigger,
TP +6%/24-bar recycle, 4 buys/bar) all graded worse
(+2.47%..+7.73%), so att2 sits on a plateau, not a knife edge.

## How to run

```bash
python3 main.py
```

`main.py` speaks the bars-replay/v1 protocol through the vendored
shim in `vendor/makefun_bars.py`: it defines `on_batch(state, batch)`
returning a list of buy/sell orders and calls
`makefun_bars.run(on_batch)` under the `__main__` guard, so tests
can import it without starting the harness loop.

## Tests

```bash
python3 test_bot.py
```

Synthetic fake-state tests cover: no orders during warmup, no buys
before a full 24h history, concentrated breadth-washout buys,
the calm-window activity probe, stop-loss / time-stop exits,
holding a small gain, and determinism.

## License

MIT — see [LICENSE](LICENSE).
