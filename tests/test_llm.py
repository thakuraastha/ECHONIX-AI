import pytest
from types import SimpleNamespace
from core.llm.base import LLMMessage, LLMResponse
from core.llm.litellm_client import LiteLLMClient
from core.exceptions import LLMError
from tests.conftest import MockLLM


def test_complete_returns_response(mock_llm):
    messages = [
        LLMMessage(role="system", content="You are a helper."),
        LLMMessage(role="user", content="Hello"),
    ]
    response = mock_llm.complete(messages)
    assert isinstance(response, LLMResponse)
    assert response.content == "mock LLM response"


def test_complete_records_calls(mock_llm):
    messages = [LLMMessage(role="user", content="test")]
    mock_llm.complete(messages)
    assert len(mock_llm.calls) == 1
    assert mock_llm.calls[0] == messages


def test_chat_convenience_method(mock_llm):
    result = mock_llm.chat("system prompt", "user message")
    assert result == "mock LLM response"
    assert len(mock_llm.calls) == 1
    # Verify chat builds correct message structure
    assert mock_llm.calls[0][0].role == "system"
    assert mock_llm.calls[0][1].role == "user"


def test_custom_response(mock_llm):
    mock_llm.response = "custom response"
    result = mock_llm.chat("system", "user")
    assert result == "custom response"


def test_multiple_calls_recorded(mock_llm):
    mock_llm.complete([LLMMessage(role="user", content="first")])
    mock_llm.complete([LLMMessage(role="user", content="second")])
    assert len(mock_llm.calls) == 2


def test_openai_compatible_local_server_gets_placeholder_key(monkeypatch):
    captured = {}

    def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))],
            model="codellama",
            usage=None,
        )

    monkeypatch.setattr("core.llm.litellm_client.completion", fake_completion)
    client = LiteLLMClient(model="codellama", api_base="http://localhost:11434")
    response = client.complete([LLMMessage(role="user", content="Hello")])

    assert response.content == "OK"
    assert captured["api_base"] == "http://localhost:11434/v1"
    assert captured["api_key"] == "local-not-required"
    assert captured["custom_llm_provider"] == "openai"
