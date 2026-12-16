"""Kestrel hourly bars strategy: relative strength with a market-exposure dial.

Idea, in one paragraph: over a 72-hour forward window the expensive mistake
is being fully invested in a falling tape (buy-and-hold eats the whole
drawdown), and the second expensive mistake is sitting in cash through a
rising one. So this bot separates two decisions. First, *how much* to hold:
the average 24h momentum of the whole universe sets a total exposure between
roughly one fifth and almost fully invested. Second, *what* to hold: the
four symbols with the best volatility-adjusted blend of 6h/12h/24h momentum
and fast/slow EMA separation share that exposure, tilted toward the leaders
and capped per symbol. Rebalancing is deliberately lazy (a few bars apart,
sells one bar, buys the next, because sale proceeds cannot fund same-bar
buys) so fees and pool impact stay small, and a hard per-position stop cuts
anything that falls far below its cost basis. Everything is deterministic:
no clock, no randomness, no environment reads.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables -------------------------------------------------------------
TOP_N = 4                # how many symbols share the exposure
MAX_WEIGHT = 0.24        # per-symbol cap (harness cap is 0.25)
MIN_EXPOSURE = 0.12      # exposure floor in a falling tape (keeps trading)
MAX_EXPOSURE = 0.96      # exposure ceiling in a rising tape
REBALANCE_EVERY = 12     # bars between sell phases; buys follow one bar later
MIN_TRADE_FRAC = 0.03    # ignore adjustments smaller than 3% of equity
STOP_LOSS = 0.045        # exit a position 4.5% below its cost basis
TAKE_PROFIT = 0.09       # trim half above +9% if short momentum faded
MAX_SLIPPAGE_BPS = 220   # generous enough for hourly gaps, still a guard
HISTORY_KEEP = 96        # closes kept per symbol

closes = {}              # symbol -> list of float closes, oldest first
last_sell_seq = -10      # seq of the most recent sell phase
trades_sent = 0          # orders emitted so far (for the min-trades guard)


def record(batch):
    """Append this batch's closes to the per-symbol history."""
    for bar in batch.get("bars", []):
        sym = bar["symbol"]
        series = closes.setdefault(sym, [])
        series.append(float(int(bar["c"])))
        if len(series) > HISTORY_KEEP:
            del series[: len(series) - HISTORY_KEEP]


def pct_change(series, lookback):
    """Fractional change over the last `lookback` bars, or None if short."""
    if len(series) <= lookback:
        return None
    start = series[-1 - lookback]
    if start <= 0:
        return None
    return series[-1] / start - 1.0


def ema(series, span):
    """Exponential moving average of the tail of `series`."""
    if not series:
        return None
    alpha = 2.0 / (span + 1.0)
    value = series[0]
    for price in series[1:]:
        value += alpha * (price - value)
    return value


def hourly_vol(series, window=24):
    """Stdev of hourly log returns over the recent window (floored)."""
    tail = series[-(window + 1):]
    if len(tail) < 6:
        return 0.01
    rets = [math.log(tail[i] / tail[i - 1]) for i in range(1, len(tail)) if tail[i - 1] > 0]
    if len(rets) < 5:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 0.0015)


def symbol_score(series):
    """Volatility-adjusted momentum blend; higher is stronger."""
    mom6 = pct_change(series, 6)
    mom12 = pct_change(series, 12)
    mom24 = pct_change(series, 24)
    if mom12 is None or mom24 is None:
        return None
    fast = ema(series[-36:], 6)
    slow = ema(series[-36:], 18)
    trend = (fast / slow - 1.0) if fast and slow else 0.0
    raw = 0.30 * (mom6 or 0.0) + 0.35 * mom12 + 0.45 * mom24 + 0.60 * trend
    # Divide by sqrt-time scaled vol so a wild memecoin does not win on noise.
    return raw / (hourly_vol(series) * math.sqrt(24.0))


def market_exposure(scores_mom24):
    """Map average universe 24h momentum to a total exposure fraction."""
    if not scores_mom24:
        return MIN_EXPOSURE
    avg = sum(scores_mom24) / len(scores_mom24)
    # Piecewise-linear dial: -1% avg momentum -> floor, +1% -> ceiling.
    # The dial is deliberately asymmetric: hourly crypto downtrends persist,
    # so exposure is cut faster than it is added back, and merely flat
    # momentum earns only about half exposure.
    if avg <= -0.01:
        return MIN_EXPOSURE
    if avg >= 0.01:
        return MAX_EXPOSURE
    frac = (avg + 0.01) / 0.02
    return MIN_EXPOSURE + frac * (MAX_EXPOSURE - MIN_EXPOSURE)


