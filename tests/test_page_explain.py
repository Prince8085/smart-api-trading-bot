from types import SimpleNamespace

from app.models.market_ai import MarketAI, MARKER_SYSTEM, PAGE_SYSTEM


def fake_client(reply="Theek hai."):
    calls = []

    def create(**body):
        calls.append(body)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), calls


def test_page_explain_sends_only_the_given_facts_and_forbids_new_signals():
    client, calls = fake_client()
    res = MarketAI(client=client).explain_page("oc", {"pcr": 1.02}, "PCR kya hai?")
    assert res == dict(ok=True, text="Theek hai.")
    system, user = calls[0]["messages"][0]["content"], calls[0]["messages"][1]["content"]
    assert system == PAGE_SYSTEM and "signal" in system and "mat do" in system
    assert '"pcr": 1.02' in user and "PCR kya hai?" in user


def test_explainers_fail_softly_without_a_key_or_on_error():
    assert MarketAI(client=None).explain_page("desk", {}, None)["ok"] is False
    assert MarketAI(client=None).explain_marker({})["ok"] is False

    def boom(**kw):
        raise RuntimeError("down")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    assert MarketAI(client=client).explain_page("desk", {}, None)["ok"] is False


def test_marker_prompt_keeps_not_recorded_rule():
    assert "Not recorded" in MARKER_SYSTEM
