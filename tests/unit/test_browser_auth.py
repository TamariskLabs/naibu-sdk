"""Browser login tests mock the listener/browser and all HTTP transports."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
import respx

from naibu import AsyncNaibuClient, BrowserLoginAuth, NaibuClient
from naibu.exceptions import (
    NaibuAuthenticationError,
    NaibuConfigError,
    NaibuConnectionError,
    NaibuTimeoutError,
)

BASE = "https://api.naibu.io"


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"url": "", "responses": [], "closed": False, "callbacks": 0}

    class Connection:
        def __init__(self, path: str) -> None:
            self.request = io.BytesIO(
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:54321\r\n\r\n".encode()
            )
            self.response = bytearray()

        def makefile(self, *args: object) -> io.BytesIO:
            return self.request

        def sendall(self, data: bytes) -> None:
            self.response.extend(data)

    class Server:
        server_port = 54321
        timeout = 0.0

        def __init__(self, address: object, handler: Any) -> None:
            assert address == ("127.0.0.1", 0)
            self.handler = handler

        def __enter__(self) -> Server:
            return self

        def __exit__(self, *args: object) -> None:
            calls["closed"] = True

        def handle_request(self) -> None:
            calls["callbacks"] += 1
            if calls.get("no_callback"):
                time.sleep(0.005)
                return
            params = parse_qs(urlsplit(calls["url"]).query)
            state = params["state"][0]
            if calls.get("invalid_first") and calls["callbacks"] == 1:
                state = "incorrect-state"
            query = {"state": state, "code": "one-time-code"}
            if calls.get("denied"):
                query = {"state": state, "error": "access_denied"}
            connection = Connection("/callback?" + urlencode(query))
            self.handler(connection, ("127.0.0.1", 10001), self)
            calls["responses"].append(bytes(connection.response))

    def opener(url: str) -> bool:
        calls["url"] = url
        return not calls.get("open_failed", False)

    monkeypatch.setattr("naibu.browser_auth._CallbackServer", Server)
    monkeypatch.setattr("naibu.browser_auth.webbrowser.open", opener)
    return calls


def tokens(access: str = "access-one", refresh: str = "refresh-one") -> dict[str, object]:
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_in": 900,
        "token_type": "Bearer",
    }


@respx.mock
def test_login_pkce_callback_and_authenticated_api(browser: dict[str, Any]) -> None:
    browser["invalid_first"] = True

    def exchange(request: httpx.Request) -> httpx.Response:
        body = parse_qs(request.content.decode())
        params = parse_qs(urlsplit(browser["url"]).query)
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(body["code_verifier"][0].encode("ascii")).digest()
            )
            .rstrip(b"=")
            .decode()
        )
        assert body["code"] == ["one-time-code"]
        assert body["redirect_uri"] == ["http://127.0.0.1:54321/callback"]
        assert params["code_challenge"] == [challenge]
        assert params["code_challenge_method"] == ["S256"]
        assert len(params["state"][0]) >= 32
        assert "password" not in body and "client_secret" not in body
        return httpx.Response(200, json=tokens())

    respx.post(BASE + "/sdk/token").mock(side_effect=exchange)
    endpoint = respx.get(BASE + "/api/users/1/name").mock(
        return_value=httpx.Response(200, json={"first_name": "A"})
    )
    auth = BrowserLoginAuth()
    assert browser["url"] == ""
    assert auth.login() is auth
    assert browser["closed"]
    assert browser["responses"][0].startswith(b"HTTP/1.0 400")
    assert b"Something went wrong" in browser["responses"][0]
    success = browser["responses"][1]
    assert success.startswith(b"HTTP/1.0 200")
    assert b"Content-Type: text/html; charset=utf-8" in success
    assert b"Content-Security-Policy: default-src 'none'; img-src data:" in success
    assert b"You're signed in" in success
    assert b'src="data:image/png;base64,iVBORw0KGgo' in success
    assert b"Naibu SDK sign-in" not in success
    assert b"one-time-code" not in success
    with NaibuClient(auth=auth) as client:
        assert client.request("GET", "/api/users/1/name") == {"first_name": "A"}
    assert endpoint.calls[0].request.headers["Authorization"] == "Bearer access-one"


@respx.mock
def test_refresh_rotates_and_caches_tokens() -> None:
    route = respx.post(BASE + "/sdk/token").mock(
        return_value=httpx.Response(200, json=tokens("access-two", "refresh-two"))
    )
    auth = BrowserLoginAuth()
    auth._store(tokens())
    auth._expires_at = 0
    with httpx.Client() as client:
        assert auth.headers(client=client) == {"Authorization": "Bearer access-two"}
        auth.headers(client=client)
    assert route.call_count == 1
    assert parse_qs(route.calls[0].request.content.decode())["refresh_token"] == ["refresh-one"]


@respx.mock
async def test_async_login_and_refresh(browser: dict[str, Any]) -> None:
    route = respx.post(BASE + "/sdk/token").mock(return_value=httpx.Response(200, json=tokens()))
    auth = BrowserLoginAuth()
    assert await auth.async_login() is auth
    auth._expires_at = 0
    route.mock(return_value=httpx.Response(200, json=tokens("async-access", "async-refresh")))
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(*(auth.async_headers(client=client) for _ in range(3)))
    assert results == [{"Authorization": "Bearer async-access"}] * 3
    assert route.call_count == 2
    assert browser["closed"]


def test_timeout_and_browser_failure_close_listener(browser: dict[str, Any]) -> None:
    browser["no_callback"] = True
    with pytest.raises(NaibuTimeoutError):
        BrowserLoginAuth(login_timeout=0.01).login()
    assert browser["closed"]
    browser["closed"] = False
    browser["open_failed"] = True
    with pytest.raises(NaibuConnectionError):
        BrowserLoginAuth().login()
    assert browser["closed"]


def test_denied_login_is_explicit(browser: dict[str, Any]) -> None:
    browser["denied"] = True
    with pytest.raises(NaibuAuthenticationError, match="denied"):
        BrowserLoginAuth().login()
    assert browser["closed"]
    assert b"Sign-in cancelled" in browser["responses"][0]


async def test_async_cancellation_closes_listener(browser: dict[str, Any]) -> None:
    browser["no_callback"] = True
    task = asyncio.create_task(BrowserLoginAuth().async_login())
    while not browser["url"]:
        await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert browser["closed"]


@respx.mock
def test_failed_exchange_and_refresh_never_retry(browser: dict[str, Any]) -> None:
    route = respx.post(BASE + "/sdk/token").mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    with pytest.raises(NaibuAuthenticationError):
        BrowserLoginAuth().login()
    auth = BrowserLoginAuth()
    auth._store(tokens())
    auth._expires_at = 0
    with httpx.Client() as client, pytest.raises(NaibuAuthenticationError):
        auth.headers(client=client)
    assert route.call_count == 2


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"access_token": "a"},
        {**tokens(), "expires_in": float("nan")},
        {**tokens(), "expires_in": True},
        {**tokens(), "token_type": "invalid"},
    ],
)
def test_invalid_token_responses_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(NaibuAuthenticationError):
        BrowserLoginAuth()._store(payload)


@respx.mock
def test_token_transport_errors_are_sdk_errors(browser: dict[str, Any]) -> None:
    route = respx.post(BASE + "/sdk/token").mock(side_effect=httpx.ReadTimeout("timeout"))
    with pytest.raises(NaibuTimeoutError):
        BrowserLoginAuth().login()
    route.mock(side_effect=httpx.ConnectError("failed"))
    with pytest.raises(NaibuConnectionError):
        BrowserLoginAuth().login()


@respx.mock
async def test_logout_revokes_and_clears_tokens() -> None:
    route = respx.post(BASE + "/sdk/revoke").mock(return_value=httpx.Response(204))
    auth = BrowserLoginAuth()
    auth._store(tokens())
    await auth.async_logout()
    assert parse_qs(route.calls[0].request.content.decode())["token"] == ["refresh-one"]
    with httpx.Client() as client, pytest.raises(NaibuAuthenticationError, match="call login"):
        auth.headers(client=client)


@respx.mock
def test_logout_error_is_not_silenced_and_local_credentials_are_cleared() -> None:
    respx.post(BASE + "/sdk/revoke").mock(return_value=httpx.Response(500))
    auth = BrowserLoginAuth()
    auth._store(tokens())
    with pytest.raises(NaibuAuthenticationError):
        auth.logout()
    with httpx.Client() as client, pytest.raises(NaibuAuthenticationError):
        auth.headers(client=client)


def test_unrelated_origins_and_invalid_options_rejected() -> None:
    with pytest.raises(NaibuConfigError):
        BrowserLoginAuth(base_url="http://api.naibu.io")
    with pytest.raises(NaibuConfigError):
        BrowserLoginAuth(login_timeout=0)
    auth = BrowserLoginAuth()
    with NaibuClient(auth=auth) as client, pytest.raises(NaibuConfigError):
        client.request("GET", "https://unrelated.test/api")


async def test_async_client_blocks_unrelated_origins() -> None:
    async with AsyncNaibuClient(auth=BrowserLoginAuth()) as client:
        with pytest.raises(NaibuConfigError):
            await client.request("GET", "https://unrelated.test/api")
