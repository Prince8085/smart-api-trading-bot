import pytest

from app.agents.strike_selector import bs_price, implied_vol, rank_strikes

YEAR = 365 * 24 * 3600


def chain(spot, T, iv=0.15, step=50, n=8, lot=65, spread=0.006):
    out = []
    atm = round(spot / step) * step
    for k in range(-n, n + 1):
        K = atm + k * step
        px = bs_price(spot, K, T, iv, "CE")
        half = max(0.05, px * spread / 2)
        out.append(dict(strike=K, price=px, bid=px - half, ask=px + half, oi=1e6, lot=lot,
                        tradingsymbol=f"NIFTY{K}CE"))
    return out


CFG = dict(win_rate=0.33, min_delta=0.35, max_delta=0.70, min_premium=20, max_premium=1200, max_spread_pct=2,
           min_oi=50000, risk_budget=4000, cap_budget=190000, one_lot_risk_cap=24000, max_lots=2)


def test_implied_vol_round_trip():
    T = 7 / 365
    px = bs_price(26000, 26100, T, 0.18, "CE")
    assert implied_vol(px, 26000, 26100, T, "CE") == pytest.approx(0.18, abs=1e-3)


def test_lottery_and_deep_itm_strikes_are_rejected():
    spot, T = 26000.0, 7 / 365
    ranked, rejected = rank_strikes("BUY_CE", spot, spot - 100, spot + 400, chain(spot, T), T, 90, CFG)
    assert ranked, "some strike must survive"
    assert all(CFG["min_delta"] <= abs(r["delta"]) <= CFG["max_delta"] for r in ranked)
    reasons = " ".join(r.get("why", "") for r in rejected)
    assert "lottery" in reasons and "too high" in reasons


def test_best_strike_has_highest_score_and_positive_gain():
    spot, T = 26000.0, 7 / 365
    ranked, _ = rank_strikes("BUY_CE", spot, spot - 100, spot + 400, chain(spot, T), T, 90, CFG)
    assert ranked[0]["score"] == max(r["score"] for r in ranked)
    assert ranked[0]["gain"] > 0 and ranked[0]["rr"] > 1


def test_unaffordable_lot_is_rejected():
    spot, T = 26000.0, 7 / 365
    cfg = dict(CFG, risk_budget=200, cap_budget=9500, one_lot_risk_cap=1200)  # ₹10k account
    ranked, rejected = rank_strikes("BUY_CE", spot, spot - 100, spot + 400, chain(spot, T), T, 90, cfg)
    assert not ranked
    assert any("exceeds budget" in r.get("why", "") for r in rejected)


def test_put_direction_uses_put_pricing():
    spot, T = 26000.0, 7 / 365
    rows = []
    for K in range(25600, 26450, 50):
        px = bs_price(spot, K, T, 0.15, "PE")
        rows.append(dict(strike=K, price=px, bid=px * 0.997, ask=px * 1.003, oi=1e6, lot=65))
    ranked, _ = rank_strikes("BUY_PE", spot, spot + 100, spot - 400, rows, T, 90, CFG)
    assert ranked and all(r["delta"] < 0 for r in ranked) and ranked[0]["kind"] == "PE"
