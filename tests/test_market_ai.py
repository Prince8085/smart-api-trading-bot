from types import SimpleNamespace

from app.models.market_ai import MarketAI, NimClient

FACTS = dict(symbol="NIFTY", candle_time="11:00", action=dict(verdict="WAIT"))


def reply_of(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def client(reply=None, error=None, fail_models=()):
    calls = []

    def create(**kw):
        calls.append(kw)
        if error and (not fail_models or kw["model"] in fail_models):
            raise error
        return reply_of(reply)

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), calls


def http_error(code):
    err = Exception(str(code))
    err.status_code = code
    return err


def test_without_a_key_it_says_how_to_enable():
    res = MarketAI(api_key=None).explain(FACTS)
    assert not res["ok"] and "NVIDIA_API_KEY" in res["error"]


def test_same_candle_and_question_calls_the_model_once():
    c, calls = client("Market sideways hai")
    ai = MarketAI(client=c)
    assert ai.explain(FACTS)["text"] == ai.explain(FACTS)["text"] == "Market sideways hai"
    assert len(calls) == 1


def test_bad_key_gives_a_clear_message_without_trying_another_model():
    c, calls = client(error=http_error(401))
    res = MarketAI(client=c).explain(FACTS)
    assert not res["ok"] and "galat" in res["error"] and len(calls) == 1


def test_busy_main_model_falls_back_to_the_second_one():
    c, calls = client("Backup jawab", error=http_error(429), fail_models=("main",))
    res = MarketAI(client=c, model="main", fallback="backup").explain(FACTS)
    assert res["ok"] and res["text"] == "Backup jawab"
    assert [k["model"] for k in calls] == ["main", "backup"]


def test_an_answer_repeated_twice_is_shown_once():
    once = "Abhi: flat hai.\n\nKarna kya hai: WAIT."
    c, _ = client(once + once)
    assert MarketAI(client=c).explain(FACTS)["text"] == once


def test_nim_request_turns_thinking_off_and_reads_the_reply():
    sent = {}

    def post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": "ok"}}]})

    out = NimClient("k", post=post).chat.completions.create(model="m", messages=[])
    assert out.choices[0].message.content == "ok"
    assert sent["url"].startswith("https://integrate.api.nvidia.com/")
    assert sent["headers"]["Authorization"] == "Bearer k"
    assert sent["body"]["chat_template_kwargs"] == {"enable_thinking": False}


def test_nim_error_status_is_exposed():
    post = lambda url, headers, json, timeout: SimpleNamespace(status_code=401, json=lambda: {})
    c, _ = NimClient("k", post=post), None
    res = MarketAI(client=c).explain(FACTS)
    assert "galat" in res["error"]
