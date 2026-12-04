"""Closed-candle Crosswatch analysis, independent of order simulation and Pine."""

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta

import pandas as pd

from provider import DataError, IST


INTERVALS = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 1440}


@dataclass(frozen=True)
class Rules:
    separation: float = .05
    volume: bool = True
    multiplier: float = 3
    retest: bool = True
    tolerance: float = .15
    window: int = 8

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (self.separation, self.multiplier, self.tolerance)):
            raise ValueError("Settings must be finite numbers.")
        if not (0 <= self.separation <= 10 and 0 < self.multiplier <= 100
                and 0 <= self.tolerance <= 10 and 1 <= self.window <= 100
                and isinstance(self.window, int)):
            raise ValueError("Gap/tolerance: 0–10%; volume: >0–100x; window: 1–100 whole candles.")

    @property
    def key(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:16]


def candle_close(stamp, interval):
    stamp = stamp.astimezone(IST)
    end = datetime.combine(stamp.date(), time(15, 30), IST)
    return end if interval == "1d" else min(stamp + timedelta(minutes=INTERVALS[interval]), end)


def closed_frame(frame, interval, now=None):
    if interval not in INTERVALS:
        raise DataError("Choose a supported Crosswatch timeframe.")
    now = now or datetime.now(IST)
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None or frame.index.hasnans:
        raise DataError("Analysis needs timezone-aware candle timestamps.")
    if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise DataError("Duplicate or unordered candles: analysis blocked.")
    closed = frame.loc[[candle_close(t, interval) <= now for t in frame.index]].copy()
    if len(closed) < 54:
        raise DataError("At least 54 completed candles are required for EMA warm-up and slope checks.")
    try:
        closed = closed.loc[:, ["open", "high", "low", "close", "volume"]].astype(float)
    except (KeyError, ValueError, TypeError):
        raise DataError("Missing or non-numeric OHLCV values: analysis blocked.") from None
    valid = closed.map(math.isfinite).all(axis=1)
    valid &= (closed[["open", "high", "low", "close"]] > 0).all(axis=1) & (closed.volume >= 0)
    valid &= (closed.low <= closed[["open", "close"]].min(axis=1))
    valid &= (closed.high >= closed[["open", "close"]].max(axis=1))
    if not valid.all():
        raise DataError("Missing or inconsistent OHLCV candles: analysis blocked; no rows were silently skipped.")
    stamps = closed.index.tz_convert(IST)
    if any(t.weekday() >= 5 or (interval != "1d" and not time(9, 15) <= t.time() < time(15, 30)) for t in stamps):
        raise DataError("Nonstandard session candles found. Exchange-calendar support is required.")
    return closed


