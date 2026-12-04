"""Section 4.3 "Network down": E2 answers a data request it already holds without the network."""

from __future__ import annotations

import pytest

from tradingagents.dataflows import config as dataflows_config, router

PAST = ("NVDA", "2026-01-02", "2026-01-09")


@pytest.fixture
def market_data(tmp_path, monkeypatch):
    """The stock-data vendors, offline; ``state["down"]`` makes every one fail as an unreachable network."""
    state = {"down": False, "calls": 0}

    def fetch(*_args, **_kwargs):
        state["calls"] += 1
        if state["down"]:
            raise ConnectionError("Failed to establish a new connection: [Errno 101] Network is unreachable")
        return "NVDA rows"

    for name in ("yfinance", "alpha_vantage"):
        monkeypatch.setitem(router.VENDOR_METHODS["get_stock_data"], name, fetch)
    monkeypatch.setitem(dataflows_config._config, "data_cache_dir", str(tmp_path / "cache"))
    monkeypatch.setitem(dataflows_config._config, "e2_cache_enabled", True)
    return state


@pytest.mark.unit
def test_cached_market_data_is_served_while_the_network_is_down(market_data):
    assert router.route_to_vendor("get_stock_data", *PAST) == "NVDA rows"      # network up: fetched, cached
    market_data["down"] = True
    assert router.route_to_vendor("get_stock_data", *PAST) == "NVDA rows"      # network down: from E2
    assert market_data["calls"] == 1                                            # no fetch was attempted


@pytest.mark.unit
def test_data_not_in_the_cache_still_fails_while_the_network_is_down(market_data):
    market_data["down"] = True
    with pytest.raises(ConnectionError, match="Network is unreachable"):
        router.route_to_vendor("get_stock_data", "NVDA", "2026-02-02", "2026-02-09")
