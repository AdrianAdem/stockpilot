"""Forward test of the RSI(2) pullback rule on a simulated book. Places no orders.

The rules are frozen exactly as backtested on 2026-12-25 (approach "A2"); do not
tune them while the test runs. Criteria: see FORWARD-TEST-PULLBACK.md.

    python -m forward.pullback run      # record all completed sessions
    python -m forward.pullback report   # show the result against the criteria

Deliberately independent of the trading bot: no Alpaca client, no API keys, no
shared database. Its only state is an append-only CSV ledger.
"""

import argparse
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd

# market -> (Yahoo symbol, one-way cost as a fraction of turnover)
MARKETS = {
    "SP500": ("SPY", 0.0003),
    "NASDAQ": ("QQQ", 0.0003),
    "DAX": ("^GDAXI", 0.0003),
    "NIKKEI": ("^N225", 0.0005),
}
RATE_SYMBOL = "^IRX"  # 13-week US T-bill yield in percent
FINANCING_MARKUP = 0.035
VOL_TARGET, VOL_WINDOW, MAX_LEVERAGE = 0.10, 60, 2.0
TREND_WINDOW, EXIT_WINDOW, RSI_ENTRY = 200, 5, 10

START = date(2026, 12, 28)
END = date(2027, 6, 30)
END_EXTENDED = date(2027, 12, 31)
MAX_DRAWDOWN = -0.05
MIN_SHARPE = 0.5
MIN_TRADES = 10

LEDGER = Path(__file__).resolve().parent.parent / "forward_data" / "pullback_ledger.csv"
NEW_YORK = ZoneInfo("America/New_York")
MAX_STALE_DAYS = 10


def parse_chart(payload: dict) -> pd.Series:
    """Daily closes (split and dividend adjusted) indexed by exchange-local date."""
    result = payload["chart"]["result"][0]
    indicators = result["indicators"]
    closes = (indicators.get("adjclose") or [{}])[0].get("adjclose")
    closes = closes or indicators["quote"][0]["close"]
    local = pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_convert(
        result["meta"]["exchangeTimezoneName"]
    )
    series = pd.Series(closes, index=local.tz_localize(None).normalize(), dtype=float).dropna()
    return series[~series.index.duplicated(keep="last")]


def fetch() -> dict[str, pd.Series]:
    symbols = {name: symbol for name, (symbol, _) in MARKETS.items()} | {"RATE": RATE_SYMBOL}
    out = {}
    with httpx.Client(timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for name, symbol in symbols.items():
            resp = client.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                params={"range": "5y", "interval": "1d", "events": "div,split"},
            )
            resp.raise_for_status()
            out[name] = parse_chart(resp.json())
    return out


def compute(raw: dict[str, pd.Series], today: date):
    """Prices, returns, rate and target weights on the US session calendar.

    Only sessions before `today` (New York) are used, so a still-forming bar can
    never enter a signal. Every value in row t depends on data up to t only.
    """
    raw = {name: s[s.index < pd.Timestamp(today)] for name, s in raw.items()}
    calendar = raw["SP500"].index
    prices = pd.DataFrame(
        {n: raw[n].reindex(raw[n].index.union(calendar)).ffill().reindex(calendar) for n in MARKETS}
    )
    returns = prices.pct_change(fill_method=None).fillna(0)
    rate = (raw["RATE"] / 100).reindex(calendar).ffill().fillna(0)

    delta = prices.diff()
    up = delta.clip(lower=0).ewm(alpha=0.5, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=0.5, adjust=False).mean()
    rsi = 100 * up / (up + down)
    entry = (rsi < RSI_ENTRY) & (prices > prices.rolling(TREND_WINDOW).mean())
    state = pd.DataFrame(np.nan, index=calendar, columns=prices.columns)
    state[prices > prices.rolling(EXIT_WINDOW).mean()] = 0
    state[entry] = 1
    state = state.ffill().fillna(0)

    vol = returns.rolling(VOL_WINDOW).std() * np.sqrt(252)
    size = (VOL_TARGET / vol).clip(upper=MAX_LEVERAGE) / len(MARKETS)
    weights = (size * state).fillna(0)
    stale = pd.DataFrame({n: ~calendar.isin(raw[n].index) for n in MARKETS}, index=calendar)
    for name in MARKETS:
        if len(calendar) and (calendar[-1] - raw[name].index[-1]).days > MAX_STALE_DAYS:
            raise RuntimeError(f"{name} data ends {raw[name].index[-1].date()}: feed is stale")
    return returns, rate, weights, stale


