"""Bearer-token authentication for protected endpoints."""

import secrets

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from crawler_ai.config import get_settings

# auto_error=False so we can allow open access when no tokens are configured.
_bearer = HTTPBearer(auto_error=False)


def _token_accepted(presented: str, tokens: set[str]) -> bool:
    """Constant-time token check.

    `presented in tokens` would compare with `==`, which returns as soon as two bytes
    differ — the time it takes leaks how much of a guess was correct. compare_digest
    always looks at every byte. The loop does not short-circuit on a match either, so
    the work done is the same whichever token matched.
    """
    accepted = False
    for token in tokens:
        if secrets.compare_digest(presented, token):
            accepted = True
    return accepted


async def require_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    settings = get_settings()
    tokens = settings.api_token_set
    if not tokens and settings.allow_anonymous:
        return
    if credentials is None or not _token_accepted(credentials.credentials, tokens):
        raise HTTPException(
            status_code=401,
            detail="missing or invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
