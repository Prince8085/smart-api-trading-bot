import copy

from app.agents.strike_explain import compare_rows, explain_selection, grade_for, warnings_for


def cand(strike, entry=100.0, gain=300.0, loss=50.0, delta=0.4, spread=0.8, lot=75, rr=None, score=1.0, **kw):
    d = dict(strike=strike, tradingsymbol=f"NIFTY{strike}CE", entry=entry, gain=gain, loss=loss, lot=lot, delta=delta, spread_pct=spread,
             rr=rr if rr is not None else round(gain / loss, 2), lots=1, small_account=False, score=score)
    d.update(kw)
    return d


def sel(cands, rejected=(), spot=25900.0, days=6.0):
    return dict(ok=bool(cands), spot=spot, sl_spot=25800.0, target_spot=26100.0, days_to_expiry=days, best=cands[0] if cands else None,
                candidates=list(cands), rejected=list(rejected))


def test_rupee_figures_and_breakeven_for_call_and_put():
    out = explain_selection(sel([cand(26000)]), "BUY_CE")["best"]
    assert out["profit_at_target_lot"] == 300 * 75 and out["loss_at_stop_lot"] == 50 * 75
    assert out["breakeven_spot"] == 26100.0 and out["breakeven_move"] == 200.0
    put = explain_selection(sel([cand(25800)]), "BUY_PE")["best"]
    assert put["breakeven_spot"] == 25700.0 and put["breakeven_move"] == 200.0


def test_ranking_is_never_changed():
    cs = [cand(26000, rr=6), cand(25900, rr=1.0, score=0.5), cand(26100, rr=3, score=0.9)]
    out = explain_selection(sel(copy.deepcopy(cs)), "BUY_CE")
    assert [c["strike"] for c in out["candidates"]] == [26000, 25900, 26100]
    assert out["best"]["strike"] == 26000


def test_warnings_grade_and_why_line():
    assert grade_for(cand(26000, rr=6), []) == "good"
    risky = cand(26500, delta=0.2, rr=0.9)
    assert grade_for(risky, warnings_for(risky, 6)) == "risky"
    assert any("Spread" in w for w in warnings_for(cand(26000, spread=2.4), 6))
    assert any("theta" in w for w in warnings_for(cand(26000), 1))
    out = explain_selection(sel([cand(26000)]), "BUY_CE")
    assert "₹22,500" in out["why_line"] and "₹3,750" in out["why_line"]


def test_compare_shows_atm_otm_and_best_with_failures_named():
    best = cand(26000, rr=6)
    atm = cand(25900, score=None, why="spread 4% too wide")
    atm.pop("score")
    otm = cand(25950)
    out = explain_selection(sel([best, otm], rejected=[atm]), "BUY_CE")
    labels = [c["label"] for c in out["compare"]]
    assert labels[0].startswith("ATM") and any(l.startswith("1 step OTM") for l in labels) and any(l.startswith("Best") for l in labels)
    assert out["compare"][0]["passed"] is False and "spread" in out["compare"][0]["why"]


def test_failed_selection_passes_through():
    out = explain_selection(dict(ok=False, reason="Spot price unavailable"), "BUY_CE")
    assert out["ok"] is False and "why_line" not in out
