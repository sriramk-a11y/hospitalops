"""How errors from the model API are sorted, without calling it."""

from typing import Any

import httpx2
import pytest
from openai import APIConnectionError, BadRequestError, RateLimitError
from pydantic import SecretStr

from hospitalops.config import Settings
from hospitalops.graph.llm import ModelFailed, ModelUnavailable, OpenAICompatibleModel, Role

pytestmark = pytest.mark.anyio

REQUEST = httpx2.Request("POST", "https://example.test")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Broken:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def ainvoke(self, messages: Any) -> Any:
        raise self.error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            RateLimitError(
                "daily limit", response=httpx2.Response(429, request=REQUEST), body=None
            ),
            ModelUnavailable,
        ),
        (APIConnectionError(request=REQUEST), ModelUnavailable),
        (
            BadRequestError(
                "bad schema", response=httpx2.Response(400, request=REQUEST), body=None
            ),
            ModelFailed,
        ),
    ],
)
async def test_api_errors_are_sorted(error: Exception, expected: type[Exception]) -> None:
    model = OpenAICompatibleModel(Settings(groq_api_key=SecretStr("test")))
    with pytest.raises(expected, match="judge"):
        await model.send(Role.JUDGE, Broken(error), [])


def test_each_role_has_its_own_model_and_pacer() -> None:
    model = OpenAICompatibleModel(Settings(groq_api_key=SecretStr("test")))
    assert len(set(model.names.values())) == 3
    assert len({id(pacer) for pacer in model.pacers.values()}) == 3


async def test_an_error_does_not_repeat_the_account_id() -> None:
    model = OpenAICompatibleModel(Settings(groq_api_key=SecretStr("test")))
    limit = RateLimitError(
        "Limit reached in organization `org_01abc` today",
        response=httpx2.Response(429, request=REQUEST),
        body=None,
    )
    with pytest.raises(ModelUnavailable) as caught:
        await model.send(Role.JUDGE, Broken(limit), [])
    assert "org_01abc" not in str(caught.value) and "Limit reached" in str(caught.value)


async def test_the_judge_waits_for_its_small_output_limit() -> None:
    model = OpenAICompatibleModel(Settings(groq_api_key=SecretStr("test")))
    pacer = model.pacers[Role.JUDGE]
    await pacer.acquire(100)
    assert pacer.wait_needed(100) > 50  # one judge call a minute
    assert model.models[Role.JUDGE].max_tokens == 900
    assert model.models[Role.WRITER].max_tokens is None
