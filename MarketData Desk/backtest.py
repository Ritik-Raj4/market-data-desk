"""Local CSV validation and deterministic EMA crossover/retest simulation."""

import csv
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from math import floor, inf, isfinite, nextafter
from pathlib import Path

from provider import INTRADAY, IST, LONG_TERM


STRATEGY = "EMA 20/50 Crossover and Retest"
INTERVAL_LABELS = {**{code: entry[0] for code, entry in INTRADAY.items()}, **LONG_TERM}
MINUTES = {code: int(code[:-1]) for code in INTRADAY if code.endswith("m")} | {"1h": 60}
MARKET_OPEN, MARKET_CLOSE = time(9, 15), time(15, 30)
FIELDS = ("timestamp_ist", "open", "high", "low", "close", "volume")
ASSUMPTIONS = (
    "CSV timestamps label candle opens (daily and longer candles use Yahoo's period date). Trade times use "
    "those labels with the source offset, even for a close fill. Date filters use inclusive IST dates.",
    "The EMAs start at the first usable close. A crossover needs 50 prior usable candles. Earlier candles warm "
    "the indicators only. Setups start within the measured date range. Retests require a later eligible candle.",
    "A close fill cannot exit on its own bar. A next-open fill uses the following usable candle and may exit on "
    "that bar. A next open or slipped entry at or beyond the stop is skipped. Missing candles are never filled in.",
    "Existing stops and targets are checked at the open first. A stop gap uses the open and a target gap uses "
    "the favorable open. Otherwise, if both levels touch, the stop fills first. Only market and stop fills "
    "incur adverse slippage. The 2R target uses the simulated entry, before fees.",
    "Whole shares only. Longs and shorts reserve full notional plus entry fees with no leverage. Fixed quantity "
    "is skipped if unaffordable. Allocation sizing uses realized equity when flat. Costs exclude borrow and margin fees.",
    "With intraday square-off, only regular-session candles update indicators. An aligned cutoff uses its candle "
    "close. A candle that straddles the cutoff can trigger an exit only at its open. If the cutoff close is "
    "unavailable, the next observed eligible open liquidates the position. Any "
    "position still open at the last selected candle is marked at that close with no assumed exit fee.",
    "Drawdown is measured on the candle-close equity curve, including unrealized P&L and incurred costs. "
    "Realized results classify trades after fees and slippage. This is a simulation using OHLC data.",
)
SCRIPT_ASSUMPTIONS = (
    ASSUMPTIONS[0],
    "The script runs on each usable candle close. Warm-up candles update indicators and script state without placing orders. "
    "While flat, the first eligible entry in source order wins. The paired stop and target are fixed at signal time "
    "as absolute prices or as tick distances from the actual simulated entry.",
    "The selected close or next-open fill applies. A next-open entry can exit on that bar. An entry at or "
    "beyond either bracket level is skipped. Gaps use the next usable candle.",
    "Stops and targets are checked at the open first. Stop gaps use the open and target gaps use the favorable "
    "open. If both levels touch after the open, the stop goes first. Market and stop fills get adverse slippage.",
    *ASSUMPTIONS[4:],
)


class BacktestError(ValueError):
    pass


def stamp_text(stamp):
    return stamp.isoformat(sep=" ", timespec="seconds")


@dataclass(frozen=True)
class Candle:
    stamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: str = ""
    row: int = 0

    @property
    def ist(self):
        return self.stamp.astimezone(IST)


@dataclass(frozen=True)
class Dataset:
    path: Path
    candles: tuple[Candle, ...]
    excluded: tuple[str, ...]
    symbol: str
    interval: str

    @property
    def coverage(self):
        return self.candles[0].ist.date(), self.candles[-1].ist.date()


