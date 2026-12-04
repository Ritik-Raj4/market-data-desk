# MarketData Desk

A Windows desktop downloader for Yahoo Finance candles. Enter an NSE or BSE symbol, choose a candle interval and range, download, then select **Save CSV…**. The app runs locally and needs internet access only to fetch data. Yahoo Finance downloads through `yfinance` require no API key.

## Launch on Windows

Double-click **Launch MarketData.cmd**. The launcher supports the verified Python and yfinance version already installed on this PC. For a fresh installation, install 64-bit Python 3.14 with Tk, then open PowerShell in this folder and run the commands below.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

If the `py` launcher is unavailable, use your Python executable to run `-m venv .venv`. After setup, double-click the launcher for subsequent sessions.

## Symbols, ranges, and limits

Select NSE for `.NS` or BSE for `.BO`. You can enter a bare symbol such as `SBIN` or a full Yahoo ticker such as `SBIN.NS`. Yahoo's ticker names and coverage can differ by exchange. An instrument listed on BSE may be unavailable from Yahoo.

| Candle interval | Approximate Yahoo history limit |
| --- | --- |
| 1 minute | 7 calendar days per request, within the most recent 30 days |
| 2, 5, 15, 30, and 90 minutes | 60 recent calendar days |
| 60 minutes / 1 hour | 730 recent calendar days |
| 1 day, 5 days, 1 week, 1 month, and 3 months | Up to the history available for the ticker and interval |

Intraday quick ranges count inclusive calendar days ending today in IST. **Maximum available** requests the maximum permitted recent span for the selected interval, or Yahoo's full available period for daily or longer candles. **Custom dates** uses inclusive dates in `YYYY-MM-DD` format. Weekends and exchange holidays are part of a calendar range. Yahoo can return fewer candles than the selected range, reject a symbol or interval, or rate limit requests. See the [yfinance history reference](https://ranaroussi.github.io/yfinance/reference/yfinance.price_history.html).

## Preview and save

The preview shows the actual returned coverage and lets you scroll through every downloaded row. Type an absolute path into **Save folder** or click **Browse…** to select a folder. The initial folder is `Documents\MarketData`. **Save CSV…** opens in the chosen folder and lets you change the filename or destination. The app remembers the folder you browse to or successfully save in. Suggested filenames contain the symbol, market, interval, and actual candle dates, such as `SBIN_NSE_5m_2026-11-13_to_2026-11-19.csv`.

The UTF-8 CSV contains `timestamp_ist,open,high,low,close,volume`. Timestamps include their IST offset. Prices use yfinance's OHLC values with automatic adjustment and repair disabled. The app preserves gaps and blank price fields and adds no synthetic rows. yfinance can report missing volume as zero and constructs 30-minute bars from 15-minute data. The current candle may be incomplete. Use the data for research and backtesting and verify coverage and data quality before relying on results.

Run `python -m unittest -v` from the project folder to check request validation, timezone handling, and CSV export without internet access.

## Crosswatch Assist online

Open **Crosswatch Assist** for explained EMA20/50 chart analysis. Enter up to 25 comma-separated NSE/BSE symbols, choose 5m, 15m, 30m, 1h or daily candles, and select **Analyze now**. Internet is required to fetch Yahoo Finance chart data through the existing yfinance connection. **Chart · EMA20 / 50** displays actual completed candles, both EMA overlays and confirmed setup markers. **Open TradingView chart** opens the selected exchange, symbol and interval for visual review; the app does not scrape TradingView or read its indicator values. Chartink scanner URLs are not integrated into this desktop feature.

**Signal desk & reasons** explains each passed, waiting or disabled condition. Defaults follow the supplied Crosswatch specification: 0.05% separation, 0.10%/0.03% directional EMA20/EMA50 movement over three candles, optional 3× prior-20 volume plus range breakout, and optional later EMA20 retest within 8 candles at ±0.15%. The full formulas, filter combinations, EMA initialization, timing assumptions and limitations are available inside **Strategy logic**. These rules run independently of the existing Backtest strategy and Pine editor.

