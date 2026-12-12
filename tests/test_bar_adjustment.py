"""Every bars request must ask Alpaca for split- and dividend-adjusted prices.

Raw bars turn a 10:1 split into a -90% day, which corrupts indicators and
backtests for every symbol whose history spans a split.
"""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from data.alpaca_client import AlpacaClient


@pytest.fixture
def client():
    c = object.__new__(AlpacaClient)
    c.data_url = "https://data.alpaca.markets"
    c._request = AsyncMock(return_value={"bars": []})
    return c


def _params(client):
    return client._request.await_args.kwargs["params"]


def test_single_symbol_bars_are_adjusted(client):
    asyncio.run(client.get_bars("NVDA"))
    assert _params(client)["adjustment"] == "all"


def test_completed_daily_bars_are_adjusted(client):
    as_of = datetime.fromisoformat("2026-09-16T15:00:00+00:00")
    asyncio.run(client.get_completed_daily_bars("NVDA", as_of=as_of))
    assert _params(client)["adjustment"] == "all"


def test_multi_symbol_bars_are_adjusted(client):
    client._request = AsyncMock(return_value={"bars": {}})
    asyncio.run(client.get_bars_multi(["NVDA", "AVGO"], "1Day", limit=10))
    assert _params(client)["adjustment"] == "all"
