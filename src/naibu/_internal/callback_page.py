"""HTML shown in the browser after the loopback sign-in redirect."""

from __future__ import annotations

import base64
import functools
from importlib import resources

# Inline styles and the data-URI logo are the only resources the page may load.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

_PAGES = {
    "success": (
        "You're signed in",
        "You can close this tab and return to your application.",
        '<path d="M7 12.5l3.2 3.2L17 9" />',
        "#16a34a",
    ),
    "denied": (
        "Sign-in cancelled",
        "No changes were made. Return to your application to try again.",
        '<path d="M8 8l8 8M16 8l-8 8" />',
        "#6b7280",
    ),
    "invalid": (
        "Something went wrong",
        "This sign-in link is invalid or has expired. "
        "Return to your application and start sign-in again.",
        '<path d="M12 6.5v7M12 17.5v.01" />',
        "#dc2626",
    ),
}

_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="referrer" content="no-referrer">
<title>{title} &middot; Naibu</title>
<style>
  * {{ box-sizing: border-box; }}
  html {{ height: 100%; background: #ffffff; }}
  body {{
    margin: 0; min-height: 100%;
    display: flex; align-items: center; justify-content: center; padding: 24px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica,
      Arial, sans-serif;
    color: #374151; -webkit-font-smoothing: antialiased;
  }}
  main {{
    width: 100%; max-width: 420px; padding: 48px 40px 40px; text-align: center;
    border: 1px solid #e5e7eb; border-radius: 16px;
    box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 12px 32px rgba(16, 24, 40, 0.06);
  }}
  .logo {{ display: block; width: 128px; height: auto; margin: 0 auto 36px; }}
  .icon {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 52px; height: 52px; margin-bottom: 20px; border-radius: 50%;
    background: {color}14; color: {color};
  }}
  .icon svg {{
    width: 28px; height: 28px; fill: none; stroke: currentColor;
    stroke-width: 2.25; stroke-linecap: round; stroke-linejoin: round;
  }}
  h1 {{ margin: 0 0 10px; font-size: 22px; font-weight: 600; color: #111827; }}
  p {{ margin: 0; font-size: 15px; line-height: 1.6; color: #6b7280; }}
</style>
</head>
<body>
<main>
  <img class="logo" src="data:image/png;base64,{logo}" alt="Naibu">
  <div class="icon" aria-hidden="true"><svg viewBox="0 0 24 24">{icon}</svg></div>
  <h1>{title}</h1>
  <p>{message}</p>
</main>
</body>
</html>
"""


@functools.lru_cache(maxsize=1)
def _logo() -> str:
    data = resources.files("naibu").joinpath("_assets/naibu-logo-grey.png").read_bytes()
    return base64.b64encode(data).decode("ascii")


def render(outcome: str) -> bytes:
    """Return the page for ``"success"``, ``"denied"`` or ``"invalid"``."""
    title, message, icon, color = _PAGES[outcome]
    return _TEMPLATE.format(
        title=title, message=message, icon=icon, color=color, logo=_logo()
    ).encode("utf-8")
