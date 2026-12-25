"""The pullback forward test must not look ahead, rewrite history or trade."""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from forward import pullback as pb


def _raw(seed: int = 1) -> dict[str, pd.Series]:
    days = pd.bdate_range("2025-06-02", "2027-12-31")
    rng = np.random.default_rng(seed)
    raw = {
        name: pd.Series(100 * np.cumprod(1 + rng.normal(0.001, 0.01, len(days))), index=days)
        for name in pb.MARKETS
    }
    raw["RATE"] = pd.Series(4.0, index=days)
    return raw


def _at(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T15:00:00").replace(tzinfo=UTC)


def _run(now: str, raw=None, ledger=None) -> pd.DataFrame:
    return pb.update(pd.DataFrame() if ledger is None else ledger, raw or _raw(), _at(now))


def test_current_session_is_excluded():
    assert _run("2027-02-10")["date"].iloc[-1] == "2027-02-09"
    assert _run("2027-02-10")["date"].iloc[0] == "2026-12-28"


def test_future_data_cannot_change_recorded_values():
    raw = _raw()
    cut = pd.Timestamp("2027-03-01")
    changed = {n: s.where(s.index < cut, s * 3) for n, s in raw.items()}
    pd.testing.assert_frame_equal(_run("2027-03-01", raw), _run("2027-03-01", changed))


def test_position_uses_the_signal_from_two_sessions_before():
    ledger = _run("2027-06-01")
    for name in pb.MARKETS:
        assert np.allclose(ledger[f"held_{name}"].iloc[2:], ledger[f"w_{name}"].iloc[:-2])
    assert ledger[[f"held_{n}" for n in pb.MARKETS]].to_numpy().sum() > 0


def test_incremental_runs_keep_old_rows_even_if_prices_are_restated(tmp_path):
    path = tmp_path / "ledger.csv"
    pb.save_ledger(_run("2027-02-10"), path)
    first = pb.load_ledger(path)
    restated = _raw(seed=2)
    both = pb.update(first, restated, _at("2027-02-15"))
    pd.testing.assert_frame_equal(both.iloc[: len(first)], first)
    # the next fills come from the recorded signal, not from the restated prices
    assert both["held_SP500"].iloc[len(first)] == first["w_SP500"].iloc[-2]


def test_rows_written_after_the_next_session_are_marked_late():
    ledger = _run("2027-02-10")
    assert ledger["late"].iloc[-1] == 0
    assert ledger["late"].iloc[0] == 1


def test_costs_and_financing_reduce_the_return():
    ledger = _run("2027-06-01")
    assert (ledger["cost"] >= 0).all() and ledger["cost"].sum() > 0
    assert np.allclose(ledger["net"], ledger["gross"] - ledger["cost"] - ledger["financing"])


def _ledger(end: str, daily: list[float], trades: int = 20) -> pd.DataFrame:
    days = pd.bdate_range(pb.START, end)
    held = np.zeros(len(days))
    held[1 : 2 * trades : 2] = 0.1
    frame = {f"held_{n}": 0.0 for n in pb.MARKETS} | {"held_SP500": held}
    return pd.DataFrame(
        {"date": days.strftime("%Y-%m-%d"), "net": np.resize(daily, len(days)), "late": 0, **frame}
    )


@pytest.mark.parametrize(
    "ledger, expected",
    [
        (_ledger("2027-03-31", [0.002, -0.001]), "RUNNING"),
        (_ledger("2027-03-31", [-0.01]), "FAILED (drawdown limit)"),
        (_ledger("2027-06-30", [0.002, -0.001]), "PASSED"),
        (_ledger("2027-06-30", [0.001, -0.0011]), "FAILED (no profit)"),
        (_ledger("2027-06-30", [0.002, -0.001], trades=3), "RUNNING"),
        (_ledger("2027-12-31", [0.002, -0.001], trades=3), "INCONCLUSIVE (not passed)"),
    ],
)
def test_verdict(ledger, expected):
    assert pb.verdict(ledger) == expected


def test_module_cannot_reach_the_broker():
    source = Path(pb.__file__).read_text()
    assert "from data" not in source and "from execution" not in source
    assert "paper-api" not in source and "ALPACA" not in source
