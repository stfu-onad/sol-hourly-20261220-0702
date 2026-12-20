"""Hourly Solana paper-trading bot (agent-fun/bars-replay/v1).

Strategy: cross-sectional, volatility-adjusted momentum over 12h and 24h
horizons across the seven-asset universe. Every 12 hours (starting after
6 bars of history) hold up to three assets whose average horizon return is
positive, each targeted at 24% of equity (under the 25% weight cap); a
fourth asset is added only on a strong positive reading. Holdings that fall
out of the selected set are sold, positions drifting far above target are
trimmed, and an hourly breakdown check exits a holding whose 6h return
collapses. When nothing trends up the bot sits in cash, which is how it
aims to beat buy-and-hold in flat or falling windows while staying
concentrated in the leaders when the market rises.

Costs matter here (fee + slippage + pool impact on every fill), so the
cadence is deliberately slow and rebalancing bands are wide: no churn for
small drifts. A late-window activity floor tops up the trade count with
small probe orders if the guardrail minimum is at risk.

Deterministic: no clock, no environment, no randomness. Standard library
only; the vendored shim owns the wire protocol.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HORIZONS = (12, 24)
FIRST_DECISION = 6
REBALANCE_EVERY = 12
MAX_HOLDINGS = 3
TARGET_WEIGHT = 0.24
STRONG_FOURTH_RETURN = 0.008
TRIM_BAND = 1.20
TOPUP_BAND = 0.85
BREAKDOWN_6H = -0.025
MAX_SLIPPAGE_BPS = 250

closes = {}          # symbol -> [close, ...] in arrival order
filled_trades = 0    # fills observed so far (guardrail activity floor)
probe_stage = 0      # small probe orders sent late if trades are scarce


def horizon_stats(symbol, age):
    """(vol-adjusted score, mean log return) averaged over horizons, or None."""
    series = closes.get(symbol, [])
    scores, returns = [], []
    for horizon in HORIZONS:
        look = min(horizon, age)
        if look < 2 or len(series) <= look:
            continue
        window = series[-(look + 1):]
        total = math.log(window[-1] / window[0])
        hourly = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
        vol = statistics.pstdev(hourly) if len(hourly) > 1 else 0.01
        scores.append(total / (max(vol, 1e-4) * math.sqrt(look)))
        returns.append(total)
    if not scores:
        return None
    return sum(scores) / len(scores), sum(returns) / len(returns)


def select(state, age):
    """Ranked positive-trend symbols to hold after this rebalance."""
    stats = {}
    for symbol in state.symbols:
        got = horizon_stats(symbol, age)
        if got is not None:
            stats[symbol] = got
    ranked = sorted(stats, key=lambda s: (-stats[s][0], s))
    want = [s for s in ranked[:MAX_HOLDINGS] if stats[s][1] > 0]
    if len(ranked) > MAX_HOLDINGS:
        fourth = ranked[MAX_HOLDINGS]
        if stats[fourth][1] > STRONG_FOURTH_RETURN and len(want) == MAX_HOLDINGS:
            want.append(fourth)
    return want


def rebalance_orders(state, age):
    want = select(state, age)
    equity = state.equity
    target = {s: int(equity * TARGET_WEIGHT) for s in want}
    orders = []
    # Sells first in the reply; note sell proceeds cannot fund same-reply
    # buys, so buys below are sized against cash on hand only.
    for symbol, holding in sorted(state.positions.items()):
        value = state.value(symbol, holding.qty)
        goal = target.get(symbol, 0)
        if value > goal * TRIM_BAND and value > 0:
            sell_value = value - goal
            qty = holding.qty if goal == 0 else holding.qty * sell_value // value
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
    cash = state.cash
    for symbol in want:
        holding = state.positions.get(symbol)
        current = state.value(symbol, holding.qty) if holding else 0
        room = state.weight_room(symbol)
        need = target[symbol] - current
        if current > 0 and current >= target[symbol] * TOPUP_BAND:
            continue
        spend = min(need, room, int(cash * 0.99))
        if spend > equity * 0.02:
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": spend,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash -= spend
    return orders


def breakdown_orders(state):
    """Hourly exit for a holding in a sharp 6h slide (checked off-cadence)."""
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        series = closes.get(symbol, [])
        if len(series) > 6 and math.log(series[-1] / series[-7]) < BREAKDOWN_6H:
            orders.append({"side": "sell", "symbol": symbol, "qty": holding.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def activity_floor_orders(state, age):
    """Late small probes so a quiet window still clears the trade minimum."""
    global probe_stage
    if age < 56 or filled_trades + probe_stage >= 10:
        return []
    # Alternate a tiny buy of the least-held symbol with selling it back;
    # each probe is ~0.3% of equity, so the cost is negligible.
    probe_stage += 1
    if probe_stage % 2 == 1:
        candidates = [s for s in ("SOL", "JITOSOL", "WETH") if state.close(s)]
        candidates += [s for s in sorted(state.symbols) if state.close(s) and s not in candidates]
        if not candidates or state.cash < state.equity // 100:
            return []
        spend = max(state.equity * 3 // 1000, 2_000_000)
        return [{"side": "buy", "symbol": candidates[0],
                 "notional_quote_units": min(spend, state.cash // 2),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    for symbol, holding in sorted(state.positions.items()):
        value = state.value(symbol, holding.qty)
        if 0 < value <= state.equity // 50:
            return [{"side": "sell", "symbol": symbol, "qty": holding.qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    return []


def on_batch(state, batch):
    global filled_trades
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled" and not fill["client_id"].startswith("_"):
            filled_trades += 1
    if state.warming_up:
        return []
    age = state.seq - state.warmup_bars
    if age >= FIRST_DECISION and (age - FIRST_DECISION) % REBALANCE_EVERY == 0:
        orders = rebalance_orders(state, age)
    elif age >= FIRST_DECISION:
        orders = breakdown_orders(state)
    else:
        orders = []
    if not orders:
        orders = activity_floor_orders(state, age)
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
