"""A paper entry fills at the contract's latest quote read at the moment of entry — never at the plan-time price."""
import pytest
from conftest import make_plan

from app.utils.entry_quote import QUOTE_MAX_AGE_S
from app.utils.position_manager import PositionManager


def paper_pm(fake_api, settings, tmp_path):
    settings.update({"capital": 200000})
    return PositionManager(fake_api, settings, paper_trading=True, state_dir=str(tmp_path / "state"))


def test_entry_uses_the_fresh_quote_not_the_plan_price(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)
    fake_api.set_quote("T1", 120.0, age_s=2)           # option ran from the plan's 100 to 120 while the scan finished
    res = pm.open_position(make_plan(option_ltp=100.0))
    assert res["status"] == "SUCCESS"
    pos = pm.positions[0]
    assert pos["entry_price"] == round(120.0 * 1.003, 2)          # old code: round(100 * 1.003, 2) == 100.3
    assert pos["plan_option_ltp"] == 100.0 and pos["quote_price"] == 120.0 and pos["quote_age_s"] == 2.0
    assert fake_api.quote_calls == [("NFO", "T1")], "the quote must be read for the trade's own contract, once"
    assert not fake_api.calls, "paper mode must never call the broker"


def test_missing_quote_means_no_fill(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)         # no quote for T1 at all
    res = pm.open_position(make_plan())
    assert res["status"] == "REJECTED" and res["code"] == "quote_missing"
    assert not pm.positions and not pm.closed_today


def test_stale_quote_means_no_fill(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)
    fake_api.set_quote("T1", 100.0, age_s=QUOTE_MAX_AGE_S + 60)
    res = pm.open_position(make_plan())
    assert res["status"] == "REJECTED" and res["code"] == "quote_stale"
    assert "old" in res["reason"] and not pm.positions


def test_a_quote_that_cannot_show_its_age_is_not_trusted(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)
    fake_api.set_quote("T1", 100.0, with_time=False)
    res = pm.open_position(make_plan())
    assert res["status"] == "REJECTED" and res["code"] == "quote_no_time" and not pm.positions


def test_the_plan_price_is_never_a_fallback(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)
    fake_api.ltp["T1"] = 100.0                          # an LTP cache entry exists, but there is no quote
    res = pm.open_position(make_plan(option_ltp=100.0))
    assert res["status"] == "REJECTED" and not pm.positions


@pytest.mark.parametrize("quote,code", [(79.0, "price_beyond_plan_sl"), (181.0, "price_beyond_plan_target")])
def test_a_price_already_past_the_plan_levels_is_not_entered(market_time, fake_api, settings, tmp_path, quote, code):
    pm = paper_pm(fake_api, settings, tmp_path)
    fake_api.set_quote("T1", quote)
    res = pm.open_position(make_plan())                 # plan SL 80, target 180
    assert res["status"] == "REJECTED" and res["code"] == code and not pm.positions


def test_a_rejected_entry_does_not_use_up_a_trade_of_the_day(market_time, fake_api, settings, tmp_path):
    pm = paper_pm(fake_api, settings, tmp_path)
    pm.open_position(make_plan())                       # rejected: no quote
    fake_api.set_quote("T1", 100.0)
    assert pm.open_position(make_plan())["status"] == "SUCCESS"


def test_live_entry_is_unchanged_by_the_paper_quote_rule(market_time, fake_api, settings, tmp_path):
    settings.update({"capital": 200000})
    pm = PositionManager(fake_api, settings, paper_trading=False, state_dir=str(tmp_path / "state"))
    fake_api.ltp["T1"] = 100.0
    assert pm.open_position(make_plan())["status"] == "SUCCESS"
    assert fake_api.quote_calls == [], "live orders still price from the broker order flow, not this check"
