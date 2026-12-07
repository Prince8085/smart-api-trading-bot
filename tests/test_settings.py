import json

from app.config.settings import RESEARCH_KEYS, SCHEMA, Settings


def test_defaults_are_the_research_backed_ones(settings):
    assert settings.get("strategies_enabled") == ["noise_breakout"]
    assert settings.get("strike_selection") == "SMART"
    assert settings.get("reward_risk") == 4.0
    assert settings.get("breakeven_at_r") == 0.0


def test_v1_file_is_migrated_but_user_values_kept(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"capital": 55555, "max_trades_per_day": 7,
                             "strategies_enabled": ["vwap_trend", "orb"], "reward_risk": 2.0}))
    s = Settings(path=str(p))
    assert s.get("capital") == 55555 and s.get("max_trades_per_day") == 7      # kept
    assert s.get("strategies_enabled") == ["noise_breakout"]                  # research default
    assert s.get("reward_risk") == 4.0
    saved = json.loads(p.read_text())
    assert saved["_version"] == 2
    # after migration a user change to a research key sticks
    s.update({"reward_risk": 3.0})
    assert Settings(path=str(p)).get("reward_risk") == 3.0


def test_invalid_values_are_rejected(settings):
    applied, errors = settings.update({"capital": -5, "strike_selection": "WILD", "unknown_key": 1})
    assert not applied and set(errors) == {"capital", "strike_selection", "unknown_key"}


def test_research_keys_exist_in_schema():
    assert RESEARCH_KEYS <= set(SCHEMA)
