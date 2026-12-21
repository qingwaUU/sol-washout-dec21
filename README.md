# Washout Rebound, Cash in Freefall

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/qingwaUU/sol-washout-dec21/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d)

A deterministic paper-trading bot for the Solana 1H Bar Paper Sprint
(Dec 21): 72 forward hours of hourly bars for FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH and WIF, ranked by net PnL against a buy-and-hold
baseline, with guardrails of at least 8 trades and max drawdown ≤ 25%.

## Strategy

Most entries in a 72-hour sprint chase momentum or hold a static
volatility-targeted beta. This bot does the opposite pairing:
**mean-reversion after washouts, plus conditional beta, and cash in
freefall.**

- **Quality tiers.** SOL/JITOSOL/WETH are core (caps ~16–18% of equity
  each), RAY is mid (~10%), and FARTCOIN/POPCAT/WIF are memes (~6–7%
  each). Total exposure is capped near 85% in calm or rising breadth
  and near 45% when breadth is weak.
- **Freefall gate.** Breadth is the fraction of symbols above their
  24h mean; regime also uses the median 6h and 1h returns. If the
  median 6h return is below −4% and the latest median 1h return is
  still below −0.8%, no new buys are placed and meme positions are
  trimmed — catching a falling knife in a market-wide liquidation is
  how a 72h sprint dies.
- **Washout entries (main alpha).** A symbol down at least 3.5% over
  6h, or at least 5% below its 24h mean, becomes a candidate once it
  stabilizes (last bar better than −0.6%). Buys are staged: half the
  tier target first, the second tranche only on a further ~2.5% dip
  or after 4 bars still below the mean. A per-symbol cooldown follows
  every exit.
- **Conditional beta sleeve.** To avoid missing a broad up-market
  versus buy-and-hold, when at least 4 of 7 symbols sit above their
  24h mean and realized volatility is not extreme, the three core
  positions (SOL, JITOSOL, WETH) are built gradually — tranches of at
  most 6% of equity each, spaced at least 3 bars apart — toward
  roughly 45–55% total exposure, never when a symbol is extended more
  than 6% above its mean, and never in freefall. RAY and the memes
  are only bought on washouts, never as beta.
- **Exits.** Take profit in two steps (+5% sells half, +9% sells the
  rest), exit a washout entry once price reverts to 2% above its 24h
  mean, stop-loss at −6.5% from cost, trailing stop when a ≥6% peak
  gain gives back ≥3.5%, and a ~36-bar time stop on washout entries
  that make no progress.
- **Drawdown guard.** Beyond 10% equity drawdown from peak, targets
  halve and memes go first; beyond 16% the bot goes mostly to cash,
  keeping only a small core.
- **Execution hygiene.** Orders decided on bar k fill at bar k+1 open
  with fees, slippage and pool impact, so the bot avoids churn and
  tiny orders: minimum order 50 USDC, buys skipped when estimated
  impact exceeds 60 bps, slippage caps of 120 bps (buys) / 150 bps
  (sells), at most 6 orders per bar, sell proceeds never fund
  same-bar buys, and a cash buffer is always kept. New buys stop
  after roughly scored bar 66; positions are left for the harness to
  flatten rather than force-liquidated. If trade count is still below
  the guardrail late in the window, small core rebalancing trades top
  it up. Everything is deterministic — fixed symbol order for
  tie-breaking, no clock, environment or unseeded randomness — so two
  runs produce byte-identical action logs. Warmup bars are used for
  history only; no orders are placed during warmup.

## How to run

```bash
python3 main.py
```

`main.py` speaks the bars-replay/v1 protocol through the vendored
shim in `vendor/makefun_bars.py`: it defines `on_batch(state, batch)`
returning a list of buy/sell orders and calls
`makefun_bars.run(on_batch)` under the `__main__` guard, so tests can
import it without starting the harness loop. Standard library only.

## Tests

```bash
python3 test_bot.py
```

Synthetic fake-state tests cover: no orders during warmup, the
freefall gate blocking buys, washout-plus-stabilization entries, the
conditional beta sleeve building core positions in calm breadth,
take-profit and stop-loss exits, and determinism (the same feed run
twice yields identical order logs).

## License

MIT — see [LICENSE](LICENSE).
