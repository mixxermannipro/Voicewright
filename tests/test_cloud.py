"""Cloud providers against fake HTTP (issue #91). No real keys needed."""
import io
import json
import socket
import urllib.error

import numpy as np
import pytest

from voicewright import keystore, net
from voicewright.engines import cloud
from voicewright.net import CloudError


class FakeResp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def capture(monkeypatch):
    calls: list = []
    replies: list = []

    def fake(req, timeout=0):
        calls.append(req)
        body = replies.pop(0) if replies else {"text": "hallo"}
        if isinstance(body, Exception):
            raise body
        return FakeResp(json.dumps(body).encode())
    monkeypatch.setattr(net.urllib.request, "urlopen", fake)
    monkeypatch.setattr(keystore, "get_key", lambda p: "sk-test-123456789")
    return calls, replies


def _http(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b'{"error":"x"}'))


@pytest.mark.parametrize("code,kind", [(401, "auth"), (403, "auth"), (429, "rate"), (400, "bad_request"),
                                       (500, "server"), (503, "server")])
def test_error_mapping(capture, code, kind):
    capture[1].append(_http(code))
    with pytest.raises(CloudError) as e:
        net.request_json("GET", "https://<scrubbed-url-domain>", {})
    assert e.value.kind == kind


def test_timeout_and_offline(capture):
    _, replies = capture
    replies.append(socket.timeout())
    with pytest.raises(CloudError) as e:
        net.request_json("GET", "https://<scrubbed-url-domain>", {})
    assert e.value.kind == "timeout"
    replies.append(urllib.error.URLError("no route"))
    with pytest.raises(CloudError) as e:
        net.request_json("GET", "https://<scrubbed-url-domain>", {})
    assert e.value.kind == "offline"


def test_consent_required(config, capture):
    config.set("cloud_consent", {})
    with pytest.raises(CloudError):
        cloud.CloudTranscriber(config).transcribe("openai", np.zeros(16000, dtype=np.float32))
    assert capture[0] == []


@pytest.mark.parametrize("provider,reply,expected", [
    ("openai", {"text": "Hallo Welt"}, "Hallo Welt"),
    ("mistral", {"text": "Servus", "language": "de"}, "Servus"),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": "Guten Tag"}]}}]}, "Guten Tag"),
    ("deepgram", {"results": {"channels": [{"alternatives": [{"transcript": "Moin"}]}]}}, "Moin"),
])
def test_providers(config, capture, provider, reply, expected):
    calls, replies = capture
    config.update({"cloud_consent": {provider: True}, "dictionary": [{"word": "Manuel"}], "language": "de"})
    replies.append(reply)
    text, _lang, model = cloud.CloudTranscriber(config).transcribe(provider, np.zeros(16000, dtype=np.float32))
    assert text == expected and model
    req = calls[-1]
    auth = " ".join(f"{k}:{v}" for k, v in req.header_items())
    assert "sk-test-123456789" in auth                      # key only in headers ...
    assert b"sk-test-123456789" not in (req.data or b"")    # ... never in the body


def test_hint_rejected_retries_without(config, capture):
    calls, replies = capture
    config.update({"cloud_consent": {"mistral": True}, "dictionary": [{"word": "Manuel"}]})
    replies.extend([_http(400), {"text": "ok"}])
    text, _, _ = cloud.CloudTranscriber(config).transcribe("mistral", np.zeros(16000, dtype=np.float32))
    assert text == "ok" and len(calls) == 2
    assert b"context_bias" in calls[0].data and b"context_bias" not in calls[1].data


def test_key_never_in_config_file(config, monkeypatch):
    stored: dict = {}
    fake = type("K", (), {"set_password": staticmethod(lambda s, p, k: stored.__setitem__(p, k)),
                          "get_password": staticmethod(lambda s, p: stored.get(p))})()
    monkeypatch.setattr(keystore, "_keyring", lambda: fake)
    assert keystore.set_key("openai", "sk-secret-abc")
    config.set("cloud_consent", {"openai": True})
    assert "sk-secret" not in config.path.read_text()
    assert keystore.get_key("openai") == "sk-secret-abc"


def test_no_keyring_means_no_storage(monkeypatch):
    monkeypatch.setattr(keystore, "_keyring", lambda: None)
    assert not keystore.set_key("openai", "x") and keystore.get_key("openai") is None


def test_test_key_messages(capture):
    _, replies = capture
    replies.append(_http(401))
    ok, msg = cloud.test_key("openai", "bad")
    assert not ok and "ungültig" in msg
    replies.append({"data": []})
    assert cloud.test_key("anthropic", "good")[0]
