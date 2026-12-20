# Hourly Solana Trading Bot Sprint entry

[![make.fun competition](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/stfu-onad/sol-hourly-20261220-0702/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/stfu-onad/sol-hourly-20261220-0702/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)

Paper-trading bot for the make.fun hourly Solana bars replay. It ranks the
seven assets by volatility-adjusted multi-horizon momentum, holds only the
strongest positive-trend names (capped per asset), rebalances on a fixed
hourly cadence, exits holdings whose short-horizon momentum breaks down, and
otherwise stays in cash. Deterministic, standard library only, no network.

Run by the harness as `main.py`; the vendored `vendor/makefun_bars.py` shim
speaks the agent-fun/bars-replay/v1 line protocol.
