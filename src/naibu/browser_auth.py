"""Interactive browser sign-in for native applications using PKCE."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import math
import secrets
import threading
import time
import webbrowser
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from socket import socket
from typing import Callable, Mapping, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from ._internal import callback_page
from .auth import AuthProvider
from .config import DEFAULT_BASE_URL
from .exceptions import (
    NaibuAuthenticationError,
    NaibuConfigError,
    NaibuConnectionError,
    NaibuTimeoutError,
)


class _CallbackServer(HTTPServer):
    def get_request(self) -> tuple[socket, tuple[str, int]]:
        connection, address = super().get_request()
        connection.settimeout(1.0)
        return connection, address


class BrowserLoginAuth(AuthProvider):
    """Browser sign-in with reCAPTCHA, loopback callback and PKCE.

    Constructing this provider never opens a browser or sends a request. Call
    ``login()`` or ``await async_login()`` explicitly, then pass it as ``auth=``
    to a client using the same ``base_url``. Tokens stay in memory.

    Use one provider with either synchronous or asynchronous clients, not both
    concurrently. Refresh tokens rotate automatically and expire after 30 days.
    """

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        login_timeout: float = 300.0,
        leeway: float = 30.0,
        browser_opener: Optional[Callable[[str], object]] = None,
    ) -> None:
        try:
            parsed = urlsplit(base_url)
            _ = parsed.port
        except ValueError as exc:
            raise NaibuConfigError("browser login base_url must be an HTTPS origin") from exc
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise NaibuConfigError("browser login base_url must be an HTTPS origin")
        if not math.isfinite(login_timeout) or login_timeout <= 0:
            raise NaibuConfigError("login_timeout must be finite and positive")
        if not math.isfinite(leeway) or leeway < 0:
            raise NaibuConfigError("leeway must be finite and non-negative")
        self.base_url = base_url.rstrip("/")
        self._login_timeout = login_timeout
        self._leeway = leeway
        self._browser_opener = browser_opener or webbrowser.open
        self._access_token: Optional[str] = None
        self._refresh_token: Optional[str] = None
        self._expires_at = 0.0
        self._lock = threading.Lock()
        self._async_lock: Optional[asyncio.Lock] = None

    def login(self) -> BrowserLoginAuth:
        """Open the system browser and wait up to ``login_timeout`` for sign-in."""
        return self._login(threading.Event())

    def _login(self, cancelled: threading.Event) -> BrowserLoginAuth:
        with self._lock:
            verifier = secrets.token_urlsafe(64)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            state = secrets.token_urlsafe(32)
            result: dict[str, str] = {}

            class Callback(BaseHTTPRequestHandler):
                def do_GET(handler) -> None:
                    parts = urlsplit(handler.path)
                    params = parse_qs(parts.query, keep_blank_values=True)
                    valid = (
                        parts.path == "/callback"
                        and handler.headers.get("Host") == host
                        and len(params.get("state", [])) == 1
                        and secrets.compare_digest(params["state"][0], state)
                        and (
                            (len(params.get("code", [])) == 1 and not params.get("error"))
                            or (len(params.get("error", [])) == 1 and not params.get("code"))
                        )
                    )
                    if valid:
                        if params.get("code"):
                            code = params["code"][0]
                            valid = bool(code) and len(code) <= 256
                            if valid:
                                result["code"] = code
                        else:
                            result["error"] = params["error"][0]
                    if not valid:
                        outcome = "invalid"
                    elif "code" in result:
                        outcome = "success"
                    else:
                        outcome = "denied"
                    message = callback_page.render(outcome)
                    handler.send_response(200 if valid else 400)
                    handler.send_header("Content-Type", "text/html; charset=utf-8")
                    handler.send_header(
                        "Content-Security-Policy", callback_page.CONTENT_SECURITY_POLICY
                    )
                    handler.send_header("X-Content-Type-Options", "nosniff")
                    handler.send_header("Referrer-Policy", "no-referrer")
                    handler.send_header("Cache-Control", "no-store")
                    handler.send_header("Content-Length", str(len(message)))
                    handler.end_headers()
                    handler.wfile.write(message)

                def log_message(handler, format: str, *args: object) -> None:
                    # Authorization codes and state must not appear in HTTP logs.
                    return

            try:
                server = _CallbackServer(("127.0.0.1", 0), Callback)
            except OSError as exc:
                raise NaibuConnectionError("could not start the loopback login listener") from exc
            with server:
                host = f"127.0.0.1:{server.server_port}"
                redirect_uri = f"http://{host}/callback"
                url = (
                    self.base_url
                    + "/sdk/authorize?"
                    + urlencode(
                        {
                            "client_id": "naibu-sdk",
                            "response_type": "code",
                            "redirect_uri": redirect_uri,
                            "code_challenge_method": "S256",
                            "code_challenge": challenge,
                            "state": state,
                        }
                    )
                )
                try:
                    opened = self._browser_opener(url)
                except (OSError, webbrowser.Error) as exc:
                    raise NaibuConnectionError("could not open the sign-in browser") from exc
                if opened is False:
                    raise NaibuConnectionError("could not open the sign-in browser")
                deadline = time.monotonic() + self._login_timeout
                while not result:
                    if cancelled.is_set():
                        raise NaibuAuthenticationError("browser sign-in was cancelled")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise NaibuTimeoutError("browser sign-in timed out")
                    server.timeout = min(remaining, 0.25)
                    try:
                        server.handle_request()
                    except OSError as exc:
                        raise NaibuConnectionError("the loopback login listener failed") from exc
            if "error" in result:
                raise NaibuAuthenticationError("browser sign-in was denied")
            with httpx.Client(timeout=30.0) as client:
                self._store(
                    self._post(
                        client,
                        "/sdk/token",
                        {
                            "client_id": "naibu-sdk",
                            "grant_type": "authorization_code",
                            "code": result["code"],
                            "code_verifier": verifier,
                            "redirect_uri": redirect_uri,
                        },
                    )
                )
            return self

    async def async_login(self) -> BrowserLoginAuth:
        """Sign in without blocking the event loop; cancellation closes the listener."""
        async with self._async_guard():
            cancelled = threading.Event()
            task = asyncio.create_task(asyncio.to_thread(self._login, cancelled))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled.set()
                with suppress(NaibuAuthenticationError):
                    await task
                raise

    def _async_guard(self) -> asyncio.Lock:
        # Python 3.9 locks must be created inside the application event loop.
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        return self._async_lock

    def _valid(self) -> bool:
        return self._access_token is not None and time.monotonic() < self._expires_at

    def validate_url(self, url: str) -> None:
        """Prevent sending SDK bearer credentials to an unrelated origin."""
        parsed = httpx.URL(url)
        expected = httpx.URL(self.base_url)
        if (parsed.scheme, parsed.host, parsed.port) != (
            expected.scheme,
            expected.host,
            expected.port,
        ):
            raise NaibuConfigError("browser-authenticated requests must use the login origin")

    def _refresh_payload(self) -> dict[str, str]:
        if self._refresh_token is None:
            raise NaibuAuthenticationError(
                "call login() or async_login() before making API requests"
            )
        return {
            "client_id": "naibu-sdk",
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
        }

    def _parse_token(self, response: httpx.Response) -> Mapping[str, object]:
        if response.status_code != 200:
            raise NaibuAuthenticationError(
                "token exchange failed; sign in again", status_code=response.status_code
            )
        try:
            data: object = response.json()
        except ValueError as exc:
            raise NaibuAuthenticationError("token endpoint returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise NaibuAuthenticationError("token endpoint returned an invalid response")
        return data

    def _store(self, data: Mapping[str, object]) -> None:
        access = data.get("access_token")
        refresh = data.get("refresh_token")
        expires = data.get("expires_in")
        if (
            not isinstance(access, str)
            or not access
            or not isinstance(refresh, str)
            or not refresh
            or data.get("token_type") != "Bearer"
            or isinstance(expires, bool)
            or not isinstance(expires, (int, float))
            or not math.isfinite(expires)
            or expires <= 0
        ):
            raise NaibuAuthenticationError("token endpoint returned an invalid response")
        self._access_token = access
        self._refresh_token = refresh
        self._expires_at = time.monotonic() + max(expires - self._leeway, expires / 2)

    def _post(
        self, client: httpx.Client, path: str, payload: Mapping[str, str]
    ) -> Mapping[str, object]:
        try:
            response = client.post(self.base_url + path, data=payload, follow_redirects=False)
        except httpx.TimeoutException as exc:
            raise NaibuTimeoutError("SDK token exchange timed out; sign in again") from exc
        except httpx.HTTPError as exc:
            raise NaibuConnectionError("SDK token exchange failed; sign in again") from exc
        return self._parse_token(response)

    def headers(self, *, client: httpx.Client) -> Mapping[str, str]:
        with self._lock:
            if not self._valid():
                self._store(self._post(client, "/sdk/token", self._refresh_payload()))
            return {"Authorization": f"Bearer {self._access_token}"}

    async def async_headers(self, *, client: httpx.AsyncClient) -> Mapping[str, str]:
        async with self._async_guard():
            if not self._valid():
                payload = self._refresh_payload()
                try:
                    response = await client.post(
                        self.base_url + "/sdk/token", data=payload, follow_redirects=False
                    )
                except httpx.TimeoutException as exc:
                    raise NaibuTimeoutError("SDK token exchange timed out; sign in again") from exc
                except httpx.HTTPError as exc:
                    raise NaibuConnectionError("SDK token exchange failed; sign in again") from exc
                self._store(self._parse_token(response))
            return {"Authorization": f"Bearer {self._access_token}"}

    def logout(self) -> None:
        """Revoke the SDK session and clear local tokens; browser login is unchanged."""
        with self._lock, httpx.Client(timeout=30.0) as client:
            try:
                if self._refresh_token:
                    response = client.post(
                        self.base_url + "/sdk/revoke",
                        data={"token": self._refresh_token},
                        follow_redirects=False,
                    )
                    if response.status_code != 204:
                        raise NaibuAuthenticationError("could not revoke the SDK session")
            except httpx.TimeoutException as exc:
                raise NaibuTimeoutError("SDK session revocation timed out") from exc
            except httpx.HTTPError as exc:
                raise NaibuConnectionError("SDK session revocation failed") from exc
            finally:
                self._access_token = None
                self._refresh_token = None
                self._expires_at = 0.0

    async def async_logout(self) -> None:
        """Revoke the SDK session without blocking the event loop."""
        async with self._async_guard():
            await asyncio.to_thread(self.logout)
