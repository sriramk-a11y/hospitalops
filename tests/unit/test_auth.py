"""The signed session token."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from hospitalops.api.auth import DEMO_USERS, read_token, session_secret, sign
from hospitalops.config import Settings

SECRET = "a test secret that is long enough to use"  # noqa: S105


def test_a_signed_token_names_its_user() -> None:
    assert read_token(sign("reviewer", SECRET), SECRET) == DEMO_USERS["reviewer"]


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not a token",
        jwt.encode({"sub": "reviewer", "exp": datetime.now(UTC) - timedelta(1)}, SECRET),
        jwt.encode({"sub": "reviewer"}, SECRET),  # never expires
        jwt.encode({"sub": "nobody", "exp": datetime.now(UTC) + timedelta(1)}, SECRET),
        jwt.encode({"sub": "reviewer", "exp": datetime.now(UTC) + timedelta(1)}, SECRET + "x"),
        jwt.encode({"sub": "reviewer", "exp": datetime.now(UTC) + timedelta(1)}, "", "none"),
    ],
)
def test_a_bad_token_is_nobody(token: str) -> None:
    assert read_token(token, SECRET) is None


def test_the_secret_is_random_in_dev_and_required_elsewhere() -> None:
    dev = Settings(app_env="dev", session_secret=None)
    assert session_secret(dev) != session_secret(dev)
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        session_secret(Settings(app_env="production", session_secret=None))
