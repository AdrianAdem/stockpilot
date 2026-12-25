# Forward test: RSI(2) pullback

**Criteria fixed on 2026-12-25, before the first session of the test. Do not revise
them or the rules while it runs.**

A separate paper experiment next to the bot's own [FORWARD-TEST.md](FORWARD-TEST.md).
It keeps a simulated book, places no orders, needs no API keys and does not touch
the Alpaca account, its positions or stops. Alpaca cannot trade the DAX or Nikkei
anyway.

## Why

In the backtest the rule had a net Sharpe of 0.18 for 2007–2019 and 0.48 for
2020–2026. That is below the 0.5 bar in the first period, and picking it for the
second would be cherry-picking (it was one of 7 rules tried). Only unseen data
can add evidence.

## Rules (frozen as tested)

| | |
|---|---|
| Markets | SPY, QQQ, DAX (`^GDAXI`), Nikkei (`^N225`), on US session dates |
| Entry | RSI(2) below 10 and close above the 200-day average |
| Exit | close above the 5-day average |
| Fill | close of the session after the signal |
| Size | 10% annual volatility target (60 days), at most 2x, divided by 4 |
| Costs | 0.03% per unit of turnover (Nikkei 0.05%), financing at T-bill rate + 3.5% |

## Duration and criteria

Test window: **2026-12-28 to 2029-12-31** (three years), measured after costs.
It was first set to six months and lengthened on 2026-12-25, before the first
session, because six months says almost nothing.

| Result | Condition |
|---|---|
| **Failed** | drawdown of 10% or worse at any time (stop immediately), or net return ≤ 0 at the end |
| **Passed** | at the end: net return > 0, Sharpe ≥ 0.5 and at least 60 closed trades |
| **Inconclusive** | anything else: counts as not passed |

There is no early pass and no extension. Interim reports are for information only.

For scale, over rolling three-year windows from 2007 to 2026 the backtest had a
median of 90 closed trades and a median total return of +2.9%; about 1 window in
20 had a drawdown of 9.4% or worse, and 17% of windows did not make money.

## What this can and cannot show

**Still limited.** Over three years the standard error of an annualised Sharpe
ratio is about 0.6. A rule with no edge would still show a Sharpe of 0.5 or more
roughly one time in five (six months: one in three); a rule with a true Sharpe of
0.5 only one time in two. "Passed" means "some support", not "proven". It never
justifies real money or a challenge fee on its own.

## Running it

```bash
python -m forward.pullback run      # record completed sessions
python -m forward.pullback report
```

Once a week is enough; a missed run is caught up. Rows written after the next
session are flagged `late`. The rules are mechanical, so late rows are still out
of sample, but their signals were not on record before the fill.

The ledger is `forward_data/pullback_ledger.csv` (local, not in git). Recorded rows
are never recomputed, even if Yahoo later restates adjusted prices. Back it up if
the machine changes.

## Limits

- SPY and QQQ stand in for index CFDs. The DAX includes dividends, the Nikkei does not.
- DAX and Nikkei close before New York. Filling one session later avoids lookahead,
  but on their holidays the last close is carried forward (`stale` column).
- Intraday losses, real swap rates and real spreads are not modelled.
