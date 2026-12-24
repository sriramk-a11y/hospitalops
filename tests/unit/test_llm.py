"""How errors from the model API are sorted, without calling it."""

from typing import Any

import httpx
import pytest
from openai import APIConnectionError, BadRequestError, RateLimitError
from pydantic import SecretStr

from hospitalops.config import Settings
from hospitalops.graph.llm import ModelFailed, ModelUnavailable, OpenAICompatibleModel, Role

pytestmark = pytest.mark.anyio

REQUEST = httpx.Request("POST", "https://example.test")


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
            RateLimitError("daily limit", response=httpx.Response(429, request=REQUEST), body=None),
            ModelUnavailable,
        ),
        (APIConnectionError(request=REQUEST), ModelUnavailable),
        (
            BadRequestError("bad schema", response=httpx.Response(400, request=REQUEST), body=None),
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
