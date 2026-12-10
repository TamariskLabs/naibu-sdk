"""Qt browser sign-in example.

Install with: python -m pip install -e ".[desktop]"
Run with: python examples/browser_login.py
Optionally set NAIBU_BASE_URL to your deployed HTTPS server origin.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from contextlib import suppress
from typing import Optional

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from qasync import QEventLoop

from naibu import AsyncNaibuClient, BrowserLoginAuth, NaibuError


class SignInWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Naibu sign-in")
        self.resize(600, 400)
        self.status = QLabel("Sign in to view your Naibu user details.")
        self.status.setWordWrap(True)
        self.sign_in_button = QPushButton("Sign in")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(self.sign_in_button)
        layout.addWidget(self.details)
        self.sign_in_button.clicked.connect(self.start_sign_in)
        self._auth: Optional[BrowserLoginAuth] = None
        self._login_task: Optional[asyncio.Task[None]] = None
        self._close_task: Optional[asyncio.Task[None]] = None
        self._close_ready = False

    def start_sign_in(self) -> None:
        if self._close_task is not None or (
            self._login_task is not None and not self._login_task.done()
        ):
            return
        self.sign_in_button.setEnabled(False)
        self.details.clear()
        self.status.setText("Complete sign-in in your browser. Waiting for the redirect...")
        self._login_task = asyncio.create_task(self._sign_in())

    async def _sign_in(self) -> None:
        signed_in = False
        try:
            self._auth = BrowserLoginAuth(
                base_url=os.environ.get("NAIBU_BASE_URL", "https://api.naibu.io")
            )
            await self._auth.async_login()
            self.status.setText("Signed in. Fetching user details...")
            async with AsyncNaibuClient(auth=self._auth, base_url=self._auth.base_url) as client:
                user = await client.request("GET", "/sdk/me")
            self.details.setPlainText(json.dumps(user, indent=2, ensure_ascii=False))
            self.status.setText("Signed in. Your user details are shown below.")
            signed_in = True
        except NaibuError as exc:
            self.status.setText(f"Sign-in failed: {exc}")
        finally:
            if not signed_in:
                await self._logout()
                if self._close_task is None:
                    self.sign_in_button.setEnabled(True)

    async def _logout(self) -> None:
        if self._auth is not None:
            try:
                await self._auth.async_logout()
            except NaibuError as exc:
                QMessageBox.warning(
                    self,
                    "Session cleanup failed",
                    f"Could not revoke the SDK session: {exc}\n"
                    "Local tokens were cleared. The browser remains signed in.",
                )
            finally:
                self._auth = None

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._close_ready:
            event.accept()
            return
        event.ignore()
        if self._close_task is None:
            self.sign_in_button.setEnabled(False)
            self.status.setText("Closing sign-in and revoking the SDK session...")
            self._close_task = asyncio.create_task(self._shutdown())

    async def _shutdown(self) -> None:
        if self._login_task is not None:
            if not self._login_task.done():
                self._login_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._login_task
        await self._logout()
        self._close_ready = True
        self.close()


def main() -> None:
    app = QApplication(sys.argv)
    with QEventLoop(app) as loop:
        asyncio.set_event_loop(loop)
        window = SignInWindow()
        window.show()
        loop.run_forever()


if __name__ == "__main__":
    main()