**Start monitoring · 3 min** establishes a silent baseline, then polls while the app remains open. New completed-candle confirmations after that baseline are saved to `crosswatch-alerts.sqlite3` in the application folder, including direction, source, indicator values, rule settings, confirmation and detection times. **Saved alerts** shows the newest 500 records. Settings changes pause monitoring and invalidate displayed analysis. Repeated retests are permitted; duplicates for the same settings and confirmation time are suppressed. Restarting monitoring starts a fresh baseline. Connection and validation errors block the affected symbol; no fabricated signals are shown. Regular-session timing assumes 09:15–15:30 IST. Special sessions require exchange-calendar support. Feed values may differ from Chartink or TradingView. This is assisted review with no order execution or position management.

Run `.\.venv\Scripts\python.exe -m unittest -v` to check signal rules, closed-candle handling, alert persistence, monitoring baselines and existing features.

## Backtest offline

1. Open **Backtest** and use **Browse CSV** or **Use last export**. Check the inferred symbol, timeframe, and date range. **Data and notes** lists the excluded CSV rows, possible gaps, and skipped entries. Dates are inclusive in IST. Earlier usable candles warm up the indicators without trading.
2. Open **Strategy settings** in the top-right corner. Confirm the active CSV name, choose the dates and settings, then select **Run EMA backtest** for the built-in EMA 20/50 Crossover and Retest strategy, or **Run Pine script** for the code in the editor. Both use the CSV already loaded. The settings panel stays inside Backtest. **Close**, **Esc**, or the corner button hides it and keeps your choices for this session.
   The default uses INR 10,000, whole shares, a close fill on the retest, and overnight holding. Fixed shares take precedence over percentage allocation. Brokerage is per order, other charges are a percentage of turnover per side, and slippage is in ticks. A long or short must be affordable at full notional plus entry fees. Scroll down to **Results** and **Trades** for the equity curve, closed trades, and separate open-position mark-to-market. Hover over the equity curve to see the nearest candle's time and equity in INR.
3. Choose **Save PDF Report** to export the last completed run, including its source, settings, assumptions, equity curve, trade log, and quality notes. Import, simulation, and reporting work offline. ReportLab is installed once with the project requirements.

Trade times use the source candle label and keep its UTC offset. The close-fill strategy cannot exit on its entry candle. A next-open fill can exit on that candle and is skipped if the open or slipped fill is at or beyond the stop. A stop gap fills at the observed open before slippage. A target gap fills at the favorable open. When the candle touches both levels and the open does not resolve the order, the stop goes first. The 2R target uses the simulated entry and the retest stop. A final open position is marked at the last selected candle's close. No invented candles or exit costs are added at that mark.

Intraday square-off is available for minute and hourly candles. Align the cutoff with a candle boundary measured from the session start, or use the standard 15:30 IST market close. A custom session end does not shorten a candle in the CSV. When a candle spans the cutoff, only its opening price can trigger a bracket exit. If the cutoff close is unavailable, liquidation occurs at the next observed eligible open within the run. A position still open at the end is reported separately. Gap flags are advisory because exchange holidays can also appear as gaps.

## Chart & Pine

The candle chart and Pine editor share the first screen of **Backtest**. Scroll down for **Results**, **Trades**, and **Data and Notes**. The corner settings button and CSV controls stay in reach as you scroll.

The chart uses each usable CSV row as one candle at its original timeframe. The horizontal axis spaces observed candles evenly. Drag or use the chart's horizontal scrollbar to move through the entire selected range. Use **Ctrl + mouse wheel** over the candles or **− / +** to zoom, up to 500 candles per view. An ordinary wheel scroll moves the Backtest page. Click the chart to use the left/right arrows, Home or End. Hover to read the IST timestamp, OHLC, volume, plotted values and any signals for that candle. Missing volume has no bar.

The chart and editor start side by side at equal widths. Drag their divider to resize. In narrow windows, the **Chart** and **Pine Editor** switches keep both views in memory. **Open Pine Script Editor** scrolls to the editor and focuses it. Paste a script or open a local UTF-8 `.pine` file. **Validate Script** highlights the first error or draws a valid indicator on the active CSV. **Run Script Backtest** runs explicit strategy orders using the Backtest settings. A pure indicator only draws its plots.

