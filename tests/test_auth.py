import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from crawler_ai.api import auth
from crawler_ai.config import Settings


def _creds(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class TestApiTokenSet:
    def test_parses_and_trims(self):
        assert Settings(api_tokens=" a , b ,, c ").api_token_set == {"a", "b", "c"}

    def test_empty(self):
        assert Settings(api_tokens="").api_token_set == set()


class TestAuthReady:
    def test_ready_with_tokens(self):
        assert Settings(api_tokens="k1").auth_ready is True

    def test_ready_when_anonymous_allowed(self):
        assert Settings(api_tokens="", allow_anonymous=True).auth_ready is True

    def test_not_ready_when_empty_and_not_allowed(self):
        # Fail-closed: no tokens and anonymous not opted in -> unsafe to start.
        assert Settings(api_tokens="", allow_anonymous=False).auth_ready is False


class TestRequireAuth:
    async def test_explicit_anonymous_access(self, monkeypatch):
        monkeypatch.setattr(
            auth, "get_settings", lambda: Settings(api_tokens="", allow_anonymous=True)
        )
        await auth.require_auth(None)

    async def test_no_tokens_and_no_opt_in_is_rejected(self, monkeypatch):
        monkeypatch.setattr(
            auth, "get_settings", lambda: Settings(api_tokens="", allow_anonymous=False)
        )
        with pytest.raises(HTTPException) as exc:
            await auth.require_auth(None)
        assert exc.value.status_code == 401

    async def test_valid_token_passes(self, monkeypatch):
        monkeypatch.setattr(auth, "get_settings", lambda: Settings(api_tokens="abc,def"))
        await auth.require_auth(_creds("def"))

    async def test_invalid_token_rejected(self, monkeypatch):
        monkeypatch.setattr(auth, "get_settings", lambda: Settings(api_tokens="abc"))
        with pytest.raises(HTTPException) as exc:
            await auth.require_auth(_creds("wrong"))
        assert exc.value.status_code == 401

    async def test_missing_token_rejected(self, monkeypatch):
        monkeypatch.setattr(auth, "get_settings", lambda: Settings(api_tokens="abc"))
        with pytest.raises(HTTPException) as exc:
            await auth.require_auth(None)
        assert exc.value.status_code == 401


class TestTokenAccepted:
    def test_matches_any_configured_token(self):
        assert auth._token_accepted("def", {"abc", "def"})

    def test_rejects_unknown_token(self):
        assert not auth._token_accepted("nope", {"abc", "def"})

    def test_rejects_prefix_of_a_valid_token(self):
        # compare_digest compares full length; a correct prefix must not be accepted.
        assert not auth._token_accepted("ab", {"abcdef"})

    def test_rejects_empty_token(self):
        assert not auth._token_accepted("", {"abc"})
