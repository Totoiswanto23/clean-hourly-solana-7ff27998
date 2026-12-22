"""Clean Hourly Solana paper bot: breadth-gated momentum + dip rotation.

Deterministic, long-only, no clock / network / randomness.  Orders decided on
one hourly bar fill at the next bar's open (harness latency), so every signal
below uses closes up to and including the current bar only.

Idea in one paragraph: rank the seven assets by a blend of 3h/6h/12h log
returns, penalised by recent hourly volatility and boosted when a name is a
few percent below its 12h high but already bouncing (a dip, not a falling
knife).  How much capital is deployed depends on market breadth -- the share
of assets with a positive 6h return and the median 6h return.  In a strong
tape the bot holds up to four names near the 25% weight cap; in a weak tape
it sits mostly in cash and only takes small, oversold-and-bouncing dip
entries.  Exits are a hard stop, a take-profit, a trailing stop once a trade
has run, a trend-break exit, and a maximum holding period that forces
rotation.  A symbol sold is cooled down for a few bars before it can be
bought again.  Finally, a pacing fallback guarantees the guardrail of at
least eight trades: if too few orders have been sent by the middle of the
window, the best-ranked name is bought small (or the weakest holding sold)
regardless of regime.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

MAX_SLIPPAGE_BPS = 1000
STOP_LOSS = -0.035
TAKE_PROFIT = 0.07
TRAIL_ARM = 0.04        # unrealised gain that arms the trailing stop
TRAIL_GIVEBACK = 0.022    # fall from the peak gain that triggers it
MAX_HOLD_BARS = 30
COOLDOWN_BARS = 4
ROTATE_EVERY = 6
CASH_RESERVE = 0.04      # fraction of equity always left unspent on buys
# Pacing-fallback checkpoints: (tradable bar, minimum orders sent by then).
# Spaced 12 bars apart and ending at bar 54 so the last forced trade still
# has room to fill (1-bar latency) well before the 72-bar window closes,
# while the 4/6/8 ladder only intervenes if natural trading fell short of
# the >=8-trade guardrail -- it never adds trades to an already-active bot.
PACING_CHECKPOINTS = ((30, 4), (42, 6), (54, 8))

closes = {}        # symbol -> [close, ...] one entry per batch (None if absent)
entry_seq = {}     # symbol -> seq when its buy was sent (approx. entry bar)
peak_gain = {}     # symbol -> best unrealised gain seen while held
cooldown_until = {}  # symbol -> first seq it may be bought again
orders_sent = 0    # buys + sells sent; the fallback paces against this


def _ret(series, bars):
    """Log return over `bars` closes, or None without enough history."""
    if len(series) <= bars:
        return None
    now, then = series[-1], series[-1 - bars]
    if not now or not then:
        return None
    return math.log(now / then)


def _vol(series, bars=12):
    """Stdev of hourly log returns over the last `bars` returns."""
    pts = [c for c in series[-(bars + 1):] if c]
    if len(pts) < 5:
        return 0.01
    rets = [math.log(pts[i] / pts[i - 1]) for i in range(1, len(pts))]
    mean = sum(rets) / len(rets)
    return math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))


def _sma(series, bars):
    pts = [c for c in series[-bars:] if c]
    return sum(pts) / len(pts) if len(pts) >= max(3, bars // 2) else None


def features(symbol):
    """Signal bundle for one symbol, or None before it has any bar."""
    series = closes.get(symbol) or []
    if not series or not series[-1]:
        return None
    r1 = _ret(series, 1) or 0.0
    r2 = _ret(series, 2)
    r3 = _ret(series, 3)
    r6 = _ret(series, 6)
    r12 = _ret(series, 12)
    # Early in the window the longer returns do not exist yet; fall back to
    # the longest available horizon, scaled to a 6h-equivalent pace.
    if r6 is None:
        base, span = (r3, 3) if r3 is not None else (r2, 2) if r2 is not None else (r1, 1)
        r6 = base * 6.0 / span
    if r3 is None:
        r3 = r6 / 2.0
    if r12 is None:
        r12 = r6 * 1.5
    if r2 is None:
        r2 = r1 * 2.0
    recent = [c for c in series[-12:] if c]
    dip = series[-1] / max(recent) - 1.0 if recent else 0.0  # <= 0
    vol = _vol(series)
    sma = _sma(series, 12)
    above_sma = sma is not None and series[-1] > sma
    score = 2.2 * r6 + 1.3 * r12 + 0.9 * r3 - 1.1 * vol
    if above_sma:
        score += 0.004
    # Dip bonus: pulled back from the 12h high but turning up again.
    if -0.09 <= dip <= -0.02 and r2 > 0:
        score += 0.012 + 0.25 * r2
    # Do not chase a vertical move; hourly spikes mean-revert after latency.
    if r3 > 0.06:
        score -= (r3 - 0.06) * 1.5
    return {"symbol": symbol, "r1": r1, "r2": r2, "r3": r3, "r6": r6,
            "r12": r12, "dip": dip, "vol": vol, "above_sma": above_sma,
            "score": score}


def _median(values):
    """Median of a non-empty iterable; deterministic (sorted, no sampling).

    Breadth uses the median 6h return rather than the mean so one vertical
    outlier among the seven symbols cannot flip the whole regime gate.
    """
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


def regime(feats):
    """(max positions, target weight each, min score to buy) from breadth."""
    if not feats:
        return 0, 0.0, 1.0
    median = _median(f["r6"] for f in feats)
    breadth = sum(1 for f in feats if f["r6"] > 0) / len(feats)
    if breadth >= 0.57 and median > -0.002:
        return 4, 0.23, -0.002
    if breadth >= 0.43 and median > -0.012:
        return 3, 0.185, 0.002
    if breadth >= 0.29 and median > -0.03:
        return 2, 0.13, 0.010   # weak tape: small, only clear signals / dips
    return 0, 0.0, 1.0          # broad washout: stay in cash


def on_batch(state, batch):
    global orders_sent
    seq = state.seq
    for sym in state.symbols:
        closes.setdefault(sym, []).append(state.close(sym))
    if state.warming_up:
        return []
    tradable = seq - state.warmup_bars
    if tradable < 2:
        return []

    feats = [f for f in (features(s) for s in sorted(state.symbols)) if f]
    by_symbol = {f["symbol"]: f for f in feats}
    ranked = sorted(feats, key=lambda f: (-f["score"], f["symbol"]))
    rank_of = {f["symbol"]: i for i, f in enumerate(ranked)}
    max_pos, weight, min_score = regime(feats)
    orders = []
    sold_now = set()

    # --- exits first -------------------------------------------------------
    for symbol in sorted(state.positions):
        holding = state.positions[symbol]
        value = state.value(symbol, holding.qty)
        gain = value / holding.cost - 1.0 if holding.cost else 0.0
        peak_gain[symbol] = max(peak_gain.get(symbol, gain), gain)
        held = seq - entry_seq.get(symbol, seq)
        f = by_symbol.get(symbol)
        reason = None
        if gain <= STOP_LOSS:
            reason = "stop"
        elif gain >= TAKE_PROFIT:
            reason = "take-profit"
        elif peak_gain[symbol] >= TRAIL_ARM and gain <= peak_gain[symbol] - TRAIL_GIVEBACK:
            reason = "trailing"
        elif f and held >= 4 and f["r6"] < -0.02 and not f["above_sma"]:
            reason = "trend-break"
        elif held >= MAX_HOLD_BARS:
            reason = "max-hold"
        elif (f and tradable % ROTATE_EVERY == 0 and held >= ROTATE_EVERY
              and rank_of.get(symbol, 99) >= 5 and f["score"] < 0):
            reason = "rotation"
        if reason:
            orders.append({"side": "sell", "symbol": symbol, "qty": holding.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            sold_now.add(symbol)
            cooldown_until[symbol] = seq + COOLDOWN_BARS
            peak_gain.pop(symbol, None)
            entry_seq.pop(symbol, None)

    # --- pacing fallback: guarantee >= 8 trades ----------------------------
    # Checkpoints leave room for the fill bar; each shortfall forces one
    # small trade (buy the leader, else sell the weakest holding).
    sent_so_far = orders_sent + len(orders)
    fallback_due = any(tradable >= bar and sent_so_far < minimum
                       for bar, minimum in PACING_CHECKPOINTS)
    held_after = [s for s in state.positions if s not in sold_now]

    # --- entries -----------------------------------------------------------
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    slots = max_pos - len(held_after)
    buys = []
    if slots > 0 and weight > 0:
        for f in ranked:
            if len(buys) >= slots:
                break
            symbol = f["symbol"]
            if symbol in state.positions or symbol in sold_now:
                continue
            if seq < cooldown_until.get(symbol, -1):
                continue
            dip_entry = -0.09 <= f["dip"] <= -0.02 and f["r2"] > 0 and f["r6"] > -0.04
            if f["score"] < min_score and not dip_entry:
                continue
            if f["r3"] < -0.025 and not dip_entry:
                continue  # still falling fast; wait for a bounce
            if f["vol"] > 0.035:
                continue  # too jumpy for a 1-bar-latency hourly bot
            target = int(state.equity * weight)
            spend = min(target, state.weight_room(symbol),
                        state.cash - int(state.equity * CASH_RESERVE)
                        - sum(b["notional_quote_units"] for b in buys))
            if spend < max(min_notional, int(state.equity * 0.03)):
                continue
            impact = state.impact_bps(symbol, spend)
            if impact is not None and impact > 60:
                continue
            buys.append({"side": "buy", "symbol": symbol,
                         "notional_quote_units": spend,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS})
            entry_seq[symbol] = seq
            peak_gain[symbol] = 0.0

    if fallback_due and not buys and not orders:
        # One forced small trade so the min-trades guardrail is met even in
        # a tape where the regime gate kept the bot in cash throughout.
        for f in ranked:
            symbol = f["symbol"]
            if symbol in state.positions:
                continue
            spend = min(int(state.equity * 0.12), state.weight_room(symbol),
                        state.cash - int(state.equity * CASH_RESERVE))
            if spend >= min_notional:
                buys.append({"side": "buy", "symbol": symbol,
                             "notional_quote_units": spend,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS})
                entry_seq[symbol] = seq
                peak_gain[symbol] = 0.0
                break
        if not buys and held_after:
            symbol = max(held_after, key=lambda s: rank_of.get(s, 99))
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": state.positions[symbol].qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cooldown_until[symbol] = seq + 2
            peak_gain.pop(symbol, None)
            entry_seq.pop(symbol, None)

    orders.extend(buys)
    orders_sent += len(orders)
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