**Patterns** marks selected shapes with a gold diamond. Hover to read all matching names. A Doji has a nonzero range and a body at most 10% of that range. A Hammer has a nonzero body, lower wick at least twice its body and upper wick at most half its body. Engulfing requires opposite-colored bodies, with the newer body fully covering the previous usable candle's body (equal boundaries count). The newer candle gets the marker. These are shape rules without a trend filter. Toggling them has no effect on orders.

Entry triangles point up for longs and down for shorts. An exit ring marks its actual simulated fill. The chart summary, **Results**, **Trades** and **Save PDF Report** all use the last completed strategy run. Editing that Pine script, changing the CSV or changing the settings flags the prior result and hides its chart layers until the run matches again. The PDF always exports the identified completed run.

The offline Pine v6 subset supports these constructs.

- One `//@version=6` directive followed by `strategy("Title", overlay=true)` or `indicator("Title", overlay=true)`. Strategy settings include `pyramiding=0` and `process_orders_on_close=true` or `false`. Explicit `process_orders_on_close` chooses the signal close or next candle open for the Pine run. If omitted, the Backtest fill setting applies. Capital, sizing, direction, fees, slippage, tick size, and session still come from the Backtest form.
- Top-level `name = expression` declarations before the order blocks, with optional `int`, `float`, or `bool` types. Local declarations are allowed inside conditions. A typed top-level `var` starts from a literal and can be updated with `:=`. Numeric and Boolean defaults can use `input`, `input.int`, `input.float`, or `input.bool`. `input.source` accepts a candle series. Edit the defaults in the editor. Integers or `input.int` values from 1 to 5,000 can set indicator lengths.
- `open`, `high`, `low`, `close`, `volume`, `bar_index`, `strategy.position_size`, `syminfo.mintick`, and `barstate.isconfirmed`. Imported historical candles are confirmed. Numeric operations, comparisons, `and`, `or`, `not`, `int()`, single-argument `math.round()`, `na(series)`, and indented `if`, `else if`, and `else` blocks are supported. Write the condition on one line. `bar_index` starts at zero on the first usable session candle in the imported file, including warm-up candles. Earlier candles update both indicators and state without placing orders.
- `ta.ema`, `ta.rsi`, `ta.crossover`, and `ta.crossunder`. Indicators update on each usable candle, including warm-up, and evaluate only that candle and earlier data.
- Market `strategy.entry("ID", strategy.long)` or `strategy.short` as the direction, followed by exactly one `strategy.exit` with a matching `from_entry` in the same block. Use unique literal entry IDs and pair either absolute `stop` and `limit` prices or positive whole-tick `loss` and `profit` distances. The bracket is set on the signal candle. Tick distances are measured from the actual simulated entry. The simulator takes the first direction-eligible order while flat and holds one position at a time.
- Top-level `plot(series, title, color, linewidth)` displays numeric series. Set `overlay=true` for price overlays. RSI and volume-derived plots use the separate lower scale, including through ordinary variable declarations. With `overlay=false` or omitted, plots use the lower pane. Plots warm up on earlier CSV candles. A strategy uses the same session and position state for its plots and orders. A standalone indicator uses every usable candle through the selected end date. Blank plot values remain gaps.

Paste this indicator and choose **Validate Script** to display both panes locally.

```pine
//@version=6
indicator("EMA and RSI", overlay=true)
plot(ta.ema(close, 20), "EMA 20", color=color.teal, linewidth=2)
plot(ta.rsi(close, 14), "RSI 14", color=color.orange)
```

External feeds, `request.security`, history indexing, loops, custom functions, pyramiding above zero, reversals, other order types, and dynamic exit updates are outside this subset. Unsupported syntax produces a line-numbered error. Maximum script size is 500 lines and 64 KiB. Results and PDFs identify the script by title and a SHA-256 fingerprint of the editor contents. The PDF also records input defaults, applied Backtest settings, and local fill rules. TradingView's broker emulator can use different intrabar assumptions. [TradingView strategy reference](https://www.tradingview.com/pine-script-docs/concepts/strategies/)
