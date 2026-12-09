"""Broker-side stop-loss and exit flows — the code paths that touch real money."""
from conftest import make_plan

from app.utils.position_manager import PositionManager


def pm_for(fake_api, settings, tmp_path, paper):
    settings.update({"capital": 200000})
    return PositionManager(fake_api, settings, paper_trading=paper, state_dir=str(tmp_path / "state"))


def test_paper_round_trip_writes_journal(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=True)
    fake_api.set_quote("T1", 100.0)
    assert pm.open_position(make_plan())["status"] == "SUCCESS"
    assert not fake_api.calls, "paper mode must never call the broker"
    fake_api.ltp["T1"] = 185.0  # above SMART target 180
    out = pm.update()
    assert out and out[0]["status"] == "CLOSED" and not pm.positions
    assert len(pm.read_journal()) == 1 and float(pm.read_journal()[0]["net_pnl"]) > 0


def test_live_entry_places_broker_sl(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=False)
    fake_api.ltp["T1"] = 100.0
    res = pm.open_position(make_plan())
    assert res["status"] == "SUCCESS"
    pos = pm.positions[0]
    assert pos["sl_order_id"] and ("sl", 65, pos["stop_loss"]) in fake_api.calls


def test_broker_sl_fill_closes_position_without_extra_sell(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=False)
    fake_api.ltp["T1"] = 100.0
    pm.open_position(make_plan())
    oid = pm.positions[0]["sl_order_id"]
    fake_api.orders[oid] = {"status": "complete", "avg_price": 78.5, "filled_qty": 65, "text": ""}
    sells_before = sum(1 for c in fake_api.calls if c[:2] == ("order", "SELL"))
    pm._last_sl_check = 0
    out = pm.update()
    assert out and "Broker SL" in out[0]["trade"]["exit_reason"]
    assert not pm.positions
    assert sum(1 for c in fake_api.calls if c[:2] == ("order", "SELL")) == sells_before, "must not double-sell"


def test_software_exit_cancels_resting_sl_first(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=False)
    fake_api.ltp["T1"] = 100.0
    pm.open_position(make_plan())
    oid = pm.positions[0]["sl_order_id"]
    fake_api.ltp["T1"] = 190.0  # target hit -> software sells
    pm._last_sl_check = 10 ** 12  # skip the periodic broker check
    pm.update()
    kinds = [c[0] for c in fake_api.calls]
    assert ("cancel", oid, "STOPLOSS") in fake_api.calls
    assert kinds.index("cancel") < len(kinds) - 1 and fake_api.calls[-1][:2] == ("order", "SELL")
    assert not pm.positions


def test_trailing_stop_modifies_broker_order(market_time, fake_api, settings, tmp_path):
    settings.update({"trail_mode": "pct", "trail_pct": 10, "breakeven_at_r": 1.0})
    pm = pm_for(fake_api, settings, tmp_path, paper=False)
    fake_api.ltp["T1"] = 100.0
    pm.open_position(make_plan(premium_target=400.0))
    pm._last_sl_check = 10 ** 12
    fake_api.ltp["T1"] = 150.0  # +2.5R -> breakeven + trail to 135
    pm.update()
    mods = [c for c in fake_api.calls if c[0] == "modify"]
    assert mods and mods[-1][2] >= 130


def test_live_mcx_orders_are_blocked(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=False)
    res = pm.open_position(make_plan(exchange="MCX", tradingsymbol="GOLDM29DEC26130000CE"))
    assert res["status"] == "REJECTED" and "MCX" in res["reason"] and not fake_api.calls


def test_daily_loss_limit_halts_trading(market_time, fake_api, settings, tmp_path):
    pm = pm_for(fake_api, settings, tmp_path, paper=True)
    pm.realized_pnl = -0.11 * 200000
    ok, why = pm.is_trading_allowed()
    assert not ok and "loss limit" in why.lower()