def read_csv(path):
    by_time, excluded, rejected_times = {}, [], {}
    match = re.fullmatch(r"(.+)_(NSE|BSE)_([^_]+)_\d{4}-\d{2}-\d{2}_to_\d{4}-\d{2}-\d{2}", path.stem, re.I)
    symbol = match[1] if match else ""
    interval = match[3].lower() if match else ""
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = [cell.strip().lower() for cell in next(reader, ())]
            if any(header.count(column) != 1 for column in FIELDS):
                raise BacktestError("The CSV needs one of each column: " + ", ".join(FIELDS) + ".")
            columns = [header.index(key) for key in FIELDS]
            while True:
                line = reader.line_num + 1
                values = next(reader, None)
                if values is None:
                    break
                stamp = None
                try:
                    if len(values) != len(header):
                        raise ValueError("wrong number of columns")
                    stamp, *prices, volume = (values[index].strip() for index in columns)
                    try:
                        parsed = datetime.fromisoformat(stamp)
                        if parsed.utcoffset() is None:
                            raise ValueError
                        parsed.astimezone(IST)
                        stamp = parsed
                    except (ValueError, OverflowError):
                        stamp = None
                        raise ValueError("invalid timestamp or missing UTC offset") from None
                    if stamp in by_time:
                        raise ValueError(f"duplicate timestamp; kept row {by_time[stamp].row}")
                    if not all(prices):
                        raise ValueError("blank price")
                    try:
                        opening, high, low, close = map(float, prices)
                    except (ValueError, OverflowError):
                        raise ValueError("non-numeric OHLC price") from None
                    if not (all(isfinite(p) and p > 0 for p in (opening, high, low, close))
                            and low <= min(opening, close) <= max(opening, close) <= high):
                        raise ValueError("invalid OHLC bounds or price")
                    by_time[stamp] = Candle(stamp, opening, high, low, close, volume, line)
                    for index in rejected_times.pop(stamp, ()):
                        excluded[index] += f"; duplicate timestamp, kept usable row {line}"
                except ValueError as error:
                    if stamp is not None and stamp not in by_time:
                        rejected_times.setdefault(stamp, []).append(len(excluded))
                    excluded.append(f"Row {line}: {error}")
    except (UnicodeError, csv.Error, OSError) as error:
        raise BacktestError(f"Could not read the CSV: {error}") from None
    if not by_time:
        detail = "\n".join(excluded[:8])
        if len(excluded) > 8:
            detail += f"\nPlus {len(excluded) - 8:,} more excluded rows."
        raise BacktestError("The CSV has no usable candles." + (f"\n{detail}" if detail else ""))
    return Dataset(path, tuple(by_time[key] for key in sorted(by_time)), tuple(excluded), symbol,
                   interval if interval in INTERVAL_LABELS else "")


def gaps(candles, interval):
    """Flag timestamp gaps with no exchange-holiday calendar or interpolation."""
    for before, after in zip(candles, candles[1:]):
        a, b = before.ist, after.ist
        days = (b.date() - a.date()).days
        if interval in ("1mo", "3mo"):
            missing = (b.year - a.year) * 12 + b.month - a.month > (1 if interval == "1mo" else 3)
        elif interval == "1wk":
            missing = (days + a.weekday()) // 7 > 1
        elif interval in MINUTES and not days:
            missing = (b - a) > timedelta(minutes=MINUTES[interval])
        else:
            stride = 5 if interval == "5d" else 1
            weeks, remaining = divmod(max(0, days - 1), 7)
            weekdays = weeks * 5 + sum((a.weekday() + offset) % 7 < 5 for offset in range(1, remaining + 1))
            missing = weekdays >= stride
        if missing:
            yield f"Rows {before.row} to {after.row}: {stamp_text(a)} to {stamp_text(b)}"


@dataclass(frozen=True)
class Settings:
    start: date
    end: date
    symbol: str
    interval: str
    capital: float = 10000
    allocation: float = 100
    fixed_shares: int | None = None
    shorts: bool = False
    tick: float = 0.05
    brokerage: float = 0
    charges_pct: float = 0
    slippage_ticks: int = 0
    next_open: bool = False
    intraday: bool = False
    session_start: time = time(9, 15)
    session_end: time = time(15, 30)
    square_off: time = time(15, 30)

    def validate(self, dataset):
        first, last = dataset.coverage
        if not first <= self.start <= self.end <= last:
            raise BacktestError(f"Choose inclusive dates between {first} and {last}.")
        if not self.symbol.strip() or self.interval not in INTERVAL_LABELS:
            raise BacktestError("Confirm the symbol and candle timeframe.")
        if not all(isfinite(v) for v in (self.capital, self.allocation, self.tick, self.brokerage, self.charges_pct)):
            raise BacktestError("Use finite numbers in the strategy settings.")
        if self.capital <= 0 or self.tick <= 0 or not 0 < self.allocation <= 100:
            raise BacktestError("Capital and tick size must be positive. Allocation must be above 0% and at most 100%.")
        if min(self.brokerage, self.charges_pct, self.slippage_ticks) < 0:
            raise BacktestError("Trading charges and slippage must be zero or higher.")
        if self.fixed_shares is not None and self.fixed_shares < 1:
            raise BacktestError("Fixed position size must be at least one whole share.")
        if self.intraday:
            if self.interval not in MINUTES:
                raise BacktestError("Intraday square-off requires a minute or hourly candle timeframe.")
            if not self.session_start < self.square_off <= self.session_end:
                raise BacktestError("Square-off must be after session start and at or before session end.")
            span = minutes(self.square_off) - minutes(self.session_start)
            if self.square_off != MARKET_CLOSE and span % MINUTES[self.interval]:
                raise BacktestError("Align square-off to a candle boundary from session start, or use the 15:30 IST market close.")


