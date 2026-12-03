"""Тесты ИИ-помощника без сети: HTTP подменяется заглушкой."""
import pandas as pd
import pytest
import requests

from src import ai_assistant as ai
from src.data_generator import generate_quotes
from src.pricing_engine import calculate_should_cost, sensitivity
from src.quote_analyzer import analyze_quotes, savings_summary


class FakeResp:
    def __init__(self, status=200, payload=None, lines=None, text=""):
        self.status_code, self._payload, self._lines, self.text = status, payload, lines or [], text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def iter_lines(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def ctx():
    r = calculate_should_cost("maintenance_equipment", 12)
    a = analyze_quotes(generate_quotes("maintenance_equipment", r.should_cost_unit, 12), r.should_cost_unit)
    return r, a, savings_summary(a, 12, r.should_cost_unit), sensitivity("maintenance_equipment", 12)


def test_context_contains_key_facts(ctx):
    r, a, s, sens = ctx
    text = ai.build_context(r, a, s, sens)
    assert "Maintenance Equipment" in text and "1 760 496" in text
    assert "Допущения (proxy" in text and "Базовые компоненты" in text
    assert all(name in text for name in a["supplier_name"])
    assert "Чувствительность" in text and "Экономия" in text


def test_context_without_quotes_and_assumptions():
    from src.pricing_engine import get_param_specs
    full = {k: v["default"] for k, v in get_param_specs("it_hardware").items()}
    text = ai.build_context(calculate_should_cost("it_hardware", 10, full))
    assert "допущений нет" in text and "КП поставщиков" not in text


def test_messages_structure_and_history_limit():
    hist = [{"role": "user", "content": f"q{i}"} for i in range(30)] + [{"role": "system", "content": "x"}]
    msgs = ai.build_messages("CTX", "Вопрос?", hist)
    assert msgs[0]["role"] == "system" and "CTX" in msgs[1]["content"]
    assert msgs[-1] == {"role": "user", "content": "Вопрос?"}
    assert len(msgs) <= 3 + 10 + 1
    assert all(m["role"] != "system" for m in msgs[1:])


def test_action_prompt():
    assert "ТОО Тест" in ai.action_prompt("email", "ТОО Тест")
    with pytest.raises(ai.AIError):
        ai.action_prompt("unknown")


def test_get_api_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert ai.get_api_key({}) is None
    assert ai.get_api_key({"OPENROUTER_API_KEY": "  k1 "}) == "k1"
    monkeypatch.setenv("OPENROUTER_API_KEY", "k2")
    assert ai.get_api_key({}) == "k2"

    class Broken:
        def get(self, _):
            raise FileNotFoundError("no secrets.toml")
    assert ai.get_api_key(Broken()) == "k2"


def test_chat_success(monkeypatch):
    seen = {}

    def fake_post(url, headers, json, timeout, stream):
        seen.update(url=url, auth=headers["Authorization"], model=json["model"], stream=json["stream"])
        return FakeResp(payload={"choices": [{"message": {"content": "Ответ"}}]})
    monkeypatch.setattr(requests, "post", fake_post)
    assert ai.chat([{"role": "user", "content": "hi"}], "KEY") == "Ответ"
    assert seen == {"url": ai.OPENROUTER_URL, "auth": "Bearer KEY", "model": ai.DEFAULT_MODEL, "stream": False}


@pytest.mark.parametrize("status,fragment", [(401, "не принят"), (402, "баланс"), (429, "Слишком много"),
                                             (503, "временно недоступен")])
def test_chat_http_errors_are_friendly(monkeypatch, status, fragment):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(status, {"error": {"message": "x"}}))
    with pytest.raises(ai.AIError, match=fragment):
        ai.chat([{"role": "user", "content": "hi"}], "KEY")


def test_chat_network_errors(monkeypatch):
    def timeout(*a, **k):
        raise requests.Timeout()
    monkeypatch.setattr(requests, "post", timeout)
    with pytest.raises(ai.AIError, match="не ответила"):
        ai.chat([], "KEY")

    def conn(*a, **k):
        raise requests.ConnectionError()
    monkeypatch.setattr(requests, "post", conn)
    with pytest.raises(ai.AIError, match="Нет соединения"):
        ai.chat([], "KEY")
    with pytest.raises(ai.AIError, match="ключ"):
        ai.chat([], "")


def test_chat_bad_payload(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(payload={"choices": []}))
    with pytest.raises(ai.AIError, match="неожиданном"):
        ai.chat([], "KEY")
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(payload={"choices": [{"message": {"content": " "}}]}))
    with pytest.raises(ai.AIError, match="пустой"):
        ai.chat([], "KEY")


def test_stream_parsing(monkeypatch):
    lines = [b": OPENROUTER PROCESSING", b"", 'data: {"choices":[{"delta":{"content":"При"}}]}'.encode(),
             b'data: {"choices":[{"delta":{}}]}', b"data: not-json",
             'data: {"choices":[{"delta":{"content":"вет"}}]}', b"data: [DONE]",
             'data: {"choices":[{"delta":{"content":"лишнее"}}]}'.encode()]
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(lines=lines))
    assert "".join(ai.chat_stream([], "KEY")) == "Привет"


def test_stream_error_event():
    with pytest.raises(ai.AIError, match="перегружен"):
        list(ai.iter_sse_text(['data: {"error":{"message":"перегружен"}}'.encode()]))


def test_reasoning_and_token_budget_sent(monkeypatch):
    seen = {}

    def fake_post(url, headers, json, timeout, stream):
        seen.update(json)
        return FakeResp(payload={"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(requests, "post", fake_post)
    ai.chat([], "KEY")
    assert seen["reasoning"] == {"enabled": False} and seen["max_tokens"] >= 2000
    ai.chat([], "KEY", model="anthropic/claude-sonnet-5.5")
    assert seen["reasoning"] == {"effort": "low"}


def test_empty_answer_after_length_limit(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(
        payload={"choices": [{"message": {"content": None}, "finish_reason": "length"}]}))
    with pytest.raises(ai.AIError, match="лимит"):
        ai.chat([], "KEY")
    with pytest.raises(ai.AIError, match="лимит"):
        list(ai.iter_sse_text([b": OPENROUTER PROCESSING", b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}']))
    with pytest.raises(ai.AIError, match="пустой"):
        list(ai.iter_sse_text([b": OPENROUTER PROCESSING", b""]))
