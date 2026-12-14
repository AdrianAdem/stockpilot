"""Claude 5 response handling: thinking blocks first, refusals, empty answers.

Haiku 5.5 and Opus 5.5 answer with thinking blocks before the text, so the
answer is never assumed to be content[0].
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from analysis import claude_analyst
from analysis.claude_analyst import ClaudeAnalyst


def _resp(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        usage=SimpleNamespace(input_tokens=100, output_tokens=50, cache_read_input_tokens=0),
    )


def _thinking():
    return SimpleNamespace(type="thinking", thinking="")


def _text(t):
    return SimpleNamespace(type="text", text=t)


def _analyst(response):
    a = object.__new__(ClaudeAnalyst)
    a.db = None
    a.total_input_tokens = a.total_output_tokens = 0
    a.api_healthy, a.last_error = True, None
    a._failure_count, a._paused_until, a._decisions = 0, None, {}
    a.client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=response)))
    return a


def test_models_are_current_generation():
    assert claude_analyst.HAIKU_MODEL == "claude-haiku-5-5"
    assert claude_analyst.DEEP_MODEL == "claude-opus-5-5"


def test_screen_reads_text_after_thinking_block():
    a = _analyst(_resp(_thinking(), _text('{"tradeable": true, "score": 7}')))
    assert asyncio.run(a.quick_screen("AAPL", {"price": 100})) == {"tradeable": True, "score": 7}
    kwargs = a.client.messages.create.await_args.kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert kwargs["output_config"] == {"effort": "low"}
    assert "temperature" not in kwargs  # rejected on Claude 5 models


def test_deep_analysis_reads_text_after_thinking_block():
    answer = (
        '{"action": "BUY", "confidence": 0.7, "target_price": 110, '
        '"stop_loss_price": 95, "reasoning": "trend"}'
    )
    a = _analyst(_resp(_thinking(), _text(answer)))
    result = asyncio.run(a.deep_analysis("AAPL", {"price": 100}, {}, [], {}))
    assert result is not None and result.confidence == 0.7
    kwargs = a.client.messages.create.await_args.kwargs
    assert kwargs["model"] == "claude-opus-5-5"
    assert "thinking" not in kwargs  # always on for Opus 5.5; disabling is a 400


def test_refusal_is_no_answer_and_not_an_outage():
    a = _analyst(_resp(_thinking(), stop_reason="refusal"))
    assert asyncio.run(a.quick_screen("AAPL", {"price": 100})) is None
    assert a.api_healthy is True  # a declined request is not an API failure


def test_empty_answer_after_thinking_is_no_answer():
    a = _analyst(_resp(_thinking(), stop_reason="max_tokens"))
    assert asyncio.run(a.deep_analysis("AAPL", {"price": 100}, {}, [], {})) is None
