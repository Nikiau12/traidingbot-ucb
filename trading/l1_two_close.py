"""Frozen BingX L1 rule for DOT and SUI, extracted from the comparison.

This pure rule has no dependencies on local research runners or archives.
It mirrors the L1 branch of group_baseline_comparison._challenger without
changing its confirmation, rounding, pending window, or maximum hold.
"""
from __future__ import annotations

from evaluation.sector_data import DAY, FOUR_HOURS
from evaluation.sector_entries import round_price
from miniapp.signal_markets import L1_TWO_CLOSE


HISTORY_4H = 1000
ENTRY_LIFETIME = 2 * FOUR_HOURS
MAX_HOLD = 4 * DAY


def _confirmed(sign, feature, btc):
    day, bars = feature["daily"], feature["bars"]
    bar, prior = bars[-1], bars[-2]
    atr = feature["h"]["atr"][-1]
    if atr is None or not atr > 0 or bar.h - bar.l > 3 * atr or sign * (bar.c - bar.o) < .10 * atr:
        return False
    last_ready = -1 if day[-1].ts + DAY <= bar.ts else -2
    if btc is None:
        return False
    btc10 = btc["daily"][-1].c / btc["daily"][-11].c - 1
    own10 = day[-1].c / day[-11].c - 1
    bound = day[last_ready].h if sign > 0 else day[last_ready].l
    return (sign * (own10 - btc10) > 0 and sign * feature["return20"] > 0
            and sign * (bars[-3].c - bound) <= 0 < sign * (prior.c - bound)
            and .05 * atr < sign * (bar.c - bound) <= 1.5 * atr)


def candidate(ts, feature, btc, tick):
    plans = []
    bar, atr = feature["bars"][-1], feature["h"]["atr"][-1]
    for sign in (-1, 1):
        if not _confirmed(sign, feature, btc):
            continue
        entry = round_price(bar.h + tick if sign > 0 else bar.l - tick, tick, sign > 0)
        stop = round_price(entry - sign * 1.5 * atr, tick, sign < 0)
        risk = sign * (entry - stop)
        tp1 = round_price(entry + sign * 1.5 * risk, tick, sign < 0)
        tp2 = round_price(entry + sign * 3 * risk, tick, sign < 0)
        if min(entry, stop, tp1, tp2) > 0 and sign * stop < sign * entry < sign * tp1 < sign * tp2:
            plans.append({"family": L1_TWO_CLOSE, "side": "long" if sign > 0 else "short", "signal_time": ts,
                          "entry": entry, "stop": stop, "tp1": tp1, "tp2": tp2, "risk_price": risk,
                          "atr4h": atr, "entry_type": "stop", "entry_expiry_seconds": ENTRY_LIFETIME,
                          "max_holding_seconds": MAX_HOLD})
    return plans[0] if len(plans) == 1 else None
