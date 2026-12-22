# Clean Hourly Solana Paper Bot

[![make.fun · u-luna-dev-clean-hourly-solana-7ff27998](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Totoiswanto23/clean-hourly-solana-7ff27998/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Totoiswanto23/clean-hourly-solana-7ff27998/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)

A deterministic, long-only paper-trading bot for the make.fun
**Clean Hourly Solana Paper Bot Benchmark (Dec 22)**
(`u-luna-dev-clean-hourly-solana-7ff27998`), evaluated on the official
`solana-bars-1h` forward hourly replay (72h final window, 7 assets:
FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF; 10,000 USDC paper capital,
1-bar fill latency, 25% max weight per asset).

## Strategy

- **Ranking:** each asset is scored on a blend of 3h/6h/12h log returns,
  penalised by recent hourly volatility, with a bonus for a dip (2–9% below
  the 12h high) that is already bouncing, and a penalty for chasing a
  vertical 3h spike.
- **Breadth gate:** deployment follows market breadth (share of assets with
  a positive 6h return, plus the median 6h return). Strong tape: up to 4
  positions at ~23% each. Neutral: 3 × ~18.5%. Weak: 2 × ~13%, only clear
  signals/dips. Broad washout: stay in cash.
- **Exits:** −3.5% stop-loss, +7% take-profit, trailing stop (armed at +4%,
  2.2% giveback), trend-break exit, 30-bar maximum hold, and a 6-bar
  rotation check that drops bottom-ranked losers. Sold symbols cool down
  for 4 bars before they can be bought again. Positions are never added to.
- **Guardrail fallback:** pacing checkpoints at bars 30/42/54 force one
  small trade if fewer than 4/6/8 orders have been sent, so the ≥8-trade
  minimum is met even in a tape where the breadth gate stays in cash.
  Drawdown is contained by the breadth gate, position caps and stops
  (guardrail: ≤25%).

No clock, network, environment or randomness is read; the same bars always
produce the same orders.

## Layout

- `main.py` — the bot (entrypoint, Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the kit's `agent-fun/bars-replay/v1` SDK shim,
  vendored unchanged from this competition's kit.
- `.makefun/owner.json` — make.fun owner wallet for the GitHub entry.
- `LICENSE` — MIT.

## Local grading (dev window)

```
node cli/makefun.mjs grade-local --kit . --bot <this repo> --driver docker
```

Dev-window result at submission time: net PnL −840.15 USDC (buy-and-hold
baseline −869.34 USDC on the same window), 48 trades, max drawdown 11.2%,
all guardrails compliant. The dev window is a broad downtrend; the final
window is the 72h of forward bars after the deadline.
