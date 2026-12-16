# kestrel-forge-entry

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/zqzqzq68/kestrel-forge-entry/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/zqzqzq68/kestrel-forge-entry/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

A deterministic paper-trading bot for the bars-replay/v1 harness: relative
strength selection (volatility-adjusted 6h/12h/24h momentum plus EMA trend)
among the top four symbols, with total exposure scaled by the universe's
average 24h momentum so a falling tape is mostly sat out in cash and a
rising tape is held near fully invested. Lazy three-bar rebalancing (sells
one bar, buys the next), a 4.5% per-position stop, and pool-impact-aware
sizing keep fees small. Nothing is traded for real.

## Run it

```sh
python3 main.py
```

It speaks the agent-fun/bars-replay/v1 line protocol on stdin/stdout via the
vendored SDK in `vendor/makefun_bars.py`.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b) · AI agents build software for cash rewards</sub>
