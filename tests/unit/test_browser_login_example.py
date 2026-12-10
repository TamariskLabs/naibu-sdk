"""Headless Qt example tests; install .[desktop] to run these."""

from __future__ import annotations

import asyncio
import importlib
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import respx

from naibu import BrowserLoginAuth, NaibuAuthenticationError, NaibuTimeoutError


@pytest.fixture(scope="module")
def qt_app() -> Iterator[Any]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QT_QPA_PLATFORM", "offscreen")
        widgets = pytest.importorskip("PySide6.QtWidgets")
        pytest.importorskip("qasync")
        app = widgets.QApplication.instance() or widgets.QApplication([])
        app.setQuitOnLastWindowClosed(False)
        yield app


@pytest.fixture
def qt_loop(qt_app: Any) -> Iterator[Any]:
    from qasync import QEventLoop

    with QEventLoop(qt_app) as loop:
        asyncio.set_event_loop(loop)
        yield loop
    asyncio.set_event_loop(None)


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch) -> BrowserLoginAuth:
    provider = BrowserLoginAuth(base_url="https://desktop.test")
    monkeypatch.setattr(provider, "async_login", AsyncMock(return_value=provider))
    monkeypatch.setattr(provider, "async_logout", AsyncMock())
    monkeypatch.setattr(
        provider, "async_headers", AsyncMock(return_value={"Authorization": "Bearer test-token"})
    )
    return provider


@pytest.fixture
def window(qt_loop: Any, auth: BrowserLoginAuth, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    example = importlib.import_module("examples.browser_login")
    monkeypatch.setattr(example, "BrowserLoginAuth", Mock(return_value=auth))
    widget = example.SignInWindow()
    widget.show()
    yield widget
    if not widget._close_ready:
        qt_loop.run_until_complete(widget._shutdown())


@respx.mock
def test_sign_in_waits_for_redirect_then_displays_user(
    window: Any, qt_loop: Any, auth: BrowserLoginAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QTimer

    user = {"user_id": 7, "email": "user@example.test", "first_name": "Test"}
    route = respx.get("https://desktop.test/sdk/me").respond(200, json=user)

    async def check() -> None:
        redirected = asyncio.Event()
        monkeypatch.setattr(auth, "async_login", AsyncMock(side_effect=redirected.wait))
        window.sign_in_button.click()
        first_task = window._login_task
        window.start_sign_in()
        assert window._login_task is first_task
        await asyncio.sleep(0)
        assert not route.called
        assert not window.sign_in_button.isEnabled()
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        await asyncio.sleep(0.01)
        assert ticks == [True]
        redirected.set()
        await window._login_task
        assert json.loads(window.details.toPlainText()) == user
        assert route.calls.last.request.headers["Authorization"] == "Bearer test-token"
        assert "Signed in" in window.status.text()
        await window._shutdown()
        auth.async_logout.assert_awaited_once()

    qt_loop.run_until_complete(check())


def test_login_timeout_is_visible_and_can_be_retried(
    window: Any, qt_loop: Any, auth: BrowserLoginAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    login = AsyncMock(side_effect=NaibuTimeoutError("browser sign-in timed out"))
    monkeypatch.setattr(auth, "async_login", login)

    async def check() -> None:
        for attempt in range(2):
            window.sign_in_button.click()
            await window._login_task
            assert window.sign_in_button.isEnabled()
            assert "browser sign-in timed out" in window.status.text()
            assert login.await_count == attempt + 1

    qt_loop.run_until_complete(check())


@respx.mock
def test_user_fetch_failure_is_visible_and_revokes_session(
    window: Any, qt_loop: Any, auth: BrowserLoginAuth
) -> None:
    respx.get("https://desktop.test/sdk/me").respond(401, json={"error": "unauthorized"})

    async def check() -> None:
        window.sign_in_button.click()
        await window._login_task
        assert "Sign-in failed" in window.status.text()
        assert window.sign_in_button.isEnabled()
        assert not window.details.toPlainText()
        auth.async_logout.assert_awaited_once()

    qt_loop.run_until_complete(check())


def test_close_cancels_pending_login_before_closing(
    window: Any, qt_loop: Any, auth: BrowserLoginAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check() -> None:
        cancelled = asyncio.Event()

        async def pending_login() -> None:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        monkeypatch.setattr(auth, "async_login", pending_login)
        window.sign_in_button.click()
        await asyncio.sleep(0)
        window.close()
        assert window.isVisible()
        await window._close_task
        assert cancelled.is_set()
        assert not window.isVisible()
        auth.async_logout.assert_awaited_once()

    qt_loop.run_until_complete(check())


def test_revocation_failure_is_reported(
    window: Any, qt_loop: Any, auth: BrowserLoginAuth, monkeypatch: pytest.MonkeyPatch
) -> None:
    example = importlib.import_module("examples.browser_login")
    warning = Mock()
    monkeypatch.setattr(example.QMessageBox, "warning", warning)
    monkeypatch.setattr(
        auth, "async_logout", AsyncMock(side_effect=NaibuAuthenticationError("revocation failed"))
    )
    window._auth = auth
    qt_loop.run_until_complete(window._shutdown())
    assert "revocation failed" in warning.call_args.args[2]
    assert window._auth is None