def analyze(frame, interval, rules=Rules(), now=None):
    data = closed_frame(frame, interval, now)
    fast = data.close.ewm(span=20, adjust=False).mean()
    slow = data.close.ewm(span=50, adjust=False).mean()
    gap = (fast - slow).abs() / slow * 100
    fmove, smove = (fast / fast.shift(3) - 1) * 100, (slow / slow.shift(3) - 1) * 100
    normal = data.volume.shift(1).rolling(20).mean()
    upper = data.high.shift(1).rolling(20).max()
    lower = data.low.shift(1).rolling(20).min()
    tol = rules.tolerance / 100
    pending, events, snapshots = None, [], []
    for i in range(53, len(data)):
        b = data.iloc[i]
        direction = 1 if fast.iloc[i] > slow.iloc[i] else -1
        crossed = ((fast.iloc[i-1] <= slow.iloc[i-1] and direction == 1)
                   or (fast.iloc[i-1] >= slow.iloc[i-1] and fast.iloc[i] < slow.iloc[i]))
        common = [
            ("EMA separation", gap.iloc[i] >= rules.separation, f"{gap.iloc[i]:.3f}% / minimum {rules.separation:g}%"),
            ("EMA20 movement · 3 candles", fmove.iloc[i] * direction >= .10, f"{fmove.iloc[i]:+.3f}% / directional 0.10%"),
            ("EMA50 movement · 3 candles", smove.iloc[i] * direction >= .03, f"{smove.iloc[i]:+.3f}% / directional 0.03%"),
            ("Candle direction", (b.close-b.open)*direction > 0, f"Open {b.open:.2f} · close {b.close:.2f}"),
            ("Positive volume", b.volume > 0, f"{b.volume:,.0f}"),
        ]
        volume_ok = normal.iloc[i] > 0 and b.volume >= normal.iloc[i] * rules.multiplier
        breakout_ok = b.close > upper.iloc[i] if direction == 1 else b.close < lower.iloc[i]
        crossover_checks = [("Fresh EMA20/50 crossover", crossed, "Previous candle at/beyond the opposite EMA order"), *common,
                            ("Crossover volume", volume_ok if rules.volume else None,
                             f"{b.volume / normal.iloc[i]:.2f}x / {rules.multiplier:g}x prior 20" if normal.iloc[i] > 0 else "Prior volume average is zero"),
                            ("Prior 20-candle range breakout", breakout_ok if rules.volume else None,
                             f"Close beyond {'high ' + format(upper.iloc[i], '.2f') if direction == 1 else 'low ' + format(lower.iloc[i], '.2f')}"),
                            ("Initial close beyond EMA20 zone", (b.close-fast.iloc[i])*direction > fast.iloc[i]*tol if rules.retest else None,
                             f"EMA20 {fast.iloc[i]:.2f} ±{rules.tolerance:g}%")]
        checks, state, confirmation = crossover_checks, "No qualified setup", None
        if pending and (i-pending[0] > rules.window or direction != pending[1] or fast.iloc[i] == slow.iloc[i]):
            pending = None
        if pending and i > pending[0]:
            touched = (b.low <= fast.iloc[i]*(1+tol) and b.high >= fast.iloc[i]*(1-tol))
            previous_outside = (data.close.iloc[i-1]-fast.iloc[i-1])*direction > fast.iloc[i-1]*tol
            checks = [("Earlier qualified crossover", True, f"{data.index[pending[0]].isoformat()} · {i-pending[0]}/{rules.window} candles"),
                      *common, ("EMA20 zone touched", touched, f"{fast.iloc[i]*(1-tol):.2f} – {fast.iloc[i]*(1+tol):.2f}"),
                      ("Close back beyond EMA20", (b.close-fast.iloc[i])*direction > 0, f"Close {b.close:.2f} · EMA20 {fast.iloc[i]:.2f}"),
                      ("Previous close beyond zone", previous_outside, "Must approach the zone from the trade direction"),
                      ("Crossover volume / breakout", True if rules.volume else None, "Checked on the original crossover; no second spike required")]
            state = "Waiting for retest"
            if all(ok is None or bool(ok) for _, ok, _ in checks):
                state, confirmation = "Alert-ready retest", "retest"
        if all(ok is None or bool(ok) for _, ok, _ in crossover_checks):
            checks = crossover_checks
            if rules.retest:
                pending, state = (i, direction), "Waiting for retest"
            else:
                state, confirmation = "Alert-ready crossover", "crossover"
        if confirmation:
            events.append(dict(direction="Bullish" if direction == 1 else "Bearish", kind=confirmation,
                               candle=data.index[i].isoformat(), confirmed=candle_close(data.index[i], interval).isoformat(),
                               close=float(b.close), ema20=float(fast.iloc[i]), ema50=float(slow.iloc[i]),
                               separation=float(gap.iloc[i]), settings=asdict(rules)))
        snapshots.append(dict(state=state, direction="Bullish" if direction == 1 else "Bearish", checks=checks,
                              candle=data.index[i], close=b.close, ema20=fast.iloc[i], ema50=slow.iloc[i]))
    return dict(latest=snapshots[-1], events=events, frame=data, fast=fast, slow=slow)


class AlertStore:
    def __init__(self, path):
        self.path = path

    def connect(self):
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, detected TEXT, payload TEXT)")
        return db

    def add(self, symbol, market, interval, rules, event, detected):
        key = "|".join((symbol, market, interval, rules.key, event["direction"], event["confirmed"]))
        payload = dict(event, symbol=symbol, market=market, interval=interval, detected=detected,
                       source="Yahoo Finance / yfinance", rules_key=rules.key)
        with closing(self.connect()) as db, db:
            added = db.execute("INSERT OR IGNORE INTO alerts VALUES (?, ?, ?)", (key, detected, json.dumps(payload))).rowcount
            db.execute("DELETE FROM alerts WHERE id NOT IN (SELECT id FROM alerts ORDER BY detected DESC, rowid DESC LIMIT 500)")
        return bool(added)

    def history(self):
        with closing(self.connect()) as db, db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM alerts ORDER BY detected DESC, rowid DESC LIMIT 500")]