def _next_weekday(day: date) -> date:
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def update(ledger: pd.DataFrame, raw: dict[str, pd.Series], now: datetime) -> pd.DataFrame:
    """Append one row per newly completed session. Existing rows never change.

    Timing: the signal at the close of t-2 is filled at the close of t-1 and
    earns the return of t. `late` marks rows written after the next session,
    i.e. their signal was not on record before its fill.
    """
    today = now.astimezone(NEW_YORK).date()
    returns, rate, weights, stale = compute(raw, today)
    calendar = returns.index
    first = pd.Timestamp(START)
    if len(ledger):
        first = pd.Timestamp(ledger["date"].iloc[-1]) + pd.Timedelta(days=1)
    names = list(MARKETS)
    rows = ledger.to_dict("records")

    for t in calendar[(calendar >= first) & (calendar <= pd.Timestamp(END_EXTENDED))]:
        i = calendar.get_loc(t)
        signal_day = calendar[i - 2].date().isoformat()
        recorded = next((r for r in reversed(rows[-3:]) if r["date"] == signal_day), None)
        held = {n: recorded[f"w_{n}"] if recorded else weights[n].iloc[i - 2] for n in names}
        previous = {n: rows[-1][f"held_{n}"] if rows else 0.0 for n in names}
        nights = (t - calendar[i - 1]).days
        gross = sum(held[n] * returns[n].iloc[i] for n in names)
        cost = sum(abs(held[n] - previous[n]) * MARKETS[n][1] for n in names)
        financing = sum(held.values()) * (rate.iloc[i] + FINANCING_MARKUP) * nights / 365
        rows.append(
            {
                "date": t.date().isoformat(),
                "recorded_at": now.astimezone(UTC).isoformat(timespec="seconds"),
                "late": int(today > _next_weekday(t.date())),
                **{f"w_{n}": weights[n].iloc[i] for n in names},
                **{f"held_{n}": held[n] for n in names},
                **{f"ret_{n}": returns[n].iloc[i] for n in names},
                "gross": gross,
                "cost": cost,
                "financing": financing,
                "net": gross - cost - financing,
                "stale": "|".join(n for n in names if stale[n].iloc[i]),
            }
        )
    return pd.DataFrame(rows)


def load_ledger(path: Path = LEDGER) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, keep_default_na=False, float_precision="round_trip")


def save_ledger(ledger: pd.DataFrame, path: Path = LEDGER) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    ledger.to_csv(tmp, index=False)
    tmp.replace(path)


def stats(ledger: pd.DataFrame) -> dict:
    net = ledger["net"]
    equity = (1 + net).cumprod()
    std = net.std()
    held = ledger[[f"held_{n}" for n in MARKETS]] > 0
    return {
        "sessions": len(ledger),
        "return": equity.iloc[-1] - 1,
        "sharpe": net.mean() / std * np.sqrt(252) if std > 0 else 0.0,
        "max_drawdown": (equity / equity.cummax().clip(lower=1) - 1).min(),
        "closed_trades": int((held.shift(1, fill_value=False) & ~held).sum().sum()),
        "late_rows": int(ledger["late"].sum()),
    }


def verdict(ledger: pd.DataFrame) -> str:
    """Apply the pre-registered criteria to the ledger."""
    if ledger.empty:
        return "RUNNING"
    last = date.fromisoformat(ledger["date"].iloc[-1])
    for end in (END, END_EXTENDED):
        window = ledger[ledger["date"] <= end.isoformat()]
        s = stats(window)
        if s["max_drawdown"] <= MAX_DRAWDOWN:
            return "FAILED (drawdown limit)"
        # the window is complete once its last session is in the ledger
        if last < end:
            return "RUNNING"
        if s["return"] <= 0:
            return "FAILED (no profit)"
        if s["sharpe"] >= MIN_SHARPE and s["closed_trades"] >= MIN_TRADES:
            return "PASSED"
    return "INCONCLUSIVE (not passed)"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pullback forward test (paper, no orders)")
    parser.add_argument("command", choices=["run", "report"])
    args = parser.parse_args(argv)
    ledger = load_ledger()

    if args.command == "run":
        updated = update(ledger, fetch(), datetime.now(UTC))
        if len(updated) > len(ledger):
            save_ledger(updated)
        print(f"added {len(updated) - len(ledger)} session(s), ledger: {LEDGER}")
        ledger = updated

    if ledger.empty:
        print(f"no completed session since the start on {START}")
        return
    s = stats(ledger)
    print(f"period        {ledger['date'].iloc[0]} .. {ledger['date'].iloc[-1]}")
    print(f"sessions      {s['sessions']} ({s['late_rows']} recorded late)")
    print(f"net return    {s['return']:.2%}")
    print(f"sharpe        {s['sharpe']:.2f}")
    print(f"max drawdown  {s['max_drawdown']:.2%}")
    print(f"closed trades {s['closed_trades']}")
    print(f"verdict       {verdict(ledger)}")


if __name__ == "__main__":
    main()