def minutes(clock):
    return clock.hour * 60 + clock.minute


@dataclass(frozen=True)
class Setup:
    side: int
    cross: datetime


@dataclass(frozen=True)
class Signal:
    setup: Setup
    retest: Candle
    stop: float
    target: float | None = None
    relative_ticks: bool = False


@dataclass(frozen=True)
class ScriptIdentity:
    title: str
    origin: str
    digest: str
    inputs: tuple[str, ...]
    close_orders: bool | None = None


@dataclass(frozen=True)
class Position:
    signal: Signal
    entry_time: datetime
    entry: float
    reference: float
    quantity: int
    target: float
    entry_fee: float

    @property
    def side(self):
        return self.signal.setup.side

    @property
    def stop(self):
        return self.signal.stop

    @property
    def direction(self):
        return "Long" if self.side == 1 else "Short"


@dataclass(frozen=True)
class Trade:
    position: Position
    exit_time: datetime
    exit: float
    reason: str
    fees: float
    slippage: float
    gross: float

    @property
    def costs(self):
        return round(self.fees + self.slippage, 2)

    @property
    def net(self):
        return round(self.gross - self.costs, 2)


@dataclass(frozen=True)
class PlotStyle:
    title: str
    color: str
    width: int
    pane: str


@dataclass
class PlotData:
    styles: tuple[PlotStyle, ...]
    rows: dict[datetime, tuple[float | None, ...]]


@dataclass(frozen=True)
class Result:
    dataset: Dataset
    settings: Settings
    trades: tuple[Trade, ...]
    position: Position | None
    mark: Candle
    equity: tuple[tuple[datetime, float], ...]
    log: tuple[str, ...]
    gaps: tuple[str, ...]
    warmup: int
    measured: int
    script: ScriptIdentity | None = None
    plots: PlotData | None = None

    @property
    def open_mtm(self):
        p = self.position
        return (self.mark.close - p.entry) * p.side * p.quantity - p.entry_fee if p else 0.0


def fill_exit(position, bar, *, opening_only=False):
    side, stop, target = position.side, position.stop, position.target
    if (bar.open - stop) * side <= 0:
        return bar.open, "Stop gap", True
    if (bar.open - target) * side >= 0:
        return bar.open, "Target gap", False
    if opening_only:
        return None
    adverse, favorable = (bar.low, bar.high) if side == 1 else (bar.high, bar.low)
    hit_stop = (adverse - stop) * side <= 0
    hit_target = (favorable - target) * side >= 0
    if hit_stop:
        return stop, "Stop first (both touched)" if hit_target else "Stop", True
    if hit_target:
        return target, "Target", False
    return None


