from datetime import datetime

from app.agents.strike_compare import compare, hold_until, side_plan, theta_cost
from app.agents.strike_explain import explain_selection

NOW = datetime(2026, 12, 9, 13, 40)


def mk(direction, strike, rr=6.0, entry=100.0, iv=15.0, spread=0.3, delta=0.4):
    c = dict(strike=strike, tradingsymbol=f"NIFTY{strike}{'CE' if direction == 'BUY_CE' else 'PE'}", entry=entry, gain=entry * 2, loss=entry / 3,
             lot=75, delta=delta if direction == "BUY_CE" else -delta, spread_pct=spread, rr=rr, lots=1, small_account=False, iv=iv,
             prem_at_sl=entry * 0.7, prem_at_target=entry * 3, score=1.0, pct_gain=200.0, pct_loss=33.3)
    sel = dict(ok=True, spot=25900.0, sl_spot=25800.0 if direction == "BUY_CE" else 26000.0, target_spot=26200.0 if direction == "BUY_CE" else 25600.0,
               days_to_expiry=6.0, hold_min=90, best=c, candidates=[c], rejected=[])
    return explain_selection(sel, direction)


def chain(sent="NEUTRAL", ob=None, pcr=1.0, sup=25800, res=26000):
    return dict(available=True, pcr=pcr, sentiment=sent, oi_change_bias=ob, support_strike=sup, resistance_strike=res, max_pain=25900, expiry="15DEC2026")


def test_hold_until_is_capped_by_square_off_and_theta_is_positive():
    assert hold_until(NOW, 90, "15:15").strftime("%H:%M") == "15:10"
    assert hold_until(NOW, 120, "15:15").strftime("%H:%M") == "15:15"
    b = mk("BUY_CE", 26000)["best"]
    assert theta_cost(b, 25900.0, 6.0, 90, "CE") > 0
    assert theta_cost(b, 25900.0, 6.0, 180, "CE") > theta_cost(b, 25900.0, 6.0, 30, "CE")


def test_side_plan_has_stop_target_time_and_hard_exit_in_numbers():
    p = side_plan(mk("BUY_PE", 25800), "BUY_PE", NOW, "15:15", chain())
    kinds = [r["kind"] for r in p["rules"]]
    assert kinds == ["stop", "target", "time", "hard"]
    assert "26,000.0" in p["rules"][0]["text"] and "upar" in p["rules"][0]["text"]
    assert p["hold_until"] == "15:10" and p["breakeven_spot"] == 25700.0


def test_target_beyond_wall_gets_a_warning():
    p = side_plan(mk("BUY_CE", 26000), "BUY_CE", NOW, "15:15", chain(res=26100))
    assert any("resistance 26100" in w for w in p["warnings"])


def test_lean_needs_two_more_factors_and_names_each_one():
    call, put = mk("BUY_CE", 26000), mk("BUY_PE", 25800)
    out = compare(call, put, chain("BULLISH", "BULLISH", pcr=1.4, sup=25850, res=26300), "BULLISH", 20.0, NOW, "15:15")
    assert out["lean"] == "CALL" and out["call_points"] - out["put_points"] >= 2
    assert all(f["text"] for f in out["factors"]) and "CALL side" in out["verdict"]
    mixed = compare(call, put, chain("BULLISH"), "BEARISH", None, NOW, "15:15")
    assert mixed["lean"] is None and "barabar" in mixed["verdict"]


def test_missing_chain_or_side_is_handled_honestly():
    bad = dict(ok=False, reason="Spot price unavailable")
    out = compare(mk("BUY_CE", 26000), bad, dict(available=False, reason="OI zero"), "BULLISH", 5.0, NOW, "15:15")
    assert out["put"]["ok"] is False and out["chain"]["available"] is False
    assert not any(f["name"] in ("PCR", "OI badlav (live)") for f in out["factors"])
    assert "signal nahi" in out["disclaimer"]
