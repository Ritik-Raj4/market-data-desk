"""Shared result formatting and local, paginated PDF output."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.sax.saxutils import escape

from backtest import ASSUMPTIONS, INTERVAL_LABELS, IST, SCRIPT_ASSUMPTIONS, STRATEGY, stamp_text


TRADE_HEADERS = ("Entry candle", "Exit candle", "Side", "Entry", "Exit", "Shares", "Stop", "Target",
                 "Exit reason", "Costs", "Net P&L")
COST_NOTE = ("Gross realized P&L uses reference fills before slippage. Net realized P&L deducts closed-trade "
             "fees and slippage. Total incurred costs also include any open trade's entry costs. "
             "Fees per order and realized amounts are rounded to paise. Win rate uses all closed trades.")
GAP_NOTE = "Possible gaps are advisory. Exchange holidays and special sessions can also cause gaps. No candles were fabricated."


def money(value):
    return f"{value:,.2f}"


def price(value):
    return f"{value:,.6f}".rstrip("0").rstrip(".")


def metrics(result):
    t, p, c = result.trades, result.position, result.settings.capital
    net = sum(trade.net for trade in t)
    win = [trade.net for trade in t if trade.net > 1e-8]
    loss = [-trade.net for trade in t if trade.net < -1e-8]
    avg_win = sum(win) / len(win) if win else None
    avg_loss = sum(loss) / len(loss) if loss else None
    closed_cost = sum(trade.costs for trade in t)
    open_cost = p.entry_fee + round(abs(p.entry - p.reference) * p.quantity, 2) if p else 0
    equity = result.equity[-1][1]
    peak, drawdown, drawdown_pct = c, 0.0, 0.0
    for _, value in result.equity:
        peak = max(peak, value)
        drawdown = max(drawdown, peak - value)
        drawdown_pct = max(drawdown_pct, (peak - value) / peak * 100)
    longs = sum(trade.position.side > 0 for trade in t) + int(p is not None and p.side > 0)
    shorts = len(t) + int(p is not None) - longs
    factor = f"{sum(win) / sum(loss):.2f}" if loss else "Infinite" if win else "N/A"
    return (
        ("Starting capital", money(c)), ("Ending equity", money(equity)),
        ("Gross realized P&L", money(sum(trade.gross for trade in t))), ("Net realized P&L", money(net)),
        ("Return (including open)", f"{(equity / c - 1) * 100:.2f}%"),
        ("Total incurred costs", money(closed_cost + open_cost)),
        ("Closed / open trades", f"{len(t):,} / {int(p is not None)}"), ("Long / short entries", f"{longs:,} / {shorts:,}"),
        ("Wins / losses / break-even", f"{len(win):,} / {len(loss):,} / {len(t) - len(win) - len(loss):,}"),
        ("Win rate", f"{len(win) / len(t) * 100:.2f}%" if t else "N/A"),
        ("Avg. win / loss magnitude", f"{money(avg_win) if win else 'N/A'} / {money(avg_loss) if loss else 'N/A'}"),
        ("Profit factor", factor), ("Maximum drawdown", f"{money(drawdown)} ({drawdown_pct:.2f}%)"),
        ("Planned risk-to-reward", "Script-defined" if result.script else "1:2"),
        ("Actual avg. loss-to-win", f"{avg_loss / avg_win:.2f}:1" if win and loss else "N/A"),
        ("Open mark-to-market P&L", money(result.open_mtm)),
        ("Open position market value", money(p.quantity * result.mark.close) if p else "N/A"),
        ("Closed / open costs", f"{money(closed_cost)} / {money(open_cost)}"),
    )


def trade_row(trade):
    p = trade.position
    return (stamp_text(p.entry_time), stamp_text(trade.exit_time), p.direction, price(p.entry), price(trade.exit),
            str(p.quantity), price(p.stop), price(p.target), trade.reason, money(trade.costs), money(trade.net))


def open_note(result):
    p = result.position
    if not p:
        return "No open position at the end of the selected data."
    return (f"Open {p.direction.lower()} | {p.quantity:,} shares | Entry {price(p.entry)} at {stamp_text(p.entry_time)} | "
            f"Stop {price(p.stop)} | Target {price(p.target)} | Mark {price(result.mark.close)} at "
            f"{stamp_text(result.mark.stamp)} | Mark-to-market P&L INR {money(result.open_mtm)}.")


def data_summary(result):
    d, s = result.dataset, result.settings
    first, last = d.coverage
    return (
        f"Source file: {d.path}", f"Instrument: {s.symbol} | Timeframe: {INTERVAL_LABELS[s.interval]} | Timezone: IST",
        f"File coverage: {first} to {last} | {len(d.candles):,} usable candles | {len(d.excluded):,} excluded rows",
        f"Run dates: {s.start} to {s.end} | {result.measured:,} tested candles | {result.warmup:,} warm-up candles",
    )


def strategy_name(result):
    return f"Pine v6 | {result.script.title}" if result.script else STRATEGY


def strategy_details(result):
    script = result.script
    if script is None:
        return ()
    override = (f"Entry timing set by Pine: process_orders_on_close={str(script.close_orders).lower()}",
                ) if script.close_orders is not None else ()
    return (f"Script source: {script.origin}", f"Script SHA-256: {script.digest}", *override,
            *(f"Input: {line}" for line in script.inputs))


def fill_assumptions(result):
    return SCRIPT_ASSUMPTIONS if result.script else ASSUMPTIONS


def setting_summary(result):
    s = result.settings
    size = f"{s.fixed_shares:,} fixed shares" if s.fixed_shares is not None else f"{s.allocation:g}% equity allocation"
    holding = (f"Session {s.session_start:%H:%M}-{s.session_end:%H:%M} IST | Square-off {s.square_off:%H:%M} IST"
               if s.intraday else "Overnight holding enabled")
    fill = "Next candle open" if s.next_open else "Signal candle close" if result.script else "Retest candle close"
    ticks = "tick" if s.slippage_ticks == 1 else "ticks"
    return (
        f"Capital INR {money(s.capital)} | {size} | {'Long and short' if s.shorts else 'Long only'}",
        f"Entry: {fill} | Tick size {price(s.tick)} INR | Slippage {s.slippage_ticks} {ticks} per market or stop fill",
        f"Brokerage INR {money(s.brokerage)} per order | Other charges {s.charges_pct:g}% of turnover per side",
        holding,
    )


@dataclass(frozen=True)
class Curve:
    low: float
    high: float
    values: tuple[float, ...]

    def points(self, width, height):
        return [(index * width / (len(self.values) - 1), (value - self.low) / (self.high - self.low) * height)
                for index, value in enumerate(self.values)]


def equity_curve(result):
    values = (result.settings.capital, *(value for _, value in result.equity))
    low, high = min(values), max(values)
    pad = (high - low) * 0.06 or max(1, high * 0.005)
    return Curve(low - pad, high + pad, values)


def save_pdf(destination, result):
    from reportlab.graphics.shapes import Drawing, PolyLine, Line, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    dark, ink, accent, rule = map(colors.HexColor, ("#162a29", "#273c3c", "#16816b", "#d4e2de"))
    styles = getSampleStyleSheet()
    body = ParagraphStyle("ReportBody", parent=styles["BodyText"], fontSize=9, leading=13, textColor=ink, spaceAfter=5)
    small = ParagraphStyle("ReportSmall", parent=body, fontSize=7.5, leading=10, spaceAfter=0)
    heading = ParagraphStyle("ReportHeading", parent=styles["Heading2"], textColor=dark, spaceAfter=8)
    title = ParagraphStyle("ReportTitle", parent=styles["Title"], alignment=0, fontSize=23, leading=27,
                           textColor=dark, spaceAfter=6)

    def p(text, style=body):
        return Paragraph(escape(str(text)), style)

    def table(rows, widths, header=True):
        items = [tuple(p(value, small) for value in row) for row in rows]
        block = Table(items, colWidths=widths, repeatRows=int(header), hAlign="LEFT")
        block.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 0), (-1, -1),
             [colors.white, colors.HexColor("#edf5f3")]), ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            *([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce9e5")),
               ("LINEBELOW", (0, 0), (-1, 0), 0.6, rule)] if header else []),
        ]))
        return block

    curve = equity_curve(result)
    chart = Drawing(708, 145)
    for fraction in (0, 0.5, 1):
        y = 22 + fraction * 105
        chart.add(Line(91, y, 702, y, strokeColor=rule, strokeWidth=0.5))
        chart.add(String(0, y - 3, money(curve.low + (curve.high - curve.low) * fraction), fontSize=8, fillColor=ink))
    chart.add(PolyLine([(91 + x, 22 + y) for x, y in curve.points(611, 105)], strokeColor=accent, strokeWidth=1.1))
    chart.add(String(91, 7, str(result.equity[0][0].astimezone(IST).date()), fontSize=8, fillColor=ink))
    chart.add(String(702, 7, str(result.equity[-1][0].astimezone(IST).date()), fontSize=8, fillColor=ink, textAnchor="end"))

    summary = metrics(result)
    pairs = [(*summary[index], *summary[index + 1]) for index in range(0, len(summary), 2)]
    story = [p("Backtest report", title), p(strategy_name(result)), *[p(line) for line in data_summary(result)],
             Spacer(1, 9), table(pairs, [180, 174, 180, 174], header=False), Spacer(1, 10),
             p("Equity curve (INR)", heading), chart, p(open_note(result)),
             PageBreak(), p("Strategy settings and fill assumptions", title),
             *[p(line) for line in (*setting_summary(result), *strategy_details(result))], Spacer(1, 6),
             *[p(line) for line in (*fill_assumptions(result), COST_NOTE)]]

    story.extend((PageBreak(), p("Trade log", title), p(f"{len(result.trades):,} closed trades | All amounts in INR unless noted.")))
    if result.trades:
        # Each timestamp wraps to a date and time with the original offset retained.
        story.append(table([TRADE_HEADERS, *(trade_row(trade) for trade in result.trades)],
                           [84, 84, 38, 64, 64, 35, 64, 64, 100, 51, 60]))
    else:
        story.append(p("No closed trades in the selected dates."))
    story.append(p(open_note(result)))

    story.extend((PageBreak(), p("Data quality and execution notes", title),
                  p(f"{len(result.dataset.excluded):,} excluded rows | {len(result.gaps):,} possible gaps | "
                    f"{len(result.log):,} skipped entries."), p(GAP_NOTE)))
    for heading_text, lines in (("Excluded CSV rows", result.dataset.excluded),
                                ("Possible gaps", result.gaps[:25]), ("Skipped entries", result.log)):
        if lines:
            story.append(p(heading_text, heading))
            if heading_text == "Possible gaps" and len(result.gaps) > len(lines):
                story.append(p(f"First {len(lines)} of {len(result.gaps):,} flags. The full list is in Data and notes."))
            story.extend(p(line) for line in lines)

    def footer(canvas, document):
        canvas.setStrokeColor(rule)
        canvas.line(42, 31, 750, 31)
        canvas.setFillColor(ink)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(42, 18, "MarketData Desk  /  Local backtest")
        canvas.drawRightString(750, 18, f"Page {document.page}")

    with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        doc = SimpleDocTemplate(str(temporary), pagesize=landscape(letter), leftMargin=36, rightMargin=36,
                                topMargin=30, bottomMargin=42, title=f"{result.settings.symbol} Backtest",
                                author="MarketData Desk")
        doc.build(story, onFirstPage=footer, onLaterPages=footer)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