def run(dataset, settings, *, script=None):
    if script is not None and script.indicator:
        raise BacktestError("An indicator draws plots. Use a strategy with entry and exit rules to backtest trades.")
    if script is not None and script.identity.close_orders is not None:
        settings = replace(settings, next_open=not script.identity.close_orders)
    settings.validate(dataset)
    trades, equity, log = [], [], []
    setup = queued = position = mark = None
    ema20 = ema50 = None
    invested = settings.capital
    slip = settings.tick * settings.slippage_ticks
    charge = settings.charges_pct / 100
    warmup = measured = 0
    cutoff = minutes(settings.square_off)
    script_runtime = script.runtime(settings.tick) if script is not None else None
    plots = PlotData(script.styles if script else (PlotStyle("EMA 20", "#54cabe", 2, "price"),
                                                  PlotStyle("EMA 50", "#eca869", 2, "price")), {})

    def note(bar, reason):
        log.append(f"{stamp_text(bar.stamp)}: {reason}")

    def enter(signal, bar, reference):
        side = signal.setup.side
        entry = reference + side * slip
        relative = signal.relative_ticks
        if relative:
            signal = replace(signal, stop=entry - side * signal.stop * settings.tick,
                             target=entry + side * signal.target * settings.tick, relative_ticks=False)
        stop = signal.stop
        risk = (entry - stop) * side
        target = signal.target if signal.target is not None else entry + side * 2 * risk
        if risk <= 0 or (not relative and (reference - stop) * side <= 0):
            note(bar, "Entry skipped: price is at or beyond the stop.")
            return None
        if min(entry, stop, target) <= 0 or not all(map(isfinite, (entry, stop, target))):
            note(bar, "Entry skipped: entry, stop or target is outside positive prices.")
            return None
        if (target - entry) * side <= 0 or (not relative and (target - reference) * side <= 0):
            note(bar, "Entry skipped: price is at or beyond the script target.")
            return None
        budget = invested if settings.fixed_shares is not None else invested * settings.allocation / 100
        affordable = max(0, floor(nextafter((budget - settings.brokerage) / (entry * (1 + charge)), inf)))
        shares = settings.fixed_shares if settings.fixed_shares is not None else affordable
        if not 0 < shares <= affordable:
            note(bar, "Entry skipped: capital cannot cover the whole-share position and entry charges.")
            return None
        return Position(signal, bar.stamp, entry, reference, shares, target,
                        round(settings.brokerage + entry * shares * charge, 2))

    def exit_trade(p, bar, fill):
        reference, reason, market_fill = fill
        price = max(min(settings.tick, reference), reference - p.side * slip) if market_fill else reference
        fee = p.entry_fee + round(settings.brokerage + price * p.quantity * charge, 2)
        gross = round((reference - p.reference) * p.side * p.quantity, 2)
        fill_pnl = round((price - p.entry) * p.side * p.quantity, 2)
        slippage = round(gross - fill_pnl, 2)
        return Trade(p, bar.stamp, price, reason, fee, slippage, gross)

    for bar in dataset.candles:
        calendar = bar.ist
        day, clock = calendar.date(), calendar.time()
        if day > settings.end:
            break
        if settings.intraday and not settings.session_start <= clock < settings.session_end:
            continue
        in_range = day >= settings.start
        if script_runtime is None:
            prior = ema20 - ema50 if ema20 is not None else 0
            ema20 = bar.close if ema20 is None else ema20 + (bar.close - ema20) * (2 / 21)
            ema50 = bar.close if ema50 is None else ema50 + (bar.close - ema50) * (2 / 51)
        if not in_range:
            warmup += 1
            if script_runtime is not None:
                script_runtime.on_close(bar, 0, allow_orders=False, shorts=settings.shorts)
            continue
        measured += 1
        mark = bar
        minute = minutes(clock)
        bar_end = minute + MINUTES.get(settings.interval, 0)
        if MARKET_OPEN <= clock < MARKET_CLOSE:
            bar_end = min(bar_end, minutes(MARKET_CLOSE))
        allow_open = not settings.intraday or minute < cutoff
        allow_close = not settings.intraday or bar_end < cutoff

        if position is not None and settings.intraday and (
            position.entry_time.astimezone(IST).date() < day or minute >= cutoff
        ):
            traded = exit_trade(position, bar, (bar.open, "Square-off (next available open)", True))
            trades.append(traded)
            invested += traded.net
            position = None
        if queued is not None:
            if allow_open and (not settings.intraday or queued.retest.ist.date() == day):
                position = enter(queued, bar, bar.open)
            else:
                note(bar, "Next-open entry skipped: outside the retest's trading session.")
            queued = None
        if position is not None:
            fill = fill_exit(position, bar, opening_only=settings.intraday and bar_end > cutoff)
            if fill is None and settings.intraday and bar_end == cutoff:
                fill = (bar.close, "Square-off", True)
            if fill is not None:
                traded = exit_trade(position, bar, fill)
                trades.append(traded)
                invested += traded.net
                position = None

        signal = None
        if script_runtime is not None:
            size = position.side * position.quantity if position is not None else 0
            signal, reason = script_runtime.on_close(bar, size, allow_orders=position is None and allow_close,
                                                      shorts=settings.shorts)
            if reason:
                note(bar, reason)
        else:
            difference = ema20 - ema50
            cross = 0
            if warmup + measured > 50:
                cross = 1 if prior <= 0 < difference else -1 if prior >= 0 > difference else 0
            if cross:
                setup = Setup(cross, bar.stamp) if cross == 1 or settings.shorts else None
            elif setup is not None and position is None and allow_close:
                retest = bar.low <= ema20 < bar.close if setup.side == 1 else bar.high >= ema20 > bar.close
                if retest:
                    stop = bar.low - settings.tick if setup.side == 1 else bar.high + settings.tick
                    signal = Signal(setup, bar, stop)
                    setup = None
        if signal is not None:
            if settings.next_open:
                queued = signal
            else:
                position = enter(signal, bar, bar.close)
        unrealized = ((bar.close - position.entry) * position.side * position.quantity - position.entry_fee
                      if position is not None else 0)
        equity.append((bar.stamp, invested + unrealized))
        if plots.styles:
            plots.rows[bar.stamp] = tuple(script_runtime.plotted) if script_runtime else (ema20, ema50)

    if mark is None:
        raise BacktestError("There are no usable candles in the selected dates and session.")
    if queued is not None:
        note(mark, "Next-open entry skipped: no following candle in the selected dates.")
    return Result(dataset, settings, tuple(trades), position, mark, tuple(equity), tuple(log),
                  tuple(gaps(dataset.candles, settings.interval)), warmup, measured, script.identity if script else None, plots)