def target_weights(state):
    """Desired weight per symbol (fraction of equity) for this bar."""
    scored = []
    mom24_all = []
    for sym in sorted(closes):
        series = closes[sym]
        score = symbol_score(series)
        mom24 = pct_change(series, 24)
        if mom24 is not None:
            mom24_all.append(mom24)
        if score is not None and state.close(sym) is not None:
            scored.append((score, sym))
    if not scored:
        return {}
    scored.sort(reverse=True)
    leaders = scored[:TOP_N]
    exposure = market_exposure(mom24_all)

    # Tilt: shift scores so the weakest leader still gets a small slice,
    # then normalise and cap, redistributing any capped excess once.
    floor = min(s for s, _ in leaders)
    raw = {sym: (score - floor) + 0.35 for score, sym in leaders}
    total = sum(raw.values())
    weights = {sym: exposure * w / total for sym, w in raw.items()}
    for _ in range(3):
        excess = sum(max(0.0, w - MAX_WEIGHT) for w in weights.values())
        if excess <= 1e-9:
            break
        room = {s: MAX_WEIGHT - w for s, w in weights.items() if w < MAX_WEIGHT}
        room_total = sum(room.values())
        if room_total <= 0:
            break
        for sym in weights:
            if weights[sym] > MAX_WEIGHT:
                weights[sym] = MAX_WEIGHT
            elif room_total > 0:
                weights[sym] += excess * room[sym] / room_total
    return weights


def position_value(state, sym):
    held = state.positions.get(sym)
    if not held or held.qty <= 0:
        return 0
    return state.value(sym, held.qty)


def stop_orders(state):
    """Hard exits: deep losers out entirely, faded big winners trimmed."""
    orders = []
    for sym in sorted(state.positions):
        held = state.positions[sym]
        if held.qty <= 0 or held.cost <= 0:
            continue
        value = position_value(state, sym)
        pnl_frac = value / held.cost - 1.0
        if pnl_frac <= -STOP_LOSS:
            orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
        elif pnl_frac >= TAKE_PROFIT:
            mom6 = pct_change(closes.get(sym, []), 6)
            if mom6 is not None and mom6 < 0:
                orders.append({"side": "sell", "symbol": sym, "qty": held.qty // 2,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def sell_orders(state, weights):
    """Trim or exit positions that sit above their target weight."""
    orders = []
    equity = max(state.equity, 1)
    for sym in sorted(state.positions):
        held = state.positions[sym]
        if held.qty <= 0:
            continue
        value = position_value(state, sym)
        target_value = weights.get(sym, 0.0) * equity
        excess = value - target_value
        if excess < MIN_TRADE_FRAC * equity:
            continue
        if target_value <= MIN_TRADE_FRAC * equity:
            qty = held.qty
        else:
            qty = int(held.qty * excess / max(value, 1))
        if qty > 0:
            orders.append({"side": "sell", "symbol": sym, "qty": qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
    return orders


def buy_orders(state, weights):
    """Spend available cash toward underweight leaders, impact-aware."""
    orders = []
    equity = max(state.equity, 1)
    cash = state.cash
    # Keep a small cash buffer so fees never push a buy over the edge.
    spendable = int(cash * 0.995)
    for sym in sorted(weights, key=lambda s: -weights[s]):
        if spendable <= 0:
            break
        target_value = weights[sym] * equity
        deficit = target_value - position_value(state, sym)
        if deficit < MIN_TRADE_FRAC * equity:
            continue
        amount = int(min(deficit, spendable, state.weight_room(sym)))
        # Skip trades whose modelled pool impact alone eats the edge.
        impact = state.impact_bps(sym, amount)
        if impact is not None and impact > 60:
            amount = int(amount * 60 / max(impact, 1))
        if amount < 1_000_000:  # harness minimum notional: 1 USDC
            continue
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        spendable -= amount
    return orders


def on_batch(state, batch):
    global last_sell_seq, trades_sent
    record(batch)
    if state.warming_up:
        return []
    # Need enough history for the 24h signals before committing capital.
    if not any(len(s) > 25 for s in closes.values()):
        return []

    stops = stop_orders(state)
    if stops:
        trades_sent += len(stops)
        last_sell_seq = state.seq
        return stops

    weights = target_weights(state)
    if not weights:
        return []

    # Phase is counted from the first scored bar so the bot can act at once
    # instead of waiting for an arbitrary alignment of the raw sequence.
    phase = (state.seq - state.warmup_bars) % REBALANCE_EVERY
    if phase == 0:
        orders = sell_orders(state, weights)
        if orders:
            last_sell_seq = state.seq
            trades_sent += len(orders)
            return orders
        # Nothing to sell: fall through and buy on the same bar.
        orders = buy_orders(state, weights)
        trades_sent += len(orders)
        return orders
    if phase == 1 and last_sell_seq == state.seq - 1:
        orders = buy_orders(state, weights)
        trades_sent += len(orders)
        return orders
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
