"""Who is asking. Two demo users for local development, and a signed session cookie.

There are no passwords here, so the demo sign-in exists only when APP_ENV is "dev".
An analyst asks and a reviewer decides, so nobody can approve their own question.
"""

import secrets
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from hospitalops.config import Settings

COOKIE = "hospitalops_session"
SESSION_HOURS = 8
ALGORITHM = "HS256"


class UserRole(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"


class User(BaseModel):
    id: str
    name: str
    role: UserRole


DEMO_USERS = {
    "analyst": User(id="analyst", name="Demo analyst", role=UserRole.ANALYST),
    "reviewer": User(id="reviewer", name="Demo reviewer", role=UserRole.REVIEWER),
}


def session_secret(settings: Settings) -> str:
    """The key that signs sessions. In dev a random one will do: a restart signs people out."""
    if settings.session_secret:
        return settings.session_secret.get_secret_value()
    if settings.app_env != "dev":
        raise RuntimeError("Set SESSION_SECRET when APP_ENV is not dev.")
    return secrets.token_urlsafe(48)


def sign(user_id: str, secret: str) -> str:
    expires = datetime.now(UTC) + timedelta(hours=SESSION_HOURS)
    return jwt.encode({"sub": user_id, "exp": expires}, secret, algorithm=ALGORITHM)


def read_token(token: str, secret: str) -> User | None:
    """The user a valid token names. The role comes from our list, never from the token."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]}
        )
    except jwt.InvalidTokenError:
        return None
    return DEMO_USERS.get(claims["sub"])


def current_user(request: Request) -> User:
    user = read_token(request.cookies.get(COOKIE, ""), request.app.state.secret)
    if user is None:
        raise HTTPException(401, "Sign in first.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def analyst(user: CurrentUser) -> User:
    if user.role is not UserRole.ANALYST:
        raise HTTPException(403, "Only an analyst can do this.")
    return user


def reviewer(user: CurrentUser) -> User:
    if user.role is not UserRole.REVIEWER:
        raise HTTPException(403, "Only a reviewer can do this.")
    return user


Analyst = Annotated[User, Depends(analyst)]
Reviewer = Annotated[User, Depends(reviewer)]
