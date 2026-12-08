from types import SimpleNamespace

from app.models.market_ai import MarketAI

FACTS = dict(symbol="NIFTY", candle_time="11:00", action=dict(verdict="WAIT"))


def client(reply=None, error=None):
    calls = []

    def create(**kw):
        calls.append(kw)
        if error:
            raise error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), calls


def test_without_a_key_it_says_how_to_enable():
    res = MarketAI(api_key=None).explain(FACTS)
    assert not res["ok"] and "GROQ_API_KEY" in res["error"]


def test_same_candle_and_question_calls_the_model_once():
    c, calls = client("Market sideways hai")
    ai = MarketAI(client=c)
    assert ai.explain(FACTS)["text"] == ai.explain(FACTS)["text"] == "Market sideways hai"
    assert len(calls) == 1


def test_bad_key_gives_a_clear_message():
    err = Exception("401")
    err.status_code = 401
    c, _ = client(error=err)
    res = MarketAI(client=c).explain(FACTS)
    assert not res["ok"] and "galat" in res["error"]
