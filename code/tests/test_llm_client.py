import json
from typing import Literal

from pydantic import BaseModel

from buyorwait.llm_client import LlmClient, TransportResponse


class Tiny(BaseModel):
    kind: Literal["a", "b"]
    value: int


class FakeTransport:
    def __init__(self, texts):
        self.texts = list(texts)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        return TransportResponse(text=self.texts.pop(0), input_tokens=11, output_tokens=7,
                                 model="claude-opus-5-5", stop_reason="end_turn")


def _client(tmp_path, texts):
    transport = FakeTransport(texts)
    return LlmClient(transport=transport, cache_dir=tmp_path / "cache", call_log=tmp_path / "calls.jsonl"), transport


CONTENT = [{"type": "text", "text": "hello"}]


def test_valid_response_parsed_and_tokens_logged(tmp_path):
    client, _ = _client(tmp_path, ['{"kind": "a", "value": 3}'])
    assert client.extract("sys", CONTENT, Tiny) == Tiny(kind="a", value=3)
    line = json.loads((tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert (line["input_tokens"], line["output_tokens"], line["cached"], line["model"]) == (11, 7, False, "claude-opus-5-5")


def test_cache_hit_skips_transport(tmp_path):
    client, transport = _client(tmp_path, ['{"kind": "b", "value": 1}'])
    client.extract("sys", CONTENT, Tiny)
    again = client.extract("sys", CONTENT, Tiny)
    assert again == Tiny(kind="b", value=1) and len(transport.requests) == 1
    lines = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[1])["cached"] is True


def test_invalid_json_retried_with_error(tmp_path):
    client, transport = _client(tmp_path, ["not json", '{"kind": "a", "value": 2}'])
    assert client.extract("sys", CONTENT, Tiny) == Tiny(kind="a", value=2)
    assert "invalid" in json.dumps(transport.requests[1]["messages"][-1]).lower()


def test_invalid_json_twice_then_fallback(tmp_path):
    client, transport = _client(tmp_path, ["nope", '{"kind": "z", "value": 1}', "still bad"])
    assert client.extract("sys", CONTENT, Tiny) is None
    assert len(transport.requests) == 3  # first try + 2 schema retries
    assert not list((tmp_path / "cache").glob("*.json"))  # failures are never cached


def test_ec15_key_not_in_call_log(tmp_path, monkeypatch):
    monkeypatch.setenv("BUYORWAIT_ANTHROPIC_API_KEY", "sk-test-DUMMY-123456")
    client, _ = _client(tmp_path, ['{"kind": "a", "value": 1}'])
    client.extract("sys", CONTENT, Tiny)
    assert "sk-test-DUMMY-123456" not in (tmp_path / "calls.jsonl").read_text(encoding="utf-8")


def test_image_data_not_logged(tmp_path):
    client, _ = _client(tmp_path, ['{"kind": "a", "value": 1}'])
    img = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD" * 500}}]
    client.extract("sys", img, Tiny)
    text = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert "QUJDQUJD" not in text and "base64 omitted" in text
